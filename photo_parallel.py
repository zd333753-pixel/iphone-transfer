"""Bounded parallel photo export; every file uses the original verified service."""
from i18n import tr, tf
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from photo_export import export_photos, _Journal, _lock, _safe_destination, LIMITATIONS
from media_services import PHOTOS, _check, _json, CancelledError

def export_photos_parallel(items,target,format='jpeg',quality=98,progress=lambda message:None,cancel=None,*,source_roots=None,workers=4):
    if not isinstance(workers,int) or isinstance(workers,bool) or not 1<=workers<=4:raise ValueError(tr('Число обработчиков должно быть от 1 до 4'))
    if workers==1:return export_photos(items,target,format,quality,progress,cancel,source_roots=source_roots)
    format=str(format).upper()
    if format=='JPG':format='JPEG'
    if format not in {'JPEG','PNG'}:raise ValueError(tr('Выберите JPEG или PNG'))
    if not isinstance(quality,int) or isinstance(quality,bool) or not 95<=quality<=100:raise ValueError(tr('Качество должно быть от 95 до 100'))
    selected=[];seen=set();skipped=0
    for item in items:
        _check(cancel);path=Path(item['path'] if isinstance(item,dict) else item).resolve()
        if path.suffix.lower() not in PHOTOS:skipped+=1;continue
        key=os.path.normcase(str(path))
        if key not in seen:
            if not path.is_file():raise FileNotFoundError(str(path))
            selected.append(path);seen.add(key)
    if not selected:raise ValueError(tr('Нет фотографий для экспорта'))
    target=_safe_destination(target,selected,source_roots);target.mkdir(parents=True,exist_ok=True)
    metadata=target/'_photo_export'
    from media_services import _reparse
    if metadata.exists() and _reparse(metadata):raise ValueError(tr('Папка журнала не должна быть ссылкой'))
    metadata.mkdir(exist_ok=True)
    options=dict(format=format,quality=quality if format=='JPEG' else None,subsampling='4:4:4' if format=='JPEG' else None,compatible_originals='copy',jpeg_alpha_background='white')
    name='jpeg-q'+str(quality) if format=='JPEG' else 'png'
    master_path=metadata/(name+'.json')
    initial=dict(version=1,target=str(target),options=options,created=time.time(),limitations=[tr(item) for item in LIMITATIONS],items={})
    groups=[[] for _ in range(workers)]
    for path in selected:
        identifier=hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()
        groups[int(identifier,16)%workers].append(path)
    active=[index for index,group in enumerate(groups) if group]
    started=time.monotonic();latest={};metric_lock=threading.RLock();last_emit=[0.]
    abort=threading.Event()
    class Cancellation:
        def is_set(self):return abort.is_set() or cancel is not None and cancel.is_set()
    stop=Cancellation()
    def callback(index):
        def message(text):
            with metric_lock:progress(text)
        def detail(event):
            with metric_lock:
                latest[index]=dict(event);now=time.monotonic()
                if now-last_emit[0]<.25 and event.get('files_done')!=event.get('files_total'):return
                last_emit[0]=now
                done=sum(row.get('files_done',0) for row in latest.values());elapsed=now-started
                data=sum(row.get('bytes_done',0) for row in latest.values())
                output=dict(event,operation='photo_export',files_done=done,files_total=len(selected),
                            failed_files=sum(row.get('failed_files',0) for row in latest.values()),
                            bytes_done=data,bytes_total=None,elapsed_seconds=elapsed,
                            speed_bytes_per_second=data/elapsed if elapsed else 0.,
                            eta_seconds=elapsed/done*(len(selected)-done) if done and elapsed>=.5 else None,
                            percent=min(99.,100.*done/len(selected)))
                receiver=getattr(progress,'detail',None)
                if callable(receiver):receiver(output)
        message.detail=detail
        return message
    reports=[];failure=None
    with _lock(metadata/'worker.lock'):
        master=_Journal(master_path,initial)
        if master.data.get('version')!=1 or master.data.get('options')!=options or master.data.get('target')!=str(target):raise ValueError(tr('Журнал относится к другому заданию'))
        partition_paths={}
        for index in active:
            path=metadata/(name+'-part'+str(index)+'.json');partition_paths[index]=path
            with _lock(metadata/('worker-part'+str(index)+'.lock')):
                part=_Journal(path,json.loads(json.dumps(initial)))
                if part.data.get('version')!=1 or part.data.get('options')!=options or part.data.get('target')!=str(target):raise ValueError(tr('Часть журнала относится к другому заданию'))
                for source in groups[index]:
                    identifier=hashlib.sha256(os.path.normcase(str(source)).encode()).hexdigest()
                    original=master.data['items'].get(identifier);existing=part.data['items'].get(identifier)
                    if original is not None and (existing is None or original.get('last_verified',original.get('finished',0))>existing.get('last_verified',existing.get('finished',0))):
                        part.data['items'][identifier]=json.loads(json.dumps(original))
                part.checkpoint()
        master.data.update(status='running',selected_sources=len(selected),parallel_workers=workers);master.checkpoint()
        try:
            with ThreadPoolExecutor(max_workers=workers,thread_name_prefix='photo-export') as pool:
                futures=[pool.submit(export_photos,groups[index],target,format,quality,callback(index),stop,source_roots=source_roots,_partition=index) for index in active]
                try:
                    for future in as_completed(futures):reports.append(future.result())
                except BaseException as error:
                    failure=error;abort.set()
                    for future in futures:future.cancel()
                    # Executor joins writers before any full-journal reconciliation.
            _check(cancel)
        except BaseException as error:
            failure=error;abort.set()
        finally:
            for index,path in partition_paths.items():
                part=_Journal(path,initial)
                # A part can retain older records from a previous worker count.
                # Only its current assignment is authoritative for this run.
                for source in groups[index]:
                    identifier=hashlib.sha256(os.path.normcase(str(source)).encode()).hexdigest()
                    if identifier in part.data['items']:master.data['items'][identifier]=part.data['items'][identifier]
            master.data.update(status='paused' if isinstance(failure,CancelledError) else 'failed' if failure else 'partial' if any(r['failed_files'] for r in reports) else 'complete',finished=time.time())
            master.checkpoint()
        if failure is not None:raise failure
    result=dict(status='partial' if any(r['failed_files'] for r in reports) else 'complete',
                files=sum(r['files'] for r in reports),created_files=sum(r['created_files'] for r in reports),
                resumed_files=sum(r['resumed_files'] for r in reports),failed_files=sum(r['failed_files'] for r in reports),
                skipped_nonphotos=skipped,bytes=sum(r['bytes'] for r in reports),destination=str(target),
                journal=str(master_path),manifest=str(master_path),failures=[item for r in reports for item in r['failures']],
                warnings=list(dict.fromkeys(item for r in reports for item in r['warnings'])),limitations=[tr(item) for item in LIMITATIONS],originals_preserved=True)
    receiver=getattr(progress,'detail',None)
    if callable(receiver):receiver(dict(operation='photo_export',stage=tr('Завершено') if result['status']=='complete' else tr('Завершено с ошибками'),message=tr('Фото экспортированы и проверены.'),files_done=result['files'],files_total=len(selected),failed_files=result['failed_files'],bytes_done=sum(e.get('bytes_done',0) for e in latest.values()),bytes_total=None,elapsed_seconds=time.monotonic()-started,speed_bytes_per_second=0,eta_seconds=0 if result['status']=='complete' else None,percent=100. if result['status']=='complete' else min(99.,100.*result['files']/len(selected))))
    return result
