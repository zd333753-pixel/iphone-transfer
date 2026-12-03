"""Plan and COPY a unique flat media collection; source archives are never removed."""
from i18n import tr, tf
from pathlib import Path
import hashlib
import os
import shutil
import time
import uuid
import json
from media_services import MEDIA,VIDEOS,SKIP,_sig,_sha,_reparse,_check,_json,_OperationProgress

SUPPORT={'.aae','.xmp','.dat','.thm'}

def _collect(roots,destination,include_videos,cancel):
    seen=set();files=[]
    for number,root in enumerate(roots,1):
        root=Path(root).resolve()
        if not root.is_dir():raise FileNotFoundError(str(root))
        if destination.is_relative_to(root) or root.is_relative_to(destination):
            raise ValueError(tr('Общая папка должна находиться отдельно от исходных архивов.'))
        def failed(error):raise error
        for directory,dirs,names in os.walk(root,followlinks=False,onerror=failed):
            base=Path(directory)
            dirs[:]=sorted(d for d in dirs if d.casefold() not in SKIP and not _reparse(base/d))
            for name in sorted(names):
                _check(cancel);path=base/name
                if _reparse(path):continue
                suffix=path.suffix.lower()
                apple_double=False
                if name.startswith('._'):
                    with path.open('rb') as stream:apple_double=stream.read(4)==b'\x00\x05\x16\x07'
                media=suffix in MEDIA and (include_videos or suffix not in VIDEOS)
                support=suffix in SUPPORT or 'mutations' in {p.casefold() for p in path.parts} and suffix not in MEDIA
                if apple_double:media=False;support=True
                if not (media or support):continue
                key=os.path.normcase(str(path.resolve()))
                if key in seen:continue
                seen.add(key);signature=_sig(path)
                if media and signature[0]==0:raise ValueError(tr('Пустой медиафайл требует проверки: ')+str(path))
                relative=str(Path('_metadata')/f'source-{number:02d}'/path.relative_to(root)) if support else None
                files.append(dict(source=str(path.resolve()),signature=list(signature),size=signature[0],support=support,relative=relative))
    return files

def create_collection_plan(roots,destination,progress=lambda message:None,cancel=None,*,include_videos=True):
    destination=Path(destination).resolve()
    if 'afc' in {p.casefold() for p in destination.parts}:raise ValueError(tr('Выберите новую папку вне защищённого архива AFC.'))
    metrics=_OperationProgress(progress,'collection_plan');metrics.set_stage('enumerate',tr('Составление плана общей медиатеки…'))
    files=_collect(roots,destination,include_videos,cancel)
    if not files:raise ValueError(tr('В выбранных папках нет фото и видео.'))
    source_bytes=sum(item['size'] for item in files)
    # Reserve an upper bound for checking already-written destination files.
    # Tighten it after deduplication without moving the displayed work backwards.
    metrics.files_total=2*len(files);metrics.bytes_total=2*source_bytes
    groups={};support=[]
    for item in files:
        _check(cancel);source=Path(item['source']);metrics.set_stage('hash',tr('Сверка содержимого: ')+source.name)
        digest=_sha(source,cancel,metrics.add_bytes)
        if list(_sig(source))!=item['signature']:raise OSError(tr('Исходный файл изменился: ')+str(source))
        item=dict(item,sha256=digest)
        if item['support']:support.append(item)
        else:groups.setdefault(digest,[]).append(item)
        metrics.file_complete()
    media=[];used=set()
    for digest,sources in sorted(groups.items()):
        sources.sort(key=lambda item:('afc' not in {p.casefold() for p in Path(item['source']).parts},item['source'].casefold()))
        first=sources[0];name=Path(first['source']).name
        if name.casefold() in used:
            path=Path(name);stem=path.stem[:180];name=f'{stem}_{digest[:16]}{path.suffix}'
            if name.casefold() in used:name=f'{stem}_{digest}{path.suffix}'
        if name.casefold() in used:raise ValueError(tr('Не удалось однозначно назвать файл: ')+name)
        used.add(name.casefold())
        media.append(dict(source=first['source'],signature=first['signature'],size=first['size'],sha256=digest,relative=name,support=False,equivalent_sources=[s['source'] for s in sources]))
    items=media+support
    existing=[]
    for item in items:
        target=(destination/item['relative']).resolve()
        if not target.is_relative_to(destination):raise ValueError(tr('Путь выходит за пределы общей папки.'))
        if target.exists():existing.append((item,target))
    metrics.files_total=len(files)+len(existing);metrics.bytes_total=source_bytes+sum(item['size'] for item,target in existing)
    existing_bytes=0
    for item,target in existing:
        _check(cancel);before=_sig(target);metrics.set_stage('verify_target',tr('Сверка уже записанного файла: ')+target.name)
        if before[0]!=item['size'] or _sha(target,cancel,metrics.add_bytes)!=item['sha256'] or _sig(target)!=before:
            raise FileExistsError(tr('В общей папке уже существует другой файл: ')+str(target))
        existing_bytes+=item['size'];metrics.file_complete()
    probe=destination
    while not probe.exists():probe=probe.parent
    free=shutil.disk_usage(probe).free;required=sum(item['size'] for item in items)
    missing=required-existing_bytes
    plan=dict(version=1,created=time.time(),operation='copy_unique_media',destination=str(destination),roots=[str(Path(r).resolve()) for r in roots],include_videos=include_videos,source_media_files=sum(not item['support'] for item in files),unique_media_files=len(media),support_files=len(support),bytes=required,remaining_bytes=missing,existing_verified_files=len(existing),free_bytes=free,can_copy=free>=missing+512*1024*1024,items=items,sources_untouched=True)
    metrics.complete(tf('План готов: {0} уникальных фото и видео.', f'{len(media)}'))
    return plan

