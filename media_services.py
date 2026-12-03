"""Local archive services. No function in this module deletes from an iPhone."""
from __future__ import annotations
from i18n import tr, tf
import collections
import contextlib
import datetime as dt
import hashlib
import html
import http.server
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import subprocess
import threading
import time
import urllib.parse
import uuid

PHOTOS={'.jpg','.jpeg','.heic','.heif','.png','.gif','.webp','.dng','.avif','.tif','.tiff','.bmp'}
VIDEOS={'.mov','.mp4','.m4v','.avi','.mkv','.3gp'}
MEDIA=PHOTOS|VIDEOS
SKIP={'_program','_migration','_duplicates','_backups','_thumbnails','.git','$recycle.bin','system volume information'}

class CancelledError(Exception):
    pass

def _check(cancel):
    if cancel is not None and cancel.is_set():raise CancelledError(tr('Операция остановлена'))

def _sig(path):
    st=Path(path).stat()
    return st.st_size,st.st_mtime_ns,st.st_ino

def _sha(path,cancel=None,on_bytes=None):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while True:
            _check(cancel); chunk=stream.read(4*1024*1024)
            if not chunk:break
            digest.update(chunk)
            if on_bytes is not None:on_bytes(len(chunk))
    return digest.hexdigest()

class _OperationProgress:
    """Optional structured metrics alongside the original string callback API."""
    STAGES={'enumerate': 'Составление списка', 'hash': 'Проверка содержимого', 'verify_source': 'Проверка дубликата', 'verify_keeper': 'Проверка основной копии', 'copy': 'Копирование', 'verify_target': 'Проверка записанной копии', 'reverify_keeper': 'Повторная проверка основной копии', 'verify_quarantine': 'Проверка файла карантина', 'restore_copy': 'Восстановление файла', 'verify_restored': 'Проверка восстановленного файла', 'commit': 'Сохранение результата', 'complete': 'Завершено'}
    def __init__(self,callback,operation):
        self.callback=callback; self.operation=operation; self.started=time.monotonic()
        self.files_done=0; self.files_total=None; self.bytes_done=0; self.bytes_total=None
        self.stage='enumerate'; self.message=tr('Подготовка списка файлов')
        self.last_emit=None
    def emit(self,*,force=False,announce=False):
        now=time.monotonic()
        if not force and self.last_emit is not None and now-self.last_emit<.25:return
        self.last_emit=now; elapsed=max(0.0,now-self.started)
        speed=self.bytes_done/elapsed if elapsed>0 and self.bytes_done else 0.0
        eta=None
        if self.stage=='complete':eta=0.0
        elif self.bytes_total is not None and elapsed>=.5 and speed>0:
            eta=max(0.0,(self.bytes_total-self.bytes_done)/speed)
        percent=None
        if self.stage=='complete':percent=100.0
        elif self.bytes_total is not None:
            percent=100.0*self.bytes_done/self.bytes_total if self.bytes_total else 0.0
            # Final file commitment (unlink + durable moved journal) is work too.
            if self.files_total is not None and self.files_done<self.files_total:percent=min(percent,99.0)
        detail=getattr(self.callback,'detail',None)
        if callable(detail):
            detail(dict(operation=self.operation,stage=tr(self.STAGES[self.stage]),stage_id=self.stage,message=self.message,
                        files_done=self.files_done,files_total=self.files_total,
                        bytes_done=self.bytes_done,bytes_total=self.bytes_total,
                        elapsed_seconds=elapsed,speed_bytes_per_second=speed,
                        eta_seconds=eta,percent=percent))
        if announce:self.callback(self.message)
    def set_stage(self,stage,message):
        self.stage=stage; self.message=message; self.emit(force=True,announce=True)
    def add_bytes(self,size):
        self.bytes_done+=size; self.emit()
    def file_complete(self):
        self.files_done+=1; self.emit(force=True)
    def complete(self,message):self.set_stage('complete',message)

def _reparse(path):
    try:
        st=Path(path).lstat()
        return stat.S_ISLNK(st.st_mode) or bool(getattr(st,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024))
    except OSError:return True

def _json(path,data):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    with temporary.open('x',encoding='utf-8') as output:
        json.dump(data,output,ensure_ascii=False,indent=2); output.flush(); os.fsync(output.fileno())
    os.replace(temporary,path)

