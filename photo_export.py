"""Separate JPEG/PNG derivatives; originals are never changed or removed.

PNG preserves the prepared/decoded pixels, not every property of HDR/RAW originals.
JPEG encoding is lossy even at quality=100. Already-compatible originals are copied
byte-for-byte to avoid an unnecessary additional JPEG generation. Unsupported RAW,
animation or multi-page conversion is reported explicitly, never silently flattened.
"""
from __future__ import annotations
from i18n import tr, tf
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import time
import unicodedata
import uuid
from PIL import Image, ImageOps, ImageCms
from media_services import PHOTOS, CancelledError, _check, _json, _sha, _sig, _reparse

LIMITATIONS=['JPEG использует сжатие с потерями, в том числе при качестве 100.', 'PNG сохраняет декодированные пиксели без потерь; HDR, RAW и вспомогательные данные не равнозначны оригиналу.', 'EXIF и ICC сохраняются по возможности. Полное сохранение всех метаданных не гарантируется.', 'Совместимые JPEG/PNG копируются без повторного сжатия. Оригиналы всегда сохраняются.']

class UnsupportedPhotoError(ValueError):pass

class _Journal:
    """Append-only durable item states; full snapshots are bounded checkpoints."""
    def __init__(self,path,initial):
        self.path=path; self.events=path.with_suffix('.jsonl'); self.last_checkpoint=time.monotonic(); self.since_checkpoint=0
        self.data=json.loads(path.read_text(encoding='utf-8')) if path.exists() else initial
        self.sequence=int(self.data.get('last_sequence',0))
        if self.events.exists():
            valid_end=0; last=0; broken=None
            with self.events.open('rb') as stream:
                for line in stream:
                    if not line.endswith(b'\n'):broken=line;break
                    try:event=json.loads(line)
                    except (ValueError,UnicodeError) as error:raise ValueError(tr('Повреждён журнал экспорта; автоматическое продолжение остановлено')) from error
                    seq=event.get('sequence')
                    if not isinstance(seq,int) or seq<=last or event.get('type')!='item' or not isinstance(event.get('row'),dict):raise ValueError(tr('Неверная последовательность журнала экспорта'))
                    last=seq; valid_end=stream.tell()
                    if seq>self.sequence:self.data['items'][event['id']]=event['row']
            self.sequence=max(self.sequence,last)
            if broken is not None:
                # Only an unfinished final write can be repaired; preserve its bytes for diagnosis.
                backup=self.events.with_name(self.events.name+'.torn-'+uuid.uuid4().hex)
                with backup.open('xb') as output:output.write(broken);output.flush();os.fsync(output.fileno())
                with self.events.open('r+b') as output:output.truncate(valid_end);output.flush();os.fsync(output.fileno())
        self.data['event_ledger']=str(self.events)
    def save_item(self,identifier,row):
        self.sequence+=1
        event=dict(sequence=self.sequence,type='item',id=identifier,row=row,time=time.time())
        with self.events.open('a',encoding='utf-8') as output:
            output.write(json.dumps(event,ensure_ascii=False)+'\n');output.flush();os.fsync(output.fileno())
        self.data['items'][identifier]=row;self.since_checkpoint+=1
        if self.since_checkpoint>=100 or time.monotonic()-self.last_checkpoint>=15:self.checkpoint()
    def checkpoint(self):
        self.data['last_sequence']=self.sequence;_json(self.path,self.data)
        self.last_checkpoint=time.monotonic();self.since_checkpoint=0

