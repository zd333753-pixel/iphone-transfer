"""Delete only an explicitly approved quarantine set, after fresh SHA-256 checks."""
from i18n import tr, tf
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import time
import shutil
from engine import atomic_json

def signature(path):
    value=path.stat()
    return value.st_size,value.st_mtime_ns,value.st_ino

def no_links(path):
    for item in (path,*path.parents):
        value=item.lstat()
        if stat.S_ISLNK(value.st_mode) or getattr(value,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024):
            raise ValueError(tr('Ссылки не допускаются: ')+str(item))

def sha256(path,read_progress=None):
    before=signature(path);digest=hashlib.sha256()
    with path.open('rb') as stream:
        while block:=stream.read(4*1024*1024):
            digest.update(block)
            if read_progress:read_progress(len(block))
    if signature(path)!=before:raise OSError(tr('Файл изменился во время проверки: ')+str(path))
    return digest.hexdigest(),before

def prepare(journal_path,audit_path,approved_root):
    root=Path(approved_root).absolute();no_links(root);root=root.resolve(strict=True)
    if root==Path(root.anchor):raise ValueError(tr('Нельзя удалять содержимое корня диска.'))
    journal_path=Path(journal_path).resolve(strict=True);audit_path=Path(audit_path).resolve(strict=True)
    if journal_path.parent!=root or audit_path.parent!=root:raise ValueError(tr('Журнал и проверка должны находиться в одобренной папке.'))
    no_links(journal_path);no_links(audit_path)
    journal=json.loads(journal_path.read_text(encoding='utf-8'));audit=json.loads(audit_path.read_text(encoding='utf-8'))
    if not journal.get('finished') or audit.get('status')!='passed' or audit.get('failures'):
        raise ValueError(tr('Нет завершённой успешной проверки копий.'))
    if Path(audit['journal']).resolve()!=journal_path:raise ValueError(tr('Проверка относится к другому журналу.'))
    verified={os.path.normcase(str(Path(item['destination']).resolve())):item for item in audit['records']}
    if len(verified)!=audit['verified_files'] or len(journal['moves'])!=len(verified):raise ValueError(tr('Наборы проверки и журнала не совпадают.'))
    entries=[];seen=set()
    for item in journal['moves']:
        destination=Path(item['destination']).absolute()
        if destination.parent.resolve()!=root or not destination.resolve().is_relative_to(root):
            raise ValueError(tr('Удаление вне одобренной папки запрещено.'))
        key=os.path.normcase(str(destination.resolve()))
        if key in seen:raise ValueError(tr('Повтор пути в журнале.'))
        seen.add(key);record=verified.get(key);keeper=Path(item['keeper']).absolute()
        if not record or record['sha256']!=item['sha256'] or record['size']!=item['size']:
            raise ValueError(tr('Контрольная сумма журнала не совпадает с проверкой.'))
        if Path(record['keeper']).resolve()!=keeper.resolve():raise ValueError(tr('Изменился путь основной копии.'))
        if keeper.resolve().is_relative_to(root):raise ValueError(tr('Основная копия находится в папке удаления.'))
        if item.get('state') not in ('moved','purged'):raise ValueError(tr('Изменилось состояние файла: ')+item.get('state',''))
        entries.append((item,destination,keeper))
    return root,journal_path,journal,entries