def copy_collection(plan,progress=lambda message:None,cancel=None):
    if plan.get('operation')!='copy_unique_media' or plan.get('version')!=1:raise ValueError(tr('Неверный план медиатеки.'))
    root=Path(plan['destination']).resolve()
    if 'afc' in {p.casefold() for p in root.parts}:raise ValueError(tr('Защищённый архив AFC не меняется.'))
    for source_root in plan['roots']:
        source_root=Path(source_root).resolve()
        if root.is_relative_to(source_root) or source_root.is_relative_to(root):raise ValueError(tr('Общая папка пересекается с исходным архивом.'))
    destinations=[];needed=0
    for item in plan['items']:
        relative=Path(item['relative'])
        if relative.is_absolute() or '..' in relative.parts:raise ValueError(tr('Небезопасное имя файла в плане.'))
        destination=(root/relative).resolve()
        if not destination.is_relative_to(root):raise ValueError(tr('Путь выходит за пределы общей папки.'))
        if not destination.exists():needed+=item['size']
        destinations.append(destination)
    probe=root
    while not probe.exists():probe=probe.parent
    if shutil.disk_usage(probe).free<needed+512*1024*1024:raise OSError(tr('Недостаточно места для общей папки. Исходные архивы сохранены.'))
    root.mkdir(parents=True,exist_ok=True)
    data=root/'_program';data.mkdir(exist_ok=True)
    journal_path=data/'collection-manifest.json'
    ledger_path=data/('collection-verified-'+uuid.uuid4().hex+'.jsonl')
    report=dict(version=1,started=time.time(),destination=str(root),operation='copy_unique_media',status='running',files=[],sources_untouched=True,verification_ledger=str(ledger_path))
    _json(journal_path,report)
    last_checkpoint=time.monotonic()
    metrics=_OperationProgress(progress,'collection_copy');metrics.files_total=len(plan['items'])
    metrics.bytes_total=sum(item['size']*(2 if destination.exists() else 3) for item,destination in zip(plan['items'],destinations))
    for item,destination in zip(plan['items'],destinations):
        _check(cancel);source=Path(item['source']);before=_sig(source)
        if list(before)!=item['signature']:raise OSError(tr('После планирования исходный файл изменился: ')+str(source))
        if destination.exists():
            metrics.set_stage('verify_target',tr('Проверка уже записанного файла: ')+destination.name)
            if _sha(destination,cancel,metrics.add_bytes)!=item['sha256']:raise FileExistsError(tr('В общей папке уже существует другой файл: ')+str(destination))
            metrics.set_stage('hash',tr('Проверка исходного файла: ')+source.name)
            if _sha(source,cancel,metrics.add_bytes)!=item['sha256'] or _sig(source)!=before:raise OSError(tr('Исходный файл изменился.'))
        else:
            destination.parent.mkdir(parents=True,exist_ok=True)
            temporary=destination.with_name('.'+uuid.uuid4().hex+'.part')
            try:
                metrics.set_stage('copy',tr('Копирование в общую папку: ')+source.name);digest=hashlib.sha256()
                with source.open('rb') as src,temporary.open('xb') as out:
                    while block:=src.read(4*1024*1024):
                        _check(cancel);out.write(block);digest.update(block);metrics.add_bytes(len(block))
                    out.flush();os.fsync(out.fileno())
                if _sig(source)!=before or temporary.stat().st_size!=item['size'] or digest.hexdigest()!=item['sha256']:raise OSError(tr('Исходный файл изменился во время копирования.'))
                metrics.set_stage('verify_target',tr('Сверка записанной копии: ')+source.name)
                if _sha(temporary,cancel,metrics.add_bytes)!=item['sha256']:raise OSError(tr('Записанная копия не прошла проверку SHA-256.'))
                metrics.set_stage('hash',tr('Контрольное чтение исходного файла: ')+source.name)
                if _sha(source,cancel,metrics.add_bytes)!=item['sha256'] or _sig(source)!=before:raise OSError(tr('Контрольное чтение исходника не совпало.'))
                shutil.copystat(source,temporary)
                if destination.exists():raise FileExistsError(str(destination))
                temporary.rename(destination)
            finally:
                if temporary.exists():temporary.unlink()
        row=dict(source=str(source),destination=str(destination),sha256=item['sha256'],size=item['size'],support=item['support'],equivalent_sources=item.get('equivalent_sources',[str(source)]))
        # Persist each verified file without rewriting the entire growing manifest.
        # Restart still rechecks every existing target against the saved plan.
        with ledger_path.open('a',encoding='utf-8') as ledger:
            ledger.write(json.dumps(row,ensure_ascii=False)+'\n');ledger.flush();os.fsync(ledger.fileno())
        report['files'].append(row)
        if len(report['files'])%100==0 or time.monotonic()-last_checkpoint>=15:
            _json(journal_path,report);last_checkpoint=time.monotonic()
        metrics.file_complete()
    report.update(status='complete',finished=time.time(),media_files=plan['unique_media_files'],support_files=plan['support_files'],bytes=plan['bytes']);_json(journal_path,report)
    metrics.complete(tr('Единая медиатека скопирована и проверена.'))
    return dict(files=plan['unique_media_files'],bytes=plan['bytes'],destination=str(root),manifest=str(journal_path),sources_untouched=True)