class _Progress:
    def __init__(self,callback,total):
        self.callback=callback; self.total=total; self.done=0; self.bytes=0
        self.started=time.monotonic(); self.last=None; self.stage=tr('Подготовка'); self.message=tr('Подготовка экспорта фото'); self.failed=0
    def emit(self,force=False):
        now=time.monotonic()
        if not force and self.last is not None and now-self.last<.25:return
        self.last=now; elapsed=max(0.,now-self.started)
        eta=(elapsed/self.done*(self.total-self.done)) if self.done and elapsed>=.5 else None
        if self.stage==tr('Завершено с ошибками'):eta=None
        detail=getattr(self.callback,'detail',None)
        if callable(detail):detail(dict(operation='photo_export',stage=self.stage,message=self.message,files_done=self.done,files_total=self.total,failed_files=self.failed,bytes_done=self.bytes,bytes_total=None,elapsed_seconds=elapsed,speed_bytes_per_second=self.bytes/elapsed if elapsed else 0.,eta_seconds=0. if self.done==self.total else eta,percent=100.*self.done/self.total if self.total else 100.))
    def set(self,stage,message):self.stage=stage; self.message=message; self.emit(True); self.callback(message)
    def add(self,size):self.bytes+=size; self.emit()
    def complete_file(self):self.done+=1; self.emit(True)

@contextlib.contextmanager
def _lock(path):
    with path.open('a+b') as stream:
        stream.seek(0,2)
        if stream.tell()==0:stream.write(b'0'); stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as error:raise RuntimeError(tr('В этой папке уже выполняется экспорт фото')) from error
        try:yield
        finally:
            if os.name=='nt':
                stream.seek(0); msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream.fileno(),fcntl.LOCK_UN)

def _safe_stem(name):
    value=unicodedata.normalize('NFC',Path(name).stem)
    value=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',value).strip(' .')[:70].rstrip(' .') or tr('Фото')
    if value.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}:value='Фото_'+value
    return value

def _safe_destination(target,paths,source_roots):
    unresolved=Path(target).absolute()
    for parent in (unresolved,*unresolved.parents):
        if parent.exists() and _reparse(parent):raise ValueError(tr('Папка экспорта не должна проходить через ссылки'))
    target=unresolved.resolve()
    roots=[Path(root).resolve() for root in source_roots] if source_roots else []
    if roots:
        if any(not any(path.is_relative_to(root) for root in roots) for path in paths):raise ValueError(tr('Исходник находится вне выбранных исходных папок'))
    elif paths:
        parents=[path.parent for path in paths]
        common=Path(os.path.commonpath(parents))
        roots=parents+[common] if common!=Path(common.anchor) else parents
    if any(target.is_relative_to(root) for root in roots):raise ValueError(tr('Выберите папку экспорта вне исходной коллекции'))
    if any(target==path or path.is_relative_to(target/'_photo_export') for path in paths):raise ValueError(tr('Папка экспорта пересекается с исходниками'))
    return target

def _pixels(image):
    # Canonical values make palette/RGB representations and 16-bit PNG reloads comparable.
    canonical=image.convert('I') if image.mode in {'I','I;16','I;16L','I;16B'} else image.convert('RGBA')
    digest=hashlib.sha256(); digest.update(str(canonical.size).encode()); digest.update(canonical.mode.encode()); digest.update(canonical.tobytes())
    return digest.hexdigest()