def purge(journal_path,audit_path,approved_root,*,execute=False,progress=lambda message:None):
    root,journal_path,journal,entries=prepare(journal_path,audit_path,approved_root)
    if not execute:return dict(status='ready',files=len(entries),bytes=sum(item['size'] for item,destination,keeper in entries),root=str(root))
    import msvcrt
    ledger_path=root/'purge-ledger.jsonl';report_path=root/'purge-report.json';status_path=root/'purge-status.json'
    lock=(root/'purge.lock').open('a+b')
    if lock.tell()==0:lock.write(b'0');lock.flush()
    lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    try:
        original_sig=signature(journal_path);known={}
        if ledger_path.exists():
            raw=ledger_path.read_bytes();lines=raw.splitlines(keepends=True);offset=0;repaired=False
            for number,line in enumerate(lines):
                if not line.strip():offset+=len(line);continue
                try:row=json.loads(line.decode('utf-8'))
                except (ValueError,UnicodeError):
                    if number!=len(lines)-1:raise
                    # Only an interrupted final append may be discarded.
                    tail=root/('purge-ledger-interrupted-tail-'+str(time.time_ns())+'.bin')
                    tail.write_bytes(raw[offset:])
                    with ledger_path.open('r+b') as stream:stream.truncate(offset);stream.flush();os.fsync(stream.fileno())
                    repaired=True;break
                known[os.path.normcase(str(Path(row['destination']).resolve()))]=row;offset+=len(line)
            if raw and not repaired and not raw.endswith(b'\n'):
                with ledger_path.open('ab') as stream:stream.write(b'\n');stream.flush();os.fsync(stream.fileno())
        backup=root/'restore-before-purge.json'
        if not backup.exists():shutil.copy2(journal_path,backup)
        started=time.time();free_before=shutil.disk_usage(root).free;deleted=[];already=[];failures=[];read_bytes=0;last_output=0
        ledger=ledger_path.open('a',encoding='utf-8')
        def append(row):
            ledger.write(json.dumps(row,ensure_ascii=False)+'\n');ledger.flush();os.fsync(ledger.fileno())
        def read_chunk(size):
            nonlocal read_bytes
            read_bytes+=size
        try:
            for index,(item,destination,keeper) in enumerate(entries,1):
                if signature(journal_path)!=original_sig:
                    failures.append(dict(destination=str(destination),error=tr('Журнал изменён другим процессом; удаление остановлено.')));break
                key=os.path.normcase(str(destination.resolve()))
                try:
                    no_links(keeper)
                    if not keeper.is_file() or keeper.stat().st_size!=item['size']:raise OSError(tr('Основная копия отсутствует или изменила размер.'))
                    keeper_digest,keeper_sig=sha256(keeper,read_chunk)
                    if keeper_digest!=item['sha256']:raise OSError(tr('Основная копия больше не совпадает по SHA-256.'))
                    if not destination.exists():
                        previous=known.get(key)
                        if not previous or previous.get('sha256')!=item['sha256'] or previous.get('state') not in ('planned','purged'):
                            raise FileNotFoundError(tr('Лишняя копия исчезла до зарегистрированного удаления.'))
                        already.append(str(destination));item.update(state='purged',purged_at=previous.get('time',time.time()));continue
                    no_links(destination)
                    if destination.stat().st_size!=item['size']:raise OSError(tr('Лишняя копия изменила размер.'))
                    digest,destination_sig=sha256(destination,read_chunk)
                    if digest!=item['sha256']:raise OSError(tr('Лишняя копия больше не совпадает по SHA-256.'))
                    if signature(keeper)!=keeper_sig or signature(destination)!=destination_sig:raise OSError(tr('Файл изменился перед удалением.'))
                    plan=dict(destination=str(destination),keeper=str(keeper),size=item['size'],sha256=digest,time=time.time(),state='planned')
                    append(plan)
                    if signature(journal_path)!=original_sig or signature(keeper)!=keeper_sig or signature(destination)!=destination_sig:
                        raise OSError(tr('Исходные данные изменились; удаление не выполнено.'))
                    try:destination.unlink()
                    except PermissionError:
                        # Only the verified, explicitly approved redundant file.
                        destination.chmod(destination.stat().st_mode|stat.S_IWRITE);destination.unlink()
                    plan.update(state='purged',time=time.time());append(plan);known[key]=plan
                    deleted.append(dict(destination=str(destination),size=item['size'],sha256=digest,keeper=str(keeper)))
                    item.update(state='purged',purged_at=plan['time'])
                except Exception as error:
                    failures.append(dict(destination=str(destination),error=str(error)))
                if index%25==0 or time.time()-last_output>20 or index==len(entries):
                    status=dict(status='deleting',checked_files=index,total_files=len(entries),deleted_files=len(deleted),already_deleted=len(already),deleted_bytes=sum(row['size'] for row in deleted),failures=len(failures),read_bytes=read_bytes,elapsed_seconds=time.time()-started)
                    atomic_json(status_path,status)
                    if time.time()-last_output>30 or index==len(entries):progress(status);last_output=time.time()
        finally:ledger.close()
        if signature(journal_path)==original_sig:
            journal.update(purged_at=time.time(),purged_files=sum(item.get('state')=='purged' for item,destination,keeper in entries),purge_report=str(report_path))
            atomic_json(journal_path,journal)
        report=dict(status='complete' if not failures else 'attention',started=started,finished=time.time(),approved_root=str(root),expected_files=len(entries),deleted_files=len(deleted),already_deleted=len(already),deleted_bytes=sum(row['size'] for row in deleted),failures=failures,remaining_targets=[str(destination) for item,destination,keeper in entries if destination.exists()],free_before=free_before,free_after=shutil.disk_usage(root).free,read_bytes=read_bytes,originals_preserved=True,journal=str(journal_path),ledger=str(ledger_path),records=deleted)
        atomic_json(report_path,report);atomic_json(status_path,{key:value for key,value in report.items() if key!='records'})
        return report
    finally:lock.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--execute',action='store_true');args=parser.parse_args()
    root=Path(args.root)
    result=purge(root/'restore.json',root/'independent-verification.json',root,execute=args.execute,progress=lambda value:print(json.dumps(value,ensure_ascii=True),flush=True))
    print(json.dumps({key:value for key,value in result.items() if key!='records'},ensure_ascii=True),flush=True)
    raise SystemExit(0 if result['status'] in ('ready','complete') else 2)