def _walk(root):
    root=Path(root)
    # Resolving a deliberately selected archive root supports the existing D→E junction.
    root=root.resolve()
    if root.is_file():
        if root.suffix.lower() in MEDIA:yield root
        return
    for directory,dirs,files in os.walk(root,followlinks=False):
        base=Path(directory)
        dirs[:]=sorted(d for d in dirs if d.casefold() not in SKIP and not _reparse(base/d))
        for name in sorted(files):
            path=base/name
            if path.suffix.lower() in MEDIA and not _reparse(path):yield path

def _item(path,obj=None,digest=''):
    path=Path(path).resolve(); st=path.stat(); obj=obj or {}
    stamp=obj.get('mtime') or dt.datetime.fromtimestamp(st.st_mtime).isoformat()
    album=tr('Версии с правками') if 'mutations' in {p.casefold() for p in path.parts} else str(stamp)[:7]
    return dict(id=str(path),path=str(path),name=path.name,size=st.st_size,
                kind='video' if path.suffix.lower() in VIDEOS else 'photo',date=str(stamp),
                album=album,source='archive',obj=obj,sha256=digest)

def load_catalog(root):
    root=Path(root).resolve(); result={}
    # Flat unified collections have their own verified-copy manifest.
    collection=root/'_program'/'collection-manifest.json'
    if collection.is_file():
        try:
            data=json.loads(collection.read_text(encoding='utf-8'))
            for row in data.get('files',[]):
                if row.get('support'):continue
                path=Path(row['destination']).resolve()
                if path.is_relative_to(root) and path.suffix.lower() in MEDIA and path.is_file() and path.stat().st_size==row['size']:
                    result[str(path)]=_item(path,digest=row['sha256'])
        except (OSError,ValueError,TypeError,KeyError):pass
    manifests=[root/'_program'/'manifest.sqlite']
    sessions=root/'_program'/'sessions'
    if sessions.is_dir():manifests+=sorted(sessions.glob('*/manifest.sqlite'))
    for manifest in manifests:
        if not manifest.is_file():continue
        try:
            with contextlib.closing(sqlite3.connect(manifest.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
                rows=db.execute('SELECT destination,obj,sha256,status,size FROM files').fetchall()
            for destination,raw,digest,status,size in rows:
                if status not in {'verified','deleted','delete_pending'}:continue
                path=Path(destination).resolve()
                if path.suffix.lower() not in MEDIA or not path.is_relative_to(root):continue
                try:
                    if path.is_file() and path.stat().st_size==size:
                        result[str(path)]=_item(path,json.loads(raw),digest)
                except (OSError,ValueError,TypeError):continue
        except sqlite3.Error:continue
    afc=root/'AFC'
    if afc.is_dir():
        for path in _walk(afc):
            try:
                if str(path) not in result:result[str(path)]=_item(path)
            except OSError:continue
    return sorted(result.values(),key=lambda item:(item['date'],item['path']),reverse=True)

def get_thumb(path,cache_dir):
    from PIL import Image,ImageOps
    path=Path(path).resolve(); sig=_sig(path)
    token=hashlib.sha256((str(path)+repr(sig)).encode()).hexdigest()
    cache=Path(cache_dir); cache.mkdir(parents=True,exist_ok=True); target=cache/(token+'.jpg')
    if target.is_file():return str(target)
    if path.suffix.lower() in VIDEOS:
        import av
        with av.open(str(path)) as video:
            stream=video.streams.video[0]
            for frame in video.decode(stream):
                image=frame.to_image(); break
            else:raise ValueError(tr('В видео нет доступного кадра'))
    else:
        if path.suffix.lower() in {'.heic','.heif','.avif'}:
            import pillow_heif
            pillow_heif.register_heif_opener()
        with Image.open(path) as original:
            image=ImageOps.exif_transpose(original).convert('RGB')
    image=ImageOps.fit(image.convert('RGB'),(280,220),method=Image.Resampling.LANCZOS)
    temporary=cache/(token+'.'+uuid.uuid4().hex+'.tmp')
    image.save(temporary,format='JPEG',quality=85)
    os.replace(temporary,target)
    return str(target)

def scan_duplicates(roots,progress=lambda message:None,cancel=None):
    metrics=_OperationProgress(progress,'scan'); metrics.set_stage('enumerate',tr('Составление списка фото и видео…'))
    sizes=collections.defaultdict(list); seen=set(); enumerated=0
    for root in roots:
        for path in _walk(root):
            _check(cancel)
            identity=os.path.normcase(str(path.resolve()))
            if identity in seen:continue
            seen.add(identity)
            try:
                size=path.stat().st_size
                if size:sizes[size].append(path)
            except OSError:continue
            enumerated+=1; metrics.message=tf('Найдено файлов: {0}', f'{enumerated}'); metrics.emit()
    candidates=[(size,paths) for size,paths in sizes.items() if len(paths)>1]
    total=sum(len(paths) for size,paths in candidates); index=0; groups=[]
    metrics.files_total=total; metrics.bytes_total=sum(size*len(paths) for size,paths in candidates)
    metrics.set_stage('hash',tr('Проверка файлов одинакового размера…'))
    for size,paths in candidates:
        hashes=collections.defaultdict(list)
        for path in paths:
            _check(cancel); index+=1
            metrics.set_stage('hash',tf('Проверка содержимого: {0} из {1} · {2}', f'{index}', f'{total}', f'{path.name}'))
            before=_sig(path)
            if before[0]!=size:raise OSError(tr('Файл изменился после составления списка: ')+str(path))
            digest=_sha(path,cancel,metrics.add_bytes)
            if _sig(path)!=before:raise OSError(tr('Файл изменился во время проверки: ')+str(path))
            hashes[digest].append(dict(path=str(path),size=size,sha256=digest))
            metrics.file_complete()
        for group in hashes.values():
            if len(group)>1:
                # Stable, manifest-backed AFC paths always become the keeper.
                group.sort(key=lambda row:(not _protected(row['path']),str(row['path']).casefold()))
                groups.append(group)
    metrics.complete(tf('Проверка завершена. Найдено групп дубликатов: {0}', f'{len(groups)}'))
    return sorted(groups,key=lambda group:group[0]['size']*(len(group)-1),reverse=True)

_COLLECTION_PROTECTION_CACHE={}
_COLLECTION_PROTECTION_LOCK=threading.Lock()

def _collection_master(root):
    """Validate a collection marker once per manifest version, not once per photo."""
    manifest=root/'_program'/'collection-manifest.json'
    try:signature=_sig(manifest)
    except OSError:return False
    key=os.path.normcase(str(root))
    with _COLLECTION_PROTECTION_LOCK:
        cached=_COLLECTION_PROTECTION_CACHE.get(key)
        if cached is not None and cached[0]==signature:return cached[1]
        try:
            data=json.loads(manifest.read_text(encoding='utf-8'))
            valid=(isinstance(data,dict) and data.get('version')==1 and
                   data.get('operation')=='copy_unique_media' and data.get('sources_untouched') is True and
                   data.get('status') in {'running','complete'} and isinstance(data.get('files'),list) and
                   Path(data.get('destination','')).resolve()==root)
        except (OSError,ValueError,TypeError):valid=False
        if len(_COLLECTION_PROTECTION_CACHE)>=256:_COLLECTION_PROTECTION_CACHE.pop(next(iter(_COLLECTION_PROTECTION_CACHE)))
        _COLLECTION_PROTECTION_CACHE[key]=(signature,valid)
        return valid

def _protected(path):
    path=Path(path)
    if 'afc' in {part.casefold() for part in path.parts}:return True
    path=path.resolve()
    directory=path if path.is_dir() else path.parent
    return any(_collection_master(parent) for parent in (directory,*directory.parents))

def quarantine_duplicates(groups,destination,progress=lambda message:None,cancel=None,*,direct=False):
    root=Path(destination).resolve()
    if _protected(root):raise ValueError(tr('Для дубликатов выберите папку вне защищённого архива AFC или общей медиатеки.'))
    root.mkdir(parents=True,exist_ok=True)
    if _reparse(root):raise ValueError(tr('Папка карантина не должна быть ссылкой'))
    stamp=dt.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
    quarantine=root/('Дубли_'+stamp) if direct else root/'_duplicates'/stamp
    if quarantine.parent.exists() and _reparse(quarantine.parent):raise ValueError(tr('Папка карантина не должна быть ссылкой'))
    quarantine.mkdir(parents=True,exist_ok=False)
    journal=dict(created=time.time(),root=str(root),moves=[],skipped=[])
    journal_path=quarantine/'restore.json'; _json(journal_path,journal)
    metrics=_OperationProgress(progress,'quarantine'); metrics.set_stage('enumerate',tr('Подготовка дубликатов к перемещению…'))
    planned=[]; seen_sources=set()
    for group in groups:
        _check(cancel)
        if len(group)<2:continue
        keeper=Path(group[0]['path']).resolve()
        expected=group[0]['sha256']
        for candidate in group[1:]:
            _check(cancel); source=Path(candidate['path'])
            if _reparse(source):
                journal['skipped'].append(dict(path=str(source),reason=tr('Ссылка'))); continue
            source=source.resolve()
            if source==keeper or _protected(source):
                journal['skipped'].append(dict(path=str(source),reason=tr('Проверенный архив сохраняется'))); continue
            identity=os.path.normcase(str(source))
            if identity in seen_sources:
                journal['skipped'].append(dict(path=str(source),reason=tr('Файл уже включён в список'))); continue
            seen_sources.add(identity)
            signature=_sig(source)
            planned.append((source,keeper,expected,signature))
            metrics.message=tf('Подготовлено дубликатов: {0}', f'{len(planned)}'); metrics.emit()
    metrics.files_total=len(planned); metrics.bytes_total=sum(row[3][0]*5 for row in planned)
    _json(journal_path,journal)
    moved=0; total=0
    for source,keeper,expected,planned_signature in planned:
        _check(cancel)
        signature=_sig(source); keeper_signature=_sig(keeper)
        if signature!=planned_signature:raise OSError(tr('Файл изменился после составления списка: ')+str(source))
        metrics.set_stage('verify_source',tr('Проверка исходного дубликата: ')+source.name)
        if _sha(source,cancel,metrics.add_bytes)!=expected:
            raise OSError(tr('Содержимое изменилось; файл оставлен: ')+str(source))
        metrics.set_stage('verify_keeper',tr('Проверка основной копии: ')+keeper.name)
        if _sha(keeper,cancel,metrics.add_bytes)!=expected:
            raise OSError(tr('Содержимое изменилось; файл оставлен: ')+str(source))
        if signature!=_sig(source) or keeper_signature!=_sig(keeper):raise OSError(tr('Файл изменился во время проверки'))
        target=quarantine/(uuid.uuid4().hex[:12]+'_'+source.name)
        entry=dict(source=str(source),destination=str(target),keeper=str(keeper),sha256=expected,size=signature[0],state='planned')
        journal['moves'].append(entry); _json(journal_path,journal)
        # copy+verify+unlink also handles cross-volume moves with no source loss on errors.
        metrics.set_stage('copy',tr('Копирование дубликата: ')+source.name)
        with source.open('rb') as src,target.open('xb') as out:
            while True:
                _check(cancel); block=src.read(4*1024*1024)
                if not block:break
                out.write(block); metrics.add_bytes(len(block))
            out.flush(); os.fsync(out.fileno())
        metrics.set_stage('verify_target',tr('Проверка записанной копии: ')+source.name)
        if _sha(target,cancel,metrics.add_bytes)!=expected or _sig(source)!=signature:
            raise OSError(tr('Копия карантина не прошла проверку; оригинал сохранён'))
        metrics.set_stage('reverify_keeper',tr('Повторная проверка основной копии: ')+keeper.name)
        if _sha(keeper,cancel,metrics.add_bytes)!=expected or _sig(keeper)!=keeper_signature:
            raise OSError(tr('Основная копия изменилась; оригинал сохранён'))
        _check(cancel)
        shutil.copystat(source,target)
        metrics.set_stage('commit',tr('Завершение перемещения: ')+source.name)
        _check(cancel)
        source.unlink(); entry['state']='moved'; _json(journal_path,journal)
        moved+=1; total+=signature[0]; metrics.file_complete()
    journal.update(finished=time.time(),moved_files=moved,moved_bytes=total); _json(journal_path,journal)
    metrics.complete(tf('Перемещение завершено: {0} файлов', f'{moved}'))
    return dict(files=moved,bytes=total,skipped=len(journal['skipped']),journal=str(journal_path),destination=str(quarantine))

def restore_duplicates(journal_path,progress=lambda message:None,cancel=None):
    """Restore quarantined duplicates without replacing any existing source path."""
    journal_path=Path(journal_path).resolve()
    journal=json.loads(journal_path.read_text(encoding='utf-8'))
    quarantine=journal_path.parent
    metrics=_OperationProgress(progress,'restore'); metrics.set_stage('enumerate',tr('Подготовка восстановления файлов…'))
    planned=[entry for entry in journal.get('moves',[]) if entry.get('state') in {'moved','restoring'}]
    metrics.files_total=len(planned); metrics.bytes_total=sum(entry['size']*4 for entry in planned)
    restored=0; total=0
    for entry in planned:
        _check(cancel)
        quarantined=Path(entry['destination']).resolve(); source=Path(entry['source']); keeper=Path(entry['keeper']).resolve()
        if not quarantined.is_relative_to(quarantine) or quarantined==journal_path:
            raise ValueError(tr('Неверный путь файла в журнале карантина'))
        if source.exists() or source.is_symlink():raise FileExistsError(tr('Путь уже занят: ')+str(source))
        if _reparse(quarantined):raise ValueError(tr('Файл карантина не должен быть ссылкой'))
        signature=_sig(quarantined); keeper_signature=_sig(keeper); expected=entry['sha256']
        metrics.set_stage('verify_quarantine',tr('Проверка файла карантина: ')+source.name)
        if signature[0]!=entry['size'] or _sha(quarantined,cancel,metrics.add_bytes)!=expected:
            raise OSError(tr('Контрольная сумма изменилась; восстановление остановлено'))
        metrics.set_stage('verify_keeper',tr('Проверка основной копии: ')+keeper.name)
        if _sha(keeper,cancel,metrics.add_bytes)!=expected:
            raise OSError(tr('Контрольная сумма изменилась; восстановление остановлено'))
        if signature!=_sig(quarantined) or keeper_signature!=_sig(keeper):raise OSError(tr('Файл изменился во время проверки'))
        source.parent.mkdir(parents=True,exist_ok=True)
        # Reject redirected restoration paths, including a junction in any parent.
        if any(_reparse(parent) for parent in (source.parent,*source.parents) if parent.exists()):
            raise ValueError(tr('Восстановление через ссылку не разрешено'))
        entry['state']='restoring'; _json(journal_path,journal)
        created=False
        try:
            metrics.set_stage('restore_copy',tr('Восстановление файла: ')+source.name)
            with quarantined.open('rb') as src,source.open('xb') as out:
                created=True
                while True:
                    _check(cancel); chunk=src.read(4*1024*1024)
                    if not chunk:break
                    out.write(chunk); metrics.add_bytes(len(chunk))
                out.flush(); os.fsync(out.fileno())
            metrics.set_stage('verify_restored',tr('Проверка восстановленного файла: ')+source.name)
            if _sha(source,cancel,metrics.add_bytes)!=expected or _sig(quarantined)!=signature:
                raise OSError(tr('Восстановленный файл не прошёл проверку'))
            shutil.copystat(quarantined,source)
        except BaseException:
            if created and source.exists():source.unlink()
            entry['state']='moved'; _json(journal_path,journal)
            raise
        metrics.set_stage('commit',tr('Сохранение результата: ')+source.name)
        entry['state']='restored'; entry['restored_at']=time.time(); _json(journal_path,journal)
        # Keep the quarantine copy until a separate explicit cleanup operation.
        restored+=1; total+=entry['size']; metrics.file_complete()
    journal['last_restored_at']=time.time(); _json(journal_path,journal)
    metrics.complete(tf('Восстановление завершено: {0} файлов', f'{restored}'))
    return dict(files=restored,bytes=total,journal=str(journal_path),destination=str(Path(journal['root']).resolve()))

def read_photo_albums(database_path):
    """Read named user albums from a local, read-only iOS Photos database snapshot."""
    database_path=Path(database_path).resolve()
    if not database_path.is_file():raise FileNotFoundError(str(database_path))
    def quote(identifier):return '"'+identifier.replace('"','""')+'"'
    with contextlib.closing(sqlite3.connect(database_path.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'ZASSET','ZGENERICALBUM'}<=tables:raise ValueError(tr('Неизвестная структура базы альбомов Фото'))
        asset_columns={row[1] for row in db.execute('PRAGMA table_info(ZASSET)')}
        album_columns={row[1] for row in db.execute('PRAGMA table_info(ZGENERICALBUM)')}
        if not {'Z_PK','ZDIRECTORY','ZFILENAME'}<=asset_columns or not {'Z_PK','ZTITLE'}<=album_columns:
            raise ValueError(tr('База Фото не содержит полей альбомов и файлов'))
        relations=[]
        for table in sorted(tables):
            if not re.fullmatch(r'Z_\d+ASSETS',table):continue
            columns={row[1] for row in db.execute('PRAGMA table_info('+quote(table)+')')}
            albums=[column for column in columns if re.fullmatch(r'Z_\d+ALBUMS',column)]
            assets=[column for column in columns if re.fullmatch(r'Z_\d+ASSETS',column)]
            if len(albums)==len(assets)==1:relations.append((table,albums[0],assets[0]))
        if not relations:raise ValueError(tr('Не найдена таблица состава альбомов Фото'))
        albums={}
        for table,album_column,asset_column in relations:
            where=["g.ZTITLE IS NOT NULL","TRIM(g.ZTITLE)<>''"]
            if 'ZKIND' in album_columns:where.append('g.ZKIND=2')
            if 'ZTRASHEDSTATE' in album_columns:where.append('COALESCE(g.ZTRASHEDSTATE,0)=0')
            if 'ZTRASHEDSTATE' in asset_columns:where.append('COALESCE(a.ZTRASHEDSTATE,0)=0')
            query=('SELECT g.Z_PK,g.ZTITLE,a.ZDIRECTORY,a.ZFILENAME FROM ZGENERICALBUM g JOIN '+quote(table)+
                   ' m ON m.'+quote(album_column)+'=g.Z_PK JOIN ZASSET a ON a.Z_PK=m.'+quote(asset_column)+
                   ' WHERE '+' AND '.join(where))
            for identifier,name,directory,filename in db.execute(query):
                if not directory or not filename or '/' in filename or '\\' in filename:continue
                parts=directory.replace('\\','/').strip('/').split('/')
                if any(part in {'','..','.'} for part in parts):continue
                album=albums.setdefault(identifier,dict(id=str(identifier),name=name.strip(),paths=set()))
                album['paths'].add('/'+'/'.join(parts)+'/'+filename)
        return sorted([dict(id=row['id'],name=row['name'],paths=sorted(row['paths'])) for row in albums.values() if row['paths']],key=lambda row:(row['name'].casefold(),row['id']))

def verified_copy(items,target,progress=lambda message:None,cancel=None):
    target=Path(target).resolve(); target.mkdir(parents=True,exist_ok=True)
    if _reparse(target):raise ValueError(tr('Папка назначения не должна быть ссылкой'))
    metrics=_OperationProgress(progress,'copy'); metrics.set_stage('enumerate',tr('Подготовка копирования файлов…'))
    planned=[]
    for item in items:
        _check(cancel); source=Path(item['path']).resolve()
        if not source.is_file():raise FileNotFoundError(str(source))
        planned.append((source,_sig(source)))
    metrics.files_total=len(planned); metrics.bytes_total=sum(signature[0]*2 for source,signature in planned)
    results=[]; total=0
    for index,(source,planned_signature) in enumerate(planned,1):
        _check(cancel)
        before=_sig(source)
        if before!=planned_signature:raise OSError(tr('Файл изменился после составления списка: ')+str(source))
        metrics.set_stage('copy',tf('Копирование: {0} из {1} · {2}', f'{index}', f'{len(planned)}', f'{source.name}'))
        # A stable short path identifier keeps distinct IMG_0001 files from colliding.
        suffix=hashlib.sha256(str(source).encode()).hexdigest()[:10]
        destination=target/(source.stem+'_'+suffix+source.suffix)
        if destination.resolve()==source:raise ValueError(tr('Папка назначения совпадает с источником'))
        if destination.exists():destination=destination.with_name(destination.stem+'_'+uuid.uuid4().hex[:8]+destination.suffix)
        temporary=target/('.'+uuid.uuid4().hex+'.part')
        try:
            digest=hashlib.sha256()
            with source.open('rb') as src,temporary.open('xb') as out:
                while True:
                    _check(cancel); block=src.read(4*1024*1024)
                    if not block:break
                    out.write(block); digest.update(block); metrics.add_bytes(len(block))
                out.flush(); os.fsync(out.fileno())
            metrics.set_stage('verify_target',tr('Проверка записанной копии: ')+source.name)
            if before!=_sig(source) or temporary.stat().st_size!=before[0] or _sha(temporary,cancel,metrics.add_bytes)!=digest.hexdigest():raise OSError(tr('Копия не прошла проверку'))
            shutil.copystat(source,temporary)
            # rename() on Windows rejects an unexpected competing file instead of replacing it.
            if destination.exists():raise FileExistsError(str(destination))
            temporary.rename(destination)
            results.append(dict(source=str(source),destination=str(destination),sha256=digest.hexdigest(),size=before[0])); total+=before[0]
            metrics.file_complete()
        finally:
            if temporary.exists():temporary.unlink()
    report=dict(files=len(results),bytes=total,destination=str(target),items=results,finished=time.time())
    _json(target/('copy-report-'+uuid.uuid4().hex[:8]+'.json'),report)
    metrics.complete(tf('Копирование завершено: {0} файлов', f'{len(results)}'))
    return report

def convert_videos(items,target,progress=lambda message:None,cancel=None):
    import imageio_ffmpeg
    target=Path(target).resolve(); target.mkdir(parents=True,exist_ok=True)
    executable=imageio_ffmpeg.get_ffmpeg_exe(); results=[]
    videos=[item for item in items if Path(item['path']).suffix.lower() in VIDEOS]
    for index,item in enumerate(videos,1):
        _check(cancel); source=Path(item['path']).resolve(); before=_sig(source)
        destination=target/(source.stem+'_'+uuid.uuid4().hex[:8]+'.mp4')
        progress(tf('Конвертация: {0} из {1} · {2}', f'{index}', f'{len(videos)}', f'{source.name}'))
        args=[executable,'-hide_banner','-loglevel','error','-n','-i',str(source),'-map','0:v:0','-map','0:a?','-map_metadata','0','-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(destination)]
        # A file avoids pipe deadlock and retains actionable diagnostics without a console window.
        log=target/('.convert-'+uuid.uuid4().hex+'.log')
        try:
            with log.open('wb') as output:
                process=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=output,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                try:
                    while process.poll() is None:
                        _check(cancel); time.sleep(.1)
                except BaseException:
                    process.terminate()
                    try:process.wait(timeout=5)
                    except subprocess.TimeoutExpired:process.kill(); process.wait()
                    raise
            if process.returncode!=0:raise OSError(log.read_text(encoding='utf-8',errors='replace')[-2500:] or tr('FFmpeg не завершил конвертацию'))
            if before!=_sig(source):raise OSError(tr('Исходный файл изменился'))
            if not destination.exists() or not destination.stat().st_size:raise OSError(tr('Пустой результат конвертации'))
            results.append(dict(source=str(source),destination=str(destination),size=destination.stat().st_size))
        except BaseException:
            if destination.exists():destination.unlink()
            raise
        finally:
            if log.exists():log.unlink()
    return dict(files=len(results),bytes=sum(item['size'] for item in results),items=results,destination=str(target))

class PhoneShare:
    """Explicit, token-protected LAN sharing of only the selected local files."""
    def __init__(self,items):
        self.items=[dict(item,path=str(Path(item['path']).resolve())) for item in items]
        if not self.items:raise ValueError(tr('Сначала выберите файлы'))
        if any(not Path(item['path']).is_file() for item in self.items):raise FileNotFoundError(tr('Выбранный файл не найден'))
        self.token=secrets.token_urlsafe(24); self.server=None; self.thread=None; self.url=''
        self.stopped=threading.Event(); self._connections=set(); self._connection_lock=threading.Lock()
    def start(self):
        if self.server:return self.url
        self.stopped.clear()
        owner=self
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def handle(self):
                try:super().handle()
                except (OSError,ConnectionError):
                    # A client disconnect or explicit stop can interrupt request-line IO.
                    # Limit suppression to this client's network lifecycle.
                    return
            def setup(self):
                super().setup()
                with owner._connection_lock:owner._connections.add(self.connection)
            def finish(self):
                try:super().finish()
                finally:
                    with owner._connection_lock:owner._connections.discard(self.connection)
            def log_message(self,*args):pass
            def do_HEAD(self):self._serve(head=True)
            def do_GET(self):self._serve()
            def _serve(self,head=False):
                if owner.stopped.is_set():return
                parsed=urllib.parse.urlsplit(self.path)
                parts=parsed.path.split('/')
                if len(parts)<3 or parts[1]!=owner.token:self.send_error(404); return
                self.close_connection=True
                if parts[2]=='' and len(parts)==3:
                    cards=[]
                    for index,item in enumerate(owner.items):
                        url=f'/{owner.token}/file/{index}'
                        tag='video controls preload="none"' if Path(item['path']).suffix.lower() in VIDEOS else 'img loading="lazy"'
                        end='</video>' if tag.startswith('video') else ''
                        cards.append(f'<article><{tag} src="{url}">{end}<p>{html.escape(Path(item["path"]).name)}</p><a href="{url}?download=1">'+html.escape(tr('Скачать оригинал'))+'</a></article>')
                    from i18n import current_language,languages
                    language=current_language();direction='rtl' if next(item['rtl'] for item in languages() if item['code']==language) else 'ltr'
                    heading=html.escape(tr('Фото и видео с компьютера'))
                    instructions=html.escape(tr('Для сохранения в «Фото» откройте файл и выберите «Поделиться → Сохранить изображение / видео». HEIC и RAW могут скачиваться через «Файлы». Оригиналы не изменяются.'))
                    body=('<!doctype html><html lang="'+language+'" dir="'+direction+'"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>iPhone Transfer</title><style>body{font:16px system-ui;background:#f2f6fd;color:#102039;margin:24px}h1{font-size:26px}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:16px}article{background:white;padding:12px;border-radius:16px;overflow:hidden}img,video{width:100%;height:180px;object-fit:contain}a{display:block;padding:12px;background:#0068ff;color:white;border-radius:10px;text-align:center;text-decoration:none}p{overflow-wrap:anywhere}</style><h1>'+heading+'</h1><p>'+instructions+'</p><main>'+''.join(cards)+'</main></html>').encode()
                    self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers()
                    if not head:self.wfile.write(body)
                    return
                if len(parts)!=4 or parts[2]!='file' or not re.fullmatch(r'\d{1,8}',parts[3]):self.send_error(404); return
                index=int(parts[3])
                if index>=len(owner.items):self.send_error(404); return
                path=Path(owner.items[index]['path'])
                try:
                    with path.open('rb') as stream:
                        size=os.fstat(stream.fileno()).st_size; begin=0; end=size-1; code=200
                        range_value=self.headers.get('Range')
                        if range_value:
                            match=re.fullmatch(r'bytes=(\d+)-(\d*)',range_value)
                            if not match:self.send_error(416); return
                            begin=int(match[1]); end=min(int(match[2]) if match[2] else end,end)
                            if begin> end or begin>=size:self.send_error(416); return
                            code=206; stream.seek(begin)
                        self.send_response(code)
                        self.send_header('Content-Type',mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
                        self.send_header('Accept-Ranges','bytes'); self.send_header('Content-Length',str(max(0,end-begin+1)))
                        self.send_header('X-Content-Type-Options','nosniff')
                        if code==206:self.send_header('Content-Range',f'bytes {begin}-{end}/{size}')
                        if parsed.query=='download=1':self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+urllib.parse.quote(path.name))
                        self.end_headers()
                        if not head:
                            remaining=end-begin+1
                            while remaining>0:
                                if owner.stopped.is_set():break
                                chunk=stream.read(min(1024*1024,remaining))
                                if not chunk:break
                                self.wfile.write(chunk); remaining-=len(chunk)
                except (OSError,ConnectionError):return
        self.server=http.server.ThreadingHTTPServer(('0.0.0.0',0),Handler)
        self.server.daemon_threads=True
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start()
        host='127.0.0.1'
        try:
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
                probe.connect(('192.0.2.1',80)); host=probe.getsockname()[0]
        except OSError:
            try:host=socket.gethostbyname(socket.gethostname())
            except OSError:pass
        self.url=f'http://{host}:{self.server.server_port}/{self.token}/'
        return self.url
    def stop(self):
        self.stopped.set()
        with self._connection_lock:connections=list(self._connections)
        for connection in connections:
            try:connection.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            try:connection.close()
            except OSError:pass
        if self.server:
            self.server.shutdown(); self.server.server_close(); self.server=None
        if self.thread:self.thread.join(timeout=2); self.thread=None