def _open_photo(source,output_format,cancel):
    if source.suffix.lower() in {'.dng','.raw','.cr2','.cr3','.nef','.arw'}:
        raise UnsupportedPhotoError(tr('RAW требует отдельного проявления. Оригинал сохранён; автоматическое упрощение отключено.'))
    import pillow_heif
    # Pillow's HEIF plugin already decodes multichannel HDR to 8-bit by design.
    pillow_heif.register_heif_opener()
    _check(cancel)
    with Image.open(source) as original:
        input_format=original.format
        # MPO uses a JPEG primary image plus additional JPEG images (including
        # HDR gain maps). Preserve the whole original container for JPEG export.
        compatible=input_format==output_format or output_format=='JPEG' and input_format=='MPO'
        frames=getattr(original,'n_frames',1)
        extra_frames=[];frame_indices=[]
        if frames>1 and not compatible:
            if input_format not in {'HEIF','HEIC'} or output_format!='JPEG' or frames>16:raise UnsupportedPhotoError(tr('Многокадровое изображение нельзя преобразовать в один кадр без потери данных. Оригинал сохранён.'))
            primary_index=original.tell();profile=original.info.get('icc_profile');total_pixels=original.width*original.height
            frame_indices=[primary_index]+[index for index in range(frames) if index!=primary_index]
            for index in frame_indices[1:]:
                _check(cancel);original.seek(index);total_pixels+=original.width*original.height
                if total_pixels>200_000_000:raise UnsupportedPhotoError(tr('Слишком большой многокадровый HEIF; оригинал сохранён.'))
                if original.info.get('icc_profile')!=profile:raise UnsupportedPhotoError(tr('Различные цветовые профили кадров требуют отдельной обработки. Оригинал сохранён.'))
                original.load();prepared=ImageOps.exif_transpose(original).copy()
                if prepared.mode not in {'RGB','L'}:raise UnsupportedPhotoError(tr('Многокадровый HEIF имеет неподдерживаемый цветовой режим. Оригинал сохранён.'))
                extra_frames.append(prepared)
            original.seek(primary_index)
        original.load(); _check(cancel)
        orientation=original.getexif().get(274,1)
        image=ImageOps.exif_transpose(original).copy()
        info=dict(original.info); exif=original.getexif()
        bits=info.get('bit_depth')
        if bits is None and hasattr(original,'tag_v2'):bits=original.tag_v2.get(258)
        if isinstance(bits,(tuple,list)):bits=max(bits) if bits else None
        if bits is None:bits=16 if original.mode.startswith('I;16') else 32 if original.mode in {'I','F'} else 8
    warnings=[]
    if not compatible and bits>8 and not (output_format=='PNG' and image.mode.startswith('I;16')):
        warnings.append(tf('Источник {0} бит: вывод может иметь меньшую разрядность/HDR. Оригинал сохранён.', f'{bits}'))
    if compatible:
        return image,dict(compatible=True,frames=frames,input_format=input_format,orientation=orientation,source_bit_depth=bits,icc=info.get('icc_profile'),exif=None,warnings=warnings)
    icc=info.get('icc_profile')
    if image.mode in {'CMYK','LAB'}:
        if icc:
            try:
                output_profile=ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB'))
                image=ImageCms.profileToProfile(image,ImageCms.ImageCmsProfile(io.BytesIO(icc)),output_profile,outputMode='RGB')
                icc=output_profile.tobytes()
            except (OSError,ValueError,ImageCms.PyCMSError):
                image=image.convert('RGB'); icc=None; warnings.append(tr('ICC не удалось применить; цвет преобразован средствами Pillow.'))
        else:image=image.convert('RGB'); warnings.append(tr('Цветовое пространство преобразовано в RGB без исходного ICC.'))
    if output_format=='JPEG':
        if image.mode in {'RGBA','LA','P'}:
            rgba=image.convert('RGBA'); background=Image.new('RGB',rgba.size,'white'); background.paste(rgba,mask=rgba.getchannel('A')); image=background
            if 'A' in rgba.getbands() and rgba.getchannel('A').getextrema()!=(255,255):warnings.append(tr('Прозрачность JPEG заменена белым фоном.'))
        elif image.mode not in {'RGB','L'}:image=image.convert('RGB')
    elif image.mode=='F':raise UnsupportedPhotoError(tr('PNG не сохраняет плавающую разрядность без преобразования. Оригинал сохранён.'))
    elif image.mode not in {'1','L','LA','P','RGB','RGBA','I','I;16','I;16L','I;16B'}:image=image.convert('RGBA')
    try:
        exif[274]=1
        if 256 in exif:exif[256]=image.width
        if 257 in exif:exif[257]=image.height
        exif_ifd=exif.get_ifd(34665) if 34665 in exif else {}
        if 40962 in exif_ifd:exif_ifd[40962]=image.width
        if 40963 in exif_ifd:exif_ifd[40963]=image.height
        exif_bytes=exif.tobytes()
    except (OSError,ValueError,TypeError,KeyError):exif_bytes=None; warnings.append(tr('Часть EXIF не удалось перенести; исходный файл сохранён.'))
    if extra_frames:warnings.append(tr('Все изображения многокадрового HEIF сохранены в JPEG/MPO; обычный просмотр показывает основное. Исходник сохранён.'))
    return image,dict(compatible=False,frames=frames if extra_frames else 1,input_format=input_format,orientation=orientation,source_bit_depth=bits,icc=icc,exif=exif_bytes,warnings=warnings,extra_frames=extra_frames,frame_sizes=[list(image.size)]+[list(frame.size) for frame in extra_frames] if extra_frames else None,frame_indices=frame_indices)

