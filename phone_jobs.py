"""Desktop copy sessions. No deletion or phone mutations on discovery."""
from i18n import tr, tf
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import shutil
import time
import uuid
import tempfile
from engine import AFC, Engine, atomic_json, media_family
from device_access import serialized_device

VIDEO={'.mov','.mp4','.m4v'}
PHOTO={'.jpg','.jpeg','.heic','.heif','.png','.gif','.webp','.dng','.avif','.tif','.tiff'}

def read_json(path, default=None):
    try:return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError,ValueError):return default

def expected_device(root):
    path=Path(root)/'_program'/'manifest.sqlite'
    if not path.exists():return None
    with closing(sqlite3.connect(f'file:{path.as_posix()}?mode=ro',uri=True)) as db:
        row=db.execute('select value from settings where name="device"').fetchone()
    return row[0] if row else None

@serialized_device
async def discover(root, transport='USB', host='', inventory=True, progress=lambda x:None):
    # This process owns a single device operation at a time.
    old=(os.environ.get('IPHONE_TRANSPORT'),os.environ.get('IPHONE_NETWORK_HOST'))
    os.environ['IPHONE_TRANSPORT']=transport
    os.environ['IPHONE_NETWORK_HOST']=host
    phone=None
    try:
        phone=await AFC.connect(expected_device(root))
        if phone is None:raise ConnectionError(tr('iPhone не найден. Подключите кабель, разблокируйте телефон и разрешите доступ.'))
        values=phone.lockdown.all_values
        info=await phone.afc.get_device_info()
        objects=await phone.inventory(progress) if inventory else []
        items=[]
        for obj in objects:
            suffix=Path(obj['name']).suffix.lower()
            if suffix not in VIDEO|PHOTO:continue
            local=Path(root)/'AFC'/obj['path'].lstrip('/')
            items.append(dict(id=obj['path'],path=str(local) if local.is_file() else '',name=obj['name'],size=obj['size'],kind='video' if suffix in VIDEO else 'photo',date=obj.get('mtime',''),album=tr('Версии с правками') if '/Mutations/' in obj['path'] else obj.get('mtime','')[:7],source='phone',obj=obj))
        return dict(identity=phone.identity,name=values.get('DeviceName','iPhone'),transport=transport,total=int(info.get('FSTotalBytes',0)),free=int(info.get('FSFreeBytes',0)),objects=objects,items=items)
    finally:
        if phone:await phone.close()
        for key,value in zip(('IPHONE_TRANSPORT','IPHONE_NETWORK_HOST'),old):
            if value is None:os.environ.pop(key,None)
            else:os.environ[key]=value

@serialized_device
async def enable_wifi(root):
    phone=await AFC.connect(expected_device(root))
    if phone is None:raise ConnectionError(tr('Для первого включения Wi-Fi подключите iPhone кабелем.'))
    try:
        await phone.lockdown.set_value(True,'com.apple.mobile.wireless_lockdown','EnableWifiConnections')
        return tr('Wi-Fi включён для этого компьютера. Телефон и ПК должны быть в одной сети.')
    finally:await phone.close()

@serialized_device
async def discover_albums(root,transport='USB',host='',progress=lambda x:None):
    """Read a temporary Photos database snapshot; never modify the phone database."""
    from media_services import read_photo_albums
    old=(os.environ.get('IPHONE_TRANSPORT'),os.environ.get('IPHONE_NETWORK_HOST'))
    os.environ['IPHONE_TRANSPORT']=transport;os.environ['IPHONE_NETWORK_HOST']=host
    phone=None
    try:
        phone=await AFC.connect(expected_device(root))
        if phone is None:raise ConnectionError(tr('Подключите и разблокируйте iPhone.'))
        with tempfile.TemporaryDirectory(prefix='iphone-albums-') as folder:
            for name in ('Photos.sqlite','Photos.sqlite-wal'):
                remote='/PhotoData/'+name
                if not await phone.afc.exists(remote):continue
                meta=await phone.afc.stat(remote);remaining=int(meta['st_size'])
                handle=await phone.afc.fopen(remote,'r')
                try:
                    with (Path(folder)/name).open('wb') as output:
                        while remaining:
                            progress(tr('Читаю альбомы iPhone…'))
                            block=await phone.afc.fread(handle,min(4*1024*1024,remaining))
                            if not block:raise OSError(tr('Не удалось прочитать список альбомов полностью.'))
                            output.write(block);remaining-=len(block)
                finally:await phone.afc.fclose(handle)
            return read_photo_albums(Path(folder)/'Photos.sqlite')
    finally:
        if phone:await phone.close()
        for key,value in zip(('IPHONE_TRANSPORT','IPHONE_NETWORK_HOST'),old):
            if value is None:os.environ.pop(key,None)
            else:os.environ[key]=value

def create_session(root, device, selected_ids=None):
    root=Path(root).resolve()
    objects=device['objects']
    if selected_ids is not None:
        selected=set(selected_ids)
        families={media_family(obj) for obj in objects if obj['path'] in selected}
        objects=[obj for obj in objects if media_family(obj) in families]
    if not objects:raise ValueError(tr('Нет файлов для копирования. Выберите фото или видео на iPhone.'))
    needed=0
    for obj in objects:
        target=root/'AFC'/obj['path'].lstrip('/')
        if not target.is_file() or target.stat().st_size!=obj['size']:needed+=obj['size']
    if shutil.disk_usage(root).free<needed+max(obj['size'] for obj in objects)+512*1024*1024:
        raise OSError(tr('В папке назначения недостаточно свободного места для выбранных файлов.'))
    session=root/'_program'/'sessions'/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
    session.mkdir(parents=True)
    engine=Engine(root,0,False,session)
    try:
        for name,value in [('device',device['identity']),('backend','afc'),('edits_included','1')]:
            engine.db.execute('insert or replace into settings values (?,?)',(name,value))
        # Seed only unchanged records; all local hashes are rechecked by Engine.
        paths=[root/'_program'/'manifest.sqlite']
        paths.extend(p for p in (root/'_program'/'sessions').glob('*/manifest.sqlite') if p.parent!=session)
        selected={obj['path']:obj for obj in objects}
        for path in paths:
            if not path.exists():continue
            with closing(sqlite3.connect(f'file:{path.as_posix()}?mode=ro',uri=True)) as db:
                for row in db.execute('select * from files where device=? and backend="afc"',(device['identity'],)):
                    obj=selected.get(row[2])
                    if not obj or row[7] not in ('verified','delete_pending','deleted'):continue
                    previous=json.loads(row[3])
                    if row[5]==obj['size'] and previous.get('mtime')==obj.get('mtime'):
                        # A copy session must never inherit deletion intent.
                        row=list(row);row[7]='verified'
                        engine.db.execute('insert or replace into files values (?,?,?,?,?,?,?,?,?)',row)
        engine.db.commit()
    finally:engine.db.close()
    atomic_json(session/'selection.json',objects)
    atomic_json(session/'job.json',dict(created=time.time(),operation='copy',transport=device['transport'],selected_files=len(objects),selected_bytes=sum(obj['size'] for obj in objects)))
    atomic_json(root/'_program'/'desktop-last-session.json',dict(path=str(session)))
    return session