def _verify(path,format,size,pixels=None,frames=1,frame_sizes=None):
    # Separate decoder instances validate both container structure and actual decoded pixels.
    with Image.open(path) as image:
        if image.format!=format and not (format=='JPEG' and image.format=='MPO' and frames>1):raise OSError(tr('Результат имеет неверный формат'))
        image.verify()
    with Image.open(path) as image:
        if getattr(image,'n_frames',1)!=frames:raise OSError(tr('Изменилось число кадров'))
        if frames>1:
            for frame in range(frames):
                image.seek(frame);image.load()
                if frame_sizes is not None and list(ImageOps.exif_transpose(image).size)!=frame_sizes[frame]:raise OSError(tr('Размер дополнительного изображения не совпадает с исходником'))
            image.seek(0)
        image.load(); displayed=ImageOps.exif_transpose(image)
        if displayed.size!=tuple(size):raise OSError(tr('Размер/ориентация результата не совпадает с исходником'))
        if pixels is not None and _pixels(displayed)!=pixels:raise OSError(tr('PNG не сохранил декодированные пиксели'))
        return dict(width=displayed.width,height=displayed.height,mode=displayed.mode,icc_preserved=bool(image.info.get('icc_profile')),exif_preserved=bool(image.getexif()))

def _publish(temporary,destination):
    # Windows rename is atomic and refuses overwrite. POSIX link also creates exclusively.
    if os.name=='nt':os.rename(temporary,destination)
    else:os.link(temporary,destination); temporary.unlink()

def export_photos(items,target,format='jpeg',quality=95,progress=lambda message:None,cancel=None,*,source_roots=None,_partition=None):
    """Export separate common-format photos; resumable only after SHA and decoder checks.

    Return files/created_files/resumed_files/failed_files/bytes/status/journal/failures.
    `progress.detail(event)` is optional. Byte totals are deliberately unknown because
    compressed output size and codec time cannot be predicted; ETA uses completed files.
    """
    format=str(format).upper()
    if format=='JPG':format='JPEG'
    if format not in {'JPEG','PNG'}:raise ValueError(tr('Выберите JPEG или PNG'))
    if not isinstance(quality,int) or isinstance(quality,bool) or not 95<=quality<=100:raise ValueError(tr('Качество JPEG должно быть целым числом от 95 до 100'))
    selected=[]; seen=set(); skipped_nonphotos=0
    for item in items:
        source=Path(item['path'] if isinstance(item,dict) else item).resolve()
        if source.suffix.lower() not in PHOTOS:skipped_nonphotos+=1; continue
        if not source.is_file():raise FileNotFoundError(str(source))
        key=os.path.normcase(str(source))
        if key not in seen:selected.append(source); seen.add(key)
    target=_safe_destination(target,selected,source_roots); target.mkdir(parents=True,exist_ok=True)
    metadata=target/'_photo_export'
    if metadata.exists() and _reparse(metadata):raise ValueError(tr('Папка журнала не должна быть ссылкой'))
    metadata.mkdir(exist_ok=True)
    options=dict(format=format,quality=quality if format=='JPEG' else None,subsampling='4:4:4' if format=='JPEG' else None,compatible_originals='copy',jpeg_alpha_background='white')
    if _partition is not None and (not isinstance(_partition,int) or isinstance(_partition,bool) or not 0<=_partition<4):raise ValueError(tr('Неверная часть задания'))
    journal_name='jpeg-q'+str(quality) if format=='JPEG' else 'png'
    journal_path=metadata/(journal_name+('' if _partition is None else '-part'+str(_partition))+'.json')
    metrics=_Progress(progress,len(selected)); created=0; resumed=0; total=0; failures=[]; all_warnings=[]
    with _lock(metadata/('worker.lock' if _partition is None else 'worker-part'+str(_partition)+'.lock')):
        initial=dict(version=1,target=str(target),options=options,created=time.time(),limitations=[tr(item) for item in LIMITATIONS],items={})
        state=_Journal(journal_path,initial);journal=state.data
        if journal.get('version')!=1 or journal.get('options')!=options or journal.get('target')!=str(target):raise ValueError(tr('Журнал экспорта относится к другому заданию'))
        journal['status']='running';state.checkpoint()
        try:
            for index,source in enumerate(selected,1):
                _check(cancel); temporary=None; image=None; info=None; identifier=hashlib.sha256(os.path.normcase(str(source)).encode()).hexdigest()
                record=None
                try:
                    metrics.set(tr('Проверка исходника'),tf('Проверка: {0} из {1} · {2}', f'{index}', f'{len(selected)}', f'{source.name}'))
                    signature=_sig(source); source_sha=_sha(source,cancel,metrics.add)
                    if signature!=_sig(source):raise OSError(tr('Исходный файл изменился во время чтения'))
                    previous=journal['items'].get(identifier)
                    if previous and previous.get('status') in {'complete','ready'} and previous.get('source_sha256')==source_sha and previous.get('source_signature')==list(signature):
                        try:
                            output=Path(previous['destination']).resolve()
                            if not output.is_relative_to(target) or output.parent!=target or _reparse(output):raise ValueError(tr('Неверный путь результата в журнале'))
                            metrics.set(tr('Проверка готовой копии'),tr('Проверка существующего результата: ')+source.name)
                            if _sha(output,cancel,metrics.add)!=previous['result_sha256']:raise OSError(tr('Сохранённая копия изменилась'))
                            _verify(output,format,previous['display_size'],previous.get('pixel_digest'),previous.get('frames',1),previous.get('frame_display_sizes'))
                            if _sha(source,cancel,metrics.add)!=source_sha or _sig(source)!=signature:raise OSError(tr('Исходник изменился'))
                            previous.update(status='complete',last_verified=time.time());state.save_item(identifier,previous)
                            resumed+=1; total+=output.stat().st_size; metrics.complete_file(); continue
                        except (OSError,ValueError,KeyError):
                            all_warnings.append(tr('Ранее созданная копия не прошла проверку; она сохранена, создаётся новая: ')+source.name)
                    metrics.set(tr('Декодирование'),tr('Открытие фото: ')+source.name)
                    image,info=_open_photo(source,format,cancel); _check(cancel)
                    pixel_digest=_pixels(image) if format=='PNG' else None
                    name_id=hashlib.sha256((str(source)+source_sha+json.dumps(options,sort_keys=True)).encode()).hexdigest()[:16]
                    suffix='.jpg' if format=='JPEG' else '.png'
                    destination=target/(_safe_stem(source.name)+'_'+name_id+suffix)
                    if len(str(destination))>245:raise ValueError(tr('Путь слишком длинный; выберите короткое имя папки экспорта'))
                    if destination.exists():destination=destination.with_name(destination.stem+'_'+uuid.uuid4().hex[:8]+suffix)
                    temporary=target/('.photo-export-'+uuid.uuid4().hex+'.tmp')
                    record=dict(source=str(source),source_sha256=source_sha,source_signature=list(signature),destination=str(destination),status='planned',options=options,display_size=list(image.size),pixel_digest=pixel_digest,frames=info['frames'],frame_display_sizes=info.get('frame_sizes'),source_frame_indices=info.get('frame_indices'),source_bit_depth=info['source_bit_depth'],warnings=info['warnings'],conversion='original_copy' if info['compatible'] else 'encoded',previous_outputs=([previous] if previous else []))
                    state.save_item(identifier,record)
                    metrics.set(tr('Запись результата'),tr('Сохранение ')+format+': '+source.name)
                    if info['compatible']:
                        with source.open('rb') as src,temporary.open('xb') as out:
                            while True:
                                _check(cancel); chunk=src.read(4*1024*1024)
                                if not chunk:break
                                out.write(chunk); metrics.add(len(chunk))
                            out.flush(); os.fsync(out.fileno())
                    else:
                        save_options={}
                        if info['icc']:save_options['icc_profile']=info['icc']
                        if info['exif']:save_options['exif']=info['exif']
                        if format=='JPEG':save_options.update(quality=quality,subsampling=0,optimize=True)
                        else:save_options.update(compress_level=6)
                        if info.get('extra_frames'):save_options.update(save_all=True,append_images=info['extra_frames'])
                        with temporary.open('xb') as out:
                            image.save(out,format='MPO' if info.get('extra_frames') else format,**save_options); out.flush(); os.fsync(out.fileno())
                    _check(cancel); metrics.set(tr('Проверка результата'),tr('Декодирование записанного файла: ')+source.name)
                    verified=_verify(temporary,format,image.size,pixel_digest,info['frames'],info.get('frame_sizes'))
                    result_sha=_sha(temporary,cancel,metrics.add)
                    metrics.set(tr('Повторная проверка исходника'),tr('Сверка неизменности оригинала: ')+source.name)
                    if _sha(source,cancel,metrics.add)!=source_sha or _sig(source)!=signature:raise OSError(tr('Исходник изменился во время экспорта; результат не опубликован'))
                    os.utime(temporary,ns=(source.stat().st_atime_ns,signature[1]))
                    record.update(result_sha256=result_sha,size=temporary.stat().st_size,decoded=verified,status='ready')
                    state.save_item(identifier,record); _check(cancel)
                    metrics.set(tr('Завершение файла'),tr('Публикация проверенной копии: ')+source.name)
                    _publish(temporary,destination); temporary=None
                    record.update(status='complete',finished=time.time());state.save_item(identifier,record)
                    created+=1; total+=record['size']; all_warnings.extend(info['warnings']); metrics.complete_file()
                except CancelledError:raise
                except Exception as error:
                    failure=dict(source=str(source),error=str(error)); failures.append(failure); metrics.failed+=1
                    if record is None:record=dict(source=str(source),status='failed',error=str(error))
                    else:record.update(status='failed',error=str(error))
                    state.save_item(identifier,record)
                    metrics.set(tr('Файл не преобразован'),tr('Оригинал сохранён: ')+source.name+' · '+str(error))
                finally:
                    if image is not None:image.close()
                    for extra in (info or {}).get('extra_frames',[]):extra.close()
                    if temporary is not None and temporary.exists():temporary.unlink()
            journal.update(status='complete' if not failures else 'partial',finished=time.time());state.checkpoint()
        except CancelledError:
            journal.update(status='paused',paused=time.time());state.checkpoint()
            metrics.set(tr('Пауза'),tr('Экспорт остановлен. Оригиналы и готовые копии сохранены.'))
            raise
    report=dict(status='complete' if not failures else 'partial',files=created+resumed,created_files=created,resumed_files=resumed,failed_files=len(failures),skipped_nonphotos=skipped_nonphotos,bytes=total,destination=str(target),journal=str(journal_path),manifest=str(journal_path),failures=failures,warnings=list(dict.fromkeys(all_warnings)),limitations=[tr(item) for item in LIMITATIONS],originals_preserved=True)
    metrics.set(tr('Завершено') if not failures else tr('Завершено с ошибками'),tf('Фото экспортировано: {0}. Ошибок: {1}.', f'{created + resumed}', f'{len(failures)}'))
    return report
