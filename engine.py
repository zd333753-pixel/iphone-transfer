"""Resumable USB media transfer. No phone deletion without a verified local copy."""
from i18n import tr, tf
import asyncio
import contextlib
import ctypes
import gc
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import time

MEDIA = {'.jpg','.jpeg','.heic','.heif','.png','.gif','.webp','.dng','.aae','.mov','.mp4','.m4v','.avif','.tif','.tiff','.dat','.thm'}
CHUNK = 1024 * 1024

class AmbiguousContentError(IOError):
    pass

class NativeExportUnavailableError(IOError):
    pass

def recoverable_connection_error(error):
    return isinstance(error,(ConnectionError,TimeoutError,BrokenPipeError)) or any(
        marker in str(error).lower() for marker in
        ('no_resources','connection was terminated','connection reset','connection aborted',
         'connectionfailed','connection terminated','service_not_connected','mux_error'))

def atomic_json(path, data):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + '.'+str(os.getpid())+'.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    for attempt in range(50):
        try:
            os.replace(tmp, path)
            break
        except PermissionError:
            if attempt==49:
                raise
            time.sleep(.02)

def file_hash(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def safe_destination(root, relative):
    parts = PurePosixPath(relative.replace('\\', '/')).parts
    if not parts or any(x in ('..', '.', '') for x in parts):
        raise ValueError('Invalid media path')
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('Destination escapes selected folder')
    return path

def media_family(obj):
    if 'family_folder' in obj:
        return obj['family_folder'],obj['family_stem']
    stem=Path(obj['name']).stem
    stem=re.sub(r'^IMG_[EAO](\d+)$',r'IMG_\1',stem,flags=re.I)
    return obj['folder'],stem.casefold()

def unbacked_family_members(members,listings):
    families={media_family(item) for item in members}
    known={item['path'] for item in members}
    unexpected=[]
    for folder,names in listings.items():
        for name in names:
            item={'folder':folder,'name':name}
            path=folder.rstrip('/')+'/'+name
            if Path(name).suffix.lower() in MEDIA and media_family(item) in families and path not in known:
                unexpected.append(path)
    return unexpected

def select_media(objects,limit):
    groups={}
    for obj in objects:
        groups.setdefault(media_family(obj),[]).append(obj)
    chosen=[]
    total=0
    for _,group in sorted(groups.items()):
        size=sum(x['size'] for x in group)
        if limit and total+size>limit:
            break
        chosen.extend(group)
        total+=size
    return chosen

def extend_selection_with_families(chosen, additions, protected, limit):
    """Add complete duplicate families without dropping any touched source."""
    union={obj['path']:obj for obj in chosen}
    union.update((obj['path'],obj) for obj in additions)
    mandatory=set(protected)|{media_family(obj) for obj in additions}
    groups={}
    for obj in union.values():groups.setdefault(media_family(obj),[]).append(obj)
    total=sum(obj['size'] for obj in union.values())
    for family in sorted(groups,reverse=True):
        if not limit or total<=limit:break
        if family in mandatory:continue
        removed=groups.pop(family)
        total-=sum(obj['size'] for obj in removed)
    if limit and total>limit:
        raise IOError(tr('Все одинаковые оригиналы не помещаются в лимит; удаление остановлено'))
    return [obj for family in sorted(groups) for obj in groups[family]]

def apple_identity(shell_path):
    match=re.search(r'usb#(vid_05ac[^#]*)#([^#]+)',shell_path,re.I)
    if not match:
        raise ValueError(tr('Не удалось определить USB-устройство Apple'))
    hardware,instance=match.groups()
    if '&mi_' not in hardware.lower():
        return instance.lower()
    from ctypes import wintypes
    cfg=ctypes.WinDLL('cfgmgr32')
    node=wintypes.ULONG()
    cfg.CM_Locate_DevNodeW.argtypes=[ctypes.POINTER(wintypes.ULONG),wintypes.LPWSTR,wintypes.ULONG]
    cfg.CM_Get_Device_IDW.argtypes=[wintypes.ULONG,wintypes.LPWSTR,wintypes.ULONG,wintypes.ULONG]
    cfg.CM_Get_Parent.argtypes=[ctypes.POINTER(wintypes.ULONG),wintypes.ULONG,wintypes.ULONG]
    if cfg.CM_Locate_DevNodeW(ctypes.byref(node),'USB\\'+hardware+'\\'+instance,0)==0:
        for _ in range(8):
            name=ctypes.create_unicode_buffer(2048)
            if cfg.CM_Get_Device_IDW(node,name,len(name),0)==0:
                identifier=name.value
                if identifier.upper().startswith('USB\\VID_05AC') and '&MI_' not in identifier.upper():
                    return identifier.rsplit('\\',1)[-1].lower()
            parent=wintypes.ULONG()
            if cfg.CM_Get_Parent(ctypes.byref(parent),node,0)!=0:
                break
            node=parent
    raise ValueError(tr('Не удалось проверить серийный номер родительского USB-устройства'))

class WPD:
    name = 'wpd'

    def __init__(self, expected=None):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        self.shell = win32com.client.Dispatch('Shell.Application')
        phones = [x for x in self.shell.NameSpace(17).Items() if x.Name == 'Apple iPhone']
        if len(phones) != 1:
            raise ConnectionError(tr('Подключите один iPhone по USB и разблокируйте его'))
        self.phone = phones[0]
        self.identity = apple_identity(self.phone.Path)
        if expected and self.identity.replace('-','') != expected.replace('-','').lower():
            raise RuntimeError(tr('Подключён другой iPhone; перенос остановлен'))
        storages = list(self.phone.GetFolder.Items())
        if not storages:
            raise ConnectionError(tr('Разблокируйте iPhone и разрешите доступ к фото'))
        self.storage = storages[0]
        self.folders = {x.Name: x for x in self.storage.GetFolder.Items() if x.IsFolder}
        if not self.folders:
            raise ConnectionError(tr('iPhone не отдаёт файлы. Разблокируйте его и разрешите доступ'))

    async def inventory(self, progress):
        objects = []
        for name, folder in sorted(self.folders.items()):
            progress(tr('Список файлов: ') + name)
            if hasattr(self,'keepalive'):
                await self.keepalive()
            entries = list(folder.GetFolder.Items())
            for entry in entries:
                if entry.IsFolder or Path(entry.Name).suffix.lower() not in MEDIA:
                    continue
                size = int(entry.ExtendedProperty('System.Size') or 0)
                objects.append(dict(path=name+'/'+entry.Name, name=entry.Name, size=size,
                                    identity=entry.Path, folder=name))
                if len(objects) % 100 == 0:
                    progress(tr('Найдено файлов: ') + str(len(objects)))
                    if hasattr(self,'keepalive'):
                        await self.keepalive()
        return objects

    def find(self, obj, refresh=False):
        folder = self.folders.get(obj['folder'])
        if folder is None:
            raise ConnectionError(tr('Папка iPhone недоступна'))
        item = folder.GetFolder.ParseName(obj['name'])
        if item is None:
            raise FileNotFoundError(obj['path'])
        if int(item.ExtendedProperty('System.Size') or 0) != obj['size']:
            raise ValueError(tr('Изменились идентификатор или размер исходного файла'))
        if item.Path != obj['identity']:
            if not refresh:
                raise ValueError(tr('Изменился идентификатор после контрольного чтения'))
            obj['identity']=item.Path
        return item

    async def read(self, obj, output, progress):
        import pythoncom
        from win32com.shell import shell
        # Windows can assign new object handles after a USB reconnect. Refresh
        # only before reading; deletion must still use the freshly read identity.
        item = self.find(obj,refresh=True)
        pidl = shell.SHGetIDListFromObject(item._oleobj_)
        native = shell.SHCreateItemFromIDList(pidl, shell.IID_IShellItem)
        stream = native.BindToHandler(None, shell.BHID_Stream, pythoncom.IID_IStream)
        digest = hashlib.sha256()
        total = 0
        try:
            while True:
                data = stream.Read(CHUNK)
                if not data:
                    break
                total += len(data)
                if total > obj['size']:
                    raise IOError(tr('Поток iPhone не соответствует размеру выбранного файла'))
                digest.update(data)
                if output:
                    output.write(data)
                progress(total)
            if total != obj['size']:
                raise IOError(tf('Неполный файл: {0} из {1} байт', f'{total}', f"{obj['size']}"))
            return digest.hexdigest()
        finally:
            stream = native = item = None
            gc.collect()

    async def delete(self, obj):
        import pythoncom
        from win32com.shell import shell
        item = self.find(obj)
        pidl = shell.SHGetIDListFromObject(item._oleobj_)
        native = shell.SHCreateItemFromIDList(pidl, shell.IID_IShellItem)
        operation = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None,
                                              pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IFileOperation)
        operation.SetOperationFlags(0x4 | 0x10 | 0x400 | 0x100000)
        operation.DeleteItem(native, None)
        operation.PerformOperations()
        if operation.GetAnyOperationsAborted():
            raise IOError(tr('Windows не завершила удаление'))
        folder = self.folders[obj['folder']]
        return folder.GetFolder.ParseName(obj['name']) is None

    async def delete_many(self, objects):
        import pythoncom
        from win32com.shell import shell
        operation=pythoncom.CoCreateInstance(shell.CLSID_FileOperation,None,
            pythoncom.CLSCTX_ALL,shell.IID_IFileOperation)
        operation.SetOperationFlags(0x4|0x10|0x400)
        native_items=[]
        for obj in objects:
            item=self.find(obj)
            pidl=shell.SHGetIDListFromObject(item._oleobj_)
            native=shell.SHCreateItemFromIDList(pidl,shell.IID_IShellItem)
            native_items.append(native)
            operation.DeleteItem(native,None)
        operation.PerformOperations()
        if operation.GetAnyOperationsAborted():
            raise IOError(tr('Windows прервала пакетное удаление'))

    async def exists(self,obj):
        folder=self.folders.get(obj['folder'])
        if folder is None:
            return False
        return folder.GetFolder.ParseName(obj['name']) is not None

    async def close(self):
        self.folders.clear()
        self.storage = self.phone = self.shell = None
        gc.collect()

class AFC:
    name = 'afc'
    deletion_checks_content = True

    async def reconnect(self):
        with contextlib.suppress(Exception):
            await self.afc.aclose()
        with contextlib.suppress(Exception):
            await self.lockdown.close()
        replacement=await type(self).connect(self.identity)
        if replacement is None:
            raise ConnectionError(tr('Жду повторного подключения iPhone'))
        self.afc=replacement.afc
        self.lockdown=replacement.lockdown

    async def resource_retry(self,operation):
        try:
            return await operation()
        except Exception as error:
            if not recoverable_connection_error(error):
                raise
            await self.reconnect()
            return await operation()

    @classmethod
    async def connect(cls, expected=None):
        from pymobiledevice3.usbmux import list_devices
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.afc import AfcService
        transport = os.environ.get('IPHONE_TRANSPORT', 'USB')
        if transport not in ('USB', 'Network'):
            raise ValueError('Unknown transport')
        devices = [d for d in await asyncio.wait_for(list_devices(), 10) if d.connection_type == transport]
        network_host = os.environ.get('IPHONE_NETWORK_HOST', '') if transport == 'Network' else ''
        if not devices and network_host:
            from pymobiledevice3.lockdown import create_using_tcp
            instance = cls()
            instance.lockdown = await asyncio.wait_for(create_using_tcp(network_host, identifier=expected, autopair=False), 30)
            instance.identity = instance.lockdown.udid.lower()
            if expected and instance.identity.replace('-','') != expected.replace('-','').lower():
                await instance.lockdown.close()
                raise RuntimeError(tr('Подключён другой iPhone'))
            instance.afc = AfcService(instance.lockdown)
            await asyncio.wait_for(instance.afc.connect(), 20)
            return instance
        if not devices:
            return None
        if len(devices) != 1:
            raise RuntimeError(tr('Подключите только один iPhone'))
        instance = cls()
        instance.identity = devices[0].serial.lower()
        if expected and instance.identity.replace('-','') != expected.replace('-','').lower():
            raise RuntimeError(tr('Подключён другой iPhone'))
        instance.lockdown = await asyncio.wait_for(create_using_usbmux(serial=devices[0].serial,
                         connection_type=transport, pair_timeout=20), 30)
        instance.afc = AfcService(instance.lockdown)
        await asyncio.wait_for(instance.afc.connect(), 20)
        return instance

    async def inventory(self, progress):
        objects = []
        async def walk(directory):
            for name in sorted(await self.afc.listdir(directory)):
                if name in ('.','..') or '/' in name or '\\' in name:
                    continue
                path = directory.rstrip('/')+'/'+name
                st = await self.afc.stat(path)
                if st.get('st_ifmt') == 'S_IFDIR':
                    await walk(path)
                elif Path(name).suffix.lower() in MEDIA:
                    objects.append(dict(path=path, name=name, size=int(st['st_size']), identity=path,
                                        folder=str(PurePosixPath(path).parent), mtime=st['st_mtime'].isoformat()))
                    if len(objects) % 100 == 0:
                        progress(tr('Найдено файлов: ')+str(len(objects)))
        await walk('/DCIM')
        return await self.enrich_selection(objects, progress)

    async def enrich_selection(self, objects, progress):
        """Include the full rendered edits and edit instructions outside DCIM."""
        objects=list(objects)
        known={obj['path'] for obj in objects}
        families={media_family(obj) for obj in objects}
        folders={folder for folder,stem in families if folder.startswith('/DCIM/')}
        for folder in sorted(folders):
            base='/PhotoData/Mutations'+folder
            if not await self.afc.exists(base):continue
            progress(tr('Проверка отредактированных версий: ')+folder)
            for stem in await self.afc.listdir(base):
                family=(folder,stem.casefold())
                if family not in families:continue
                async def walk(directory):
                    for name in await self.afc.listdir(directory):
                        if name in ('.','..') or '/' in name or '\\' in name:continue
                        path=directory+'/'+name
                        st=await self.afc.stat(path)
                        if st.get('st_ifmt')=='S_IFDIR':
                            await walk(path)
                        elif path not in known and int(st['st_size'])>0:
                            objects.append(dict(path=path,name=name,size=int(st['st_size']),identity=path,
                                folder=directory,mtime=st['st_mtime'].isoformat(),
                                family_folder=folder,family_stem=stem.casefold(),
                                support_only=Path(name).suffix.lower() not in MEDIA and name!='Adjustments.plist'))
                            known.add(path)
                await walk(base+'/'+stem)
        return objects

    async def read(self, obj, output, progress):
        st = await self.resource_retry(lambda:self.afc.stat(obj['path']))
        if int(st['st_size']) != obj['size'] or st['st_mtime'].isoformat() != obj['mtime']:
            raise ValueError(tr('Исходный файл изменился'))
        handle = await self.resource_retry(lambda:self.afc.fopen(obj['path'], 'r'))
        digest = hashlib.sha256()
        total = 0
        try:
            while total < obj['size']:
                data = await asyncio.wait_for(self.afc.fread(handle, min(CHUNK, obj['size']-total)), 30)
                if not data:
                    raise IOError(tr('Неполный поток AFC'))
                total += len(data)
                digest.update(data)
                if output:
                    output.write(data)
                progress(total)
            return digest.hexdigest()
        finally:
            await asyncio.wait_for(self.afc.fclose(handle), 10)

    async def verify_copy(self,obj,local_path):
        # Independent streaming verification avoids relying on the phone's
        # checksum service, which exhausted resources on this device.
        digest=await self.read(obj,None,lambda n:getattr(self,'verify_progress',lambda obj,n:None)(obj,n))
        if digest!=file_hash(local_path):
            raise IOError(tr('Контрольное чтение iPhone не совпало с копией SHA-256'))

    async def windows_exports(self):
        if not hasattr(self,'_wpd'):
            self._wpd=WPD(self.identity)
            self._wpd_index={}
            self._wpd_size_index={}
            self._wpd.keepalive=lambda:self.resource_retry(lambda:self.afc.get_connection_info())
            inventory=None
            cache=getattr(self,'index_path',None)
            if cache and cache.exists():
                cached=json.loads(cache.read_text(encoding='utf-8'))
                if cached.get('device')==self.identity and cached.get('windows_device')==self._wpd.phone.Path:
                    inventory=cached['items']
            if inventory is None:
                inventory=await self._wpd.inventory(getattr(self,'delete_progress',lambda msg:None))
                if cache:
                    atomic_json(cache,{'device':self.identity,'windows_device':self._wpd.phone.Path,'items':inventory})
            for item in inventory:
                self._wpd_index.setdefault((item['name'].casefold(),item['size']),[]).append(item)
                self._wpd_size_index.setdefault(item['size'],[]).append(item)
        return self._wpd

    async def delete(self, obj):
        # All source deletion goes through the phone's Windows photo interface.
        requests_path=getattr(self,'requests_path',None)
        if not hasattr(self,'native_requests'):
            self.native_requests=set(json.loads(requests_path.read_text(encoding='utf-8'))
                if requests_path and requests_path.exists() else [])
        wpd=await self.windows_exports()
        if not hasattr(self,'_wpd_hashes'):
            self._wpd_hashes={}
        try:
            candidates=self._wpd_size_index.get(obj['size'],[])
            matches=[]
            for candidate in candidates:
                key=(candidate['identity'],candidate['size'])
                if key in self._wpd_hashes and self._wpd_hashes[key]!=obj['sha256']:
                    continue
                try:
                    digest=await wpd.read(candidate,None,lambda n:getattr(self,'verify_progress',lambda obj,n:None)(obj,n))
                except FileNotFoundError:
                    continue
                # Cached non-matches reduce repeated reads of unrelated AAEs.
                # A candidate that matches is always read afresh before deletion.
                self._wpd_hashes[(candidate['identity'],candidate['size'])]=digest
                if digest==obj['sha256']:
                    matches.append(candidate)
            if not matches:
                if obj.get('resumed_pending') or obj['path'] in self.native_requests or obj['path'].startswith('/PhotoData/Mutations/'):
                    # The process may have stopped after Windows accepted the
                    # delete, before its acknowledgement reached our journal.
                    # Continue the other resources; the final raw-path audit
                    # still prevents a false completion.
                    return False
                raise NativeExportUnavailableError(tr('Не найден оригинал с совпадающим SHA-256 в интерфейсе Windows'))
            approved=self.content_groups.get((obj['size'],obj['sha256']),[])
            active=[]
            for source in approved:
                if await self.exists(source):
                    active.append(source)
            if len(matches)!=len(active):
                raise AmbiguousContentError(tr('Неоднозначные одинаковые файлы: не все оригиналы входят в проверенный набор'))
            await self.mark_pending(approved)
            for candidate in matches:
                try:
                    await wpd.delete(candidate)
                except Exception:
                    if any([await self.exists(source) for source in active]):
                        raise
            self.native_requests.update(source['path'] for source in active)
            if requests_path:atomic_json(requests_path,sorted(self.native_requests))
            return not any([await self.exists(source) for source in active])
        except Exception:
            await self._wpd.close()
            del self._wpd
            cache=getattr(self,'index_path',None)
            raise

    async def batch_delete_pending(self, objects):
        """Retry verified video assets in one native Windows operation."""
        videos={'.mov','.mp4','.m4v'}
        allowed={media_family(obj) for obj in objects if obj['path'].startswith('/DCIM/')
                 and Path(obj['name']).suffix.lower() in videos}
        if not allowed:return 0
        wpd=await self.windows_exports()
        seen=set();targets={};approved={}
        for obj in objects:
            if media_family(obj) not in allowed:continue
            suffix=Path(obj['name']).suffix.lower()
            expected=videos if suffix in videos else {'.aae'} if suffix=='.aae' or obj['name']=='Adjustments.plist' else {'.dat'} if obj['name']=='AdjustmentsSecondary.data' else set()
            if not expected or not await self.exists(obj):continue
            key=(obj['size'],obj['sha256'])
            if key in seen:continue
            seen.add(key)
            matches=[]
            for candidate in self._wpd_size_index.get(obj['size'],[]):
                if Path(candidate['name']).suffix.lower() not in expected:continue
                try:
                    digest=await wpd.read(candidate,None,lambda n:getattr(self,'verify_progress',lambda obj,n:None)(obj,n))
                except FileNotFoundError:continue
                if digest==obj['sha256']:matches.append(candidate)
            if not matches:continue
            active=[source for source in self.content_groups.get(key,[]) if await self.exists(source)]
            if len(matches)!=len(active) or any(media_family(source) not in allowed for source in active):
                raise AmbiguousContentError(tr('Пакетное удаление затронуло бы файлы вне подтверждённой группы'))
            approved.update((source['path'],source) for source in active)
            priority=0 if expected in ({'.aae'},{'.dat'}) else 1 if obj['path'].startswith('/PhotoData/') else 2
            for candidate in matches:targets[candidate['identity']]=(priority,candidate)
        if not targets:return 0
        await self.mark_pending(list(approved.values()))
        ordered=[candidate for priority,candidate in sorted(targets.values(),key=lambda item:(item[0],item[1]['path']))]
        plan_path=getattr(self,'batch_plan_path',None)
        if plan_path:atomic_json(plan_path,dict(time=time.time(),sources=sorted(approved),targets=ordered,windows_operation_completed=False))
        await wpd.delete_many(ordered)
        requests_path=getattr(self,'requests_path',None)
        if not hasattr(self,'native_requests'):
            self.native_requests=set(json.loads(requests_path.read_text(encoding='utf-8')) if requests_path and requests_path.exists() else [])
        self.native_requests.update(approved)
        if requests_path:atomic_json(requests_path,sorted(self.native_requests))
        if plan_path:atomic_json(plan_path,dict(time=time.time(),sources=sorted(approved),targets=ordered,windows_operation_completed=True))
        return len(ordered)

    async def close(self):
        if hasattr(self,'_wpd'):
            await self._wpd.close()
        with contextlib.suppress(Exception):
            await self.afc.aclose()
        with contextlib.suppress(Exception):
            await self.lockdown.close()

    async def exists(self,obj):
        return await self.resource_retry(lambda:self.afc.exists(obj['path']))

class Engine:
    def __init__(self, destination, limit, move=False, data_dir=None):
        self.root = Path(destination).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.data = Path(data_dir).resolve() if data_dir else self.root / '_program'
        self.data.mkdir(parents=True, exist_ok=True)
        self.limit = int(limit)
        self.move = move
        self.db = sqlite3.connect(self.data/'manifest.sqlite')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS files (device TEXT, backend TEXT, path TEXT, obj TEXT, destination TEXT, size INTEGER, sha256 TEXT, status TEXT, error TEXT, PRIMARY KEY(device,backend,path))')
        self.db.execute('CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT)')
        self.db.commit()
        self.backend = None
        self.completed = 0
        self.count = 0
        self.deleted = 0
        self.failures = []
        self.last_status = 0

    def status(self, message, phase='running', **extra):
        payload = dict(time=time.time(),message=message,phase=phase,verified_bytes=self.completed,
                       verified_files=self.count,deleted_files=self.deleted,limit_bytes=self.limit,
                       failures=len(self.failures),backend=self.backend.name if self.backend else '')
        payload.update(extra)
        atomic_json(self.data/'status.json', payload)

    def log(self, message):
        with (self.data/'transfer.log').open('a',encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S')+' '+message+'\n')
        self.status(message)

    def progress(self, obj, stage, size):
        if time.monotonic()-self.last_status > .4:
            self.status(stage+': '+obj['name'], current_file_bytes=size,current_file_size=obj['size'])
            self.last_status = time.monotonic()

    def save(self, obj, destination, digest, status, error=''):
        self.db.execute('INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?)',
            (self.backend.identity,self.backend.name,obj['path'],json.dumps(obj),str(destination),obj['size'],digest,status,error))
        self.db.commit()

    async def transfer(self, obj):
        if obj['size'] <= 0:
            raise IOError(tr('Размер исходного файла недоступен'))
        relative = obj['path'].lstrip('/')
        if self.backend.name == 'afc':
            relative = 'AFC/'+relative
        destination = safe_destination(self.root, relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() and destination.stat().st_size == obj['size']:
            local = file_hash(destination)
            source = await self.backend.read(obj,None,lambda n:self.progress(obj,tr('Проверка существующей копии'),n))
            if local == source:
                self.save(obj,destination,local,'verified')
                return
        free = __import__('shutil').disk_usage(self.root).free
        if free < obj['size'] + 512*1024*1024:
            raise OSError(tr('Недостаточно свободного места на диске'))
        temporary = destination.with_name(destination.name+'.iphone-part')
        with temporary.open('wb') as output:
            source_digest = await self.backend.read(obj,output,lambda n:self.progress(obj,tr('Копирование'),n))
            output.flush()
            os.fsync(output.fileno())
        if temporary.stat().st_size != obj['size'] or file_hash(temporary) != source_digest:
            raise IOError(tr('Локальная копия не прошла проверку SHA-256'))
        if hasattr(self.backend,'verify_copy'):
            self.status(tr('Сверка с контрольной суммой iPhone: ')+obj['name'])
            await self.backend.verify_copy(obj,temporary)
        else:
            source_again = await self.backend.read(obj,None,lambda n:self.progress(obj,tr('Повторная проверка iPhone'),n))
            if source_again != source_digest:
                raise IOError(tr('Два чтения iPhone дали разные данные'))
        if destination.exists():
            replaced = self.data/'replaced'/relative
            replaced.parent.mkdir(parents=True,exist_ok=True)
            if replaced.exists():
                replaced = replaced.with_name(replaced.name+'.'+str(time.time_ns()))
            os.replace(destination,replaced)
        os.replace(temporary,destination)
        self.save(obj,destination,source_digest,'verified')

    async def include_duplicate_families(self,chosen,obj):
        inventory=await self.backend.inventory(lambda msg:self.status(msg,'inventory'))
        known={source['path'] for source in chosen}
        excluded_path=self.data/'excluded-hidden-families.json'
        excluded={tuple(family) for family in json.loads(excluded_path.read_text(encoding='utf-8'))} if excluded_path.exists() else set()
        # Plan other same-content photos/videos in this pass too, rather than
        # restarting and revalidating the entire batch for each duplicate.
        targets={(obj['size'],obj['sha256'])}
        records={path:(size,digest) for path,size,digest in self.db.execute(
            'SELECT path,size,sha256 FROM files WHERE device=? AND backend=?',
            (self.backend.identity,self.backend.name))}
        for source in chosen:
            if source['path'].startswith('/DCIM/') and Path(source['name']).suffix.lower()!='.aae':
                if source['path'] in records:targets.add(records[source['path']])
        sizes={size for size,digest in targets}
        duplicates=[]
        duplicate_digests={}
        for candidate in inventory:
            if candidate['path'] in known or candidate['size'] not in sizes or media_family(candidate) in excluded:
                continue
            broad_candidate=candidate['path'].startswith('/DCIM/') and Path(candidate['name']).suffix.lower()!='.aae'
            if not broad_candidate and candidate['size']!=obj['size']:continue
            digest=await self.backend.read(candidate,None,lambda n:self.progress(candidate,tr('Поиск одинаковых оригиналов'),n))
            if (candidate['size'],digest) in targets and (broad_candidate or digest==obj['sha256']):
                duplicates.append(candidate)
                duplicate_digests[candidate['path']]=digest
        if not duplicates:
            raise IOError(tr('Не удалось однозначно сопоставить одинаковые файлы; оригиналы сохранены'))
        new_families={media_family(source) for source in duplicates}
        additions=[source for source in inventory if media_family(source) in new_families]
        protected=set()
        for source_json,status in self.db.execute('SELECT obj,status FROM files WHERE device=? AND backend=?',
                (self.backend.identity,self.backend.name)):
            if status in ('deleted','delete_pending'):
                protected.add(media_family(json.loads(source_json)))
        try:
            revised=extend_selection_with_families(chosen,additions,protected,self.limit)
        except IOError:
            # If all future duplicates cannot fit, resolve only the current
            # protected source. Never enlarge the byte limit or drop a moved file.
            current_families={media_family(source) for source in duplicates if
                (source['size'],duplicate_digests[source['path']])==(obj['size'],obj['sha256'])}
            additions=[source for source in inventory if media_family(source) in current_families]
            if not additions:raise
            revised=extend_selection_with_families(chosen,additions,protected,self.limit)
        atomic_json(self.data/('selection-before-duplicates-'+str(time.time_ns())+'.json'),chosen)
        atomic_json(self.data/'selection.json',revised)
        self.log(tr('Добавлены одинаковые оригиналы с полными связанными версиями: ')+str(len(additions))+
                 tr('; новый набор: ')+str(len(revised))+tr(' файлов, ')+str(sum(source['size'] for source in revised))+tr(' байт'))

    async def run(self):
        old = self.db.execute('SELECT value FROM settings WHERE name="device"').fetchone()
        expected = old[0] if old else None
        previous_backend = self.db.execute('SELECT value FROM settings WHERE name="backend"').fetchone()
        self.status(tr('Поиск iPhone…'),'connecting')
        if not previous_backend or previous_backend[0]=='afc':
            try:
                self.backend = await AFC.connect(expected)
            except Exception as e:
                self.log(tr('AFC пока недоступен: ')+str(e))
            if previous_backend and self.backend is None:
                raise ConnectionError(tr('Жду восстановления соединения AFC с выбранным iPhone'))
        if self.backend is None:
            self.backend = WPD(expected)
        self.db.execute('INSERT OR REPLACE INTO settings VALUES ("device",?)',(self.backend.identity,))
        self.db.execute('INSERT OR REPLACE INTO settings VALUES ("backend",?)',(self.backend.name,))
        self.db.commit()
        self.backend.verify_progress=lambda obj,n:self.progress(obj,tr('Контрольное чтение iPhone'),n)
        self.backend.index_path=self.data/'wpd-delete-index.json'
        self.backend.requests_path=self.data/'native-delete-requests.json'
        self.backend.batch_plan_path=self.data/'native-batch-plan.json'
        self.log(tr('Подключено: ')+self.backend.name.upper())
        try:
            selection_path=self.data/'selection.json'
            if selection_path.exists():
                chosen=json.loads(selection_path.read_text(encoding='utf-8'))
                total=sum(x['size'] for x in chosen)
                if self.limit and total>self.limit:
                    raise ValueError(tr('Сохранённый список превышает установленный лимит'))
                objects=None
            else:
                objects = await self.backend.inventory(lambda msg:self.status(msg,'inventory'))
            if objects is not None and not objects:
                raise ConnectionError(tr('Медиатека недоступна'))
            if objects is not None:
                self.log(tr('Найдено ')+str(len(objects))+tr(' файлов; ')+str(sum(x['size'] for x in objects))+tr(' байт'))
                atomic_json(self.data/('inventory-'+self.backend.name+'.json'),objects)
                chosen=select_media(objects,self.limit)
                total=sum(x['size'] for x in chosen)
                atomic_json(selection_path,chosen)
            if hasattr(self.backend,'enrich_selection') and not self.db.execute(
                    'SELECT value FROM settings WHERE name="edits_included"').fetchone():
                enriched=await self.backend.enrich_selection(chosen,lambda msg:self.status(msg,'inventory'))
                revised=select_media(enriched,self.limit)
                retained={obj['path'] for obj in revised}
                for path,status in self.db.execute('SELECT path,status FROM files WHERE device=? AND backend=?',
                        (self.backend.identity,self.backend.name)):
                    if status in ('deleted','delete_pending') and path not in retained:
                        raise IOError(tr('Нельзя исключить уже удалённый или подготовленный оригинал'))
                if not (self.data/'selection-before-edits.json').exists():
                    atomic_json(self.data/'selection-before-edits.json',chosen)
                chosen=revised
                total=sum(obj['size'] for obj in chosen)
                atomic_json(selection_path,chosen)
                self.db.execute('INSERT OR REPLACE INTO settings VALUES ("edits_included","1")')
                self.db.commit()
            if not chosen:
                raise ValueError(tr('Нет файлов, помещающихся в заданный лимит'))
            self.status(tr('Выбрано файлов: ')+str(len(chosen)),selected_files=len(chosen),selected_bytes=total)
            for index,obj in enumerate(chosen):
                record = self.db.execute('SELECT destination,size,sha256,status FROM files WHERE device=? AND backend=? AND path=?',
                                        (self.backend.identity,self.backend.name,obj['path'])).fetchone()
                if record and record[3] in ('verified','delete_pending','deleted'):
                    local=Path(record[0])
                    if local.exists() and local.stat().st_size == obj['size'] and file_hash(local)==record[2]:
                        self.completed += obj['size'];self.count += 1
                        if index % 20==0:
                            self.status(tr('Восстановлено из проверенных копий: ')+str(self.count)+tr(' файлов'))
                        continue
                for attempt in range(3):
                    try:
                        self.log(f'[{index+1}/{len(chosen)}] '+obj['path'])
                        await self.transfer(obj)
                        if hasattr(self.backend,'reconnect') and (self.count+1) % 1000==0:
                            self.status(tr('Обновляю соединение AFC; прогресс сохранён'))
                            await self.backend.reconnect()
                        self.completed += obj['size'];self.count += 1
                        self.status(tr('Проверено: ')+str(self.count)+tr(' файлов'))
                        break
                    except Exception as e:
                        self.log(tf('Попытка {0}: {1}: {2}', f'{attempt + 1}', f"{obj['path']}", f'{e}'))
                        if hasattr(self.backend,'reconnect') and recoverable_connection_error(e):
                            self.status(tr('Восстанавливаю соединение с iPhone; копии сохранены'),'connecting')
                            await self.backend.reconnect()
                            if attempt==2:
                                raise ConnectionError(tr('Соединение нестабильно. Повторю с сохранённого места')) from e
                        if attempt==2:
                            self.save(obj,'','','failed',str(e))
                            self.failures.append(dict(path=obj['path'],error=str(e)))
                        else:
                            await asyncio.sleep(2)
            if self.failures:
                atomic_json(self.data/'failures.json',self.failures)
                self.status(tr('Есть неперенесённые файлы. Оригиналы сохранены. Повторю попытку.'),'retry')
                return 2
            # All members of the chosen photo/video families are verified before deletion starts.
            if self.move:
                self.backend.delete_progress=lambda msg:self.status(msg,'deleting')
                self.backend.content_groups={}
                for source in chosen:
                    digest=self.db.execute('SELECT sha256 FROM files WHERE device=? AND backend=? AND path=?',
                        (self.backend.identity,self.backend.name,source['path'])).fetchone()[0]
                    self.backend.content_groups.setdefault((source['size'],digest),[]).append(source)
                async def mark_pending(sources):
                    families={media_family(source) for source in sources}
                    members=[source for source in chosen if media_family(source) in families]
                    if hasattr(self.backend,'enrich_selection'):
                        current=await self.backend.enrich_selection(members,lambda msg:self.status(msg,'deleting'))
                        if {item['path'] for item in current}-{item['path'] for item in members}:
                            raise IOError(tr('На iPhone появились новые отредактированные версии; оригинал сохранён'))
                    if hasattr(self.backend,'afc'):
                        listings={}
                        for folder in {source['folder'] for source in members}:
                            listings[folder]=await self.backend.resource_retry(lambda:self.backend.afc.listdir(folder))
                        if unbacked_family_members(members,listings):
                            raise IOError(tr('На iPhone появились новые версии фото; сначала требуется их копирование'))
                    validated=[]
                    for source in members:
                        row=self.db.execute('SELECT destination,sha256,status FROM files WHERE device=? AND backend=? AND path=?',
                            (self.backend.identity,self.backend.name,source['path'])).fetchone()
                        if row[2]=='deleted':continue
                        local=Path(row[0])
                        if local.stat().st_size!=source['size'] or file_hash(local)!=row[1]:
                            raise IOError(tr('Связанная копия изменилась: ')+str(local))
                        if hasattr(self.backend,'afc') and await self.backend.exists(source):
                            meta=await self.backend.resource_retry(lambda:self.backend.afc.stat(source['path']))
                            if int(meta['st_size'])!=source['size'] or meta['st_mtime'].isoformat()!=source['mtime']:
                                raise IOError(tr('Связанный оригинал изменился: ')+source['path'])
                        validated.append((source,local,row[1]))
                    for source,local,digest in validated:
                        self.save(source,local,digest,'delete_pending')
                self.backend.mark_pending=mark_pending
                previous_remaining=self.data/'remaining-sources.json'
                if hasattr(self.backend,'batch_delete_pending') and previous_remaining.exists():
                    requested={source['path'] for source in json.loads(previous_remaining.read_text(encoding='utf-8'))['files']}
                    pending=[];blocked=set()
                    for source in chosen:
                        if source['path'] not in requested:continue
                        digest,state=self.db.execute('SELECT sha256,status FROM files WHERE device=? AND backend=? AND path=?',
                            (self.backend.identity,self.backend.name,source['path'])).fetchone()
                        if state=='deleted':blocked.add(media_family(source))
                        elif state=='delete_pending':pending.append(dict(source,sha256=digest))
                    pending=[source for source in pending if media_family(source) not in blocked]
                    if pending:
                        self.status(tr('Проверка группы оставшихся видео перед пакетным удалением'),'deleting')
                        count=await self.backend.batch_delete_pending(pending)
                        self.log(tr('Пакетная операция Windows: ')+str(count)+tr(' проверенных файлов'))
                delete_priority=lambda obj:(media_family(obj), 3 if obj.get('support_only') else 2 if Path(obj['name']).suffix.lower()=='.aae' else
                    (1 if Path(obj['name']).suffix.lower() in {'.mov','.mp4','.m4v'} else 0),
                    Path(obj['name']).stem.upper().startswith('IMG_E'))
                for obj in sorted(chosen,key=delete_priority):
                    record=self.db.execute('SELECT destination,sha256,status FROM files WHERE device=? AND backend=? AND path=?',
                                          (self.backend.identity,self.backend.name,obj['path'])).fetchone()
                    if record[2]=='deleted':
                        self.deleted += 1
                        continue
                    destination=Path(record[0])
                    if destination.stat().st_size != obj['size'] or file_hash(destination)!=record[1]:
                        raise IOError(tr('Копия изменилась перед удалением: ')+str(destination))
                    if hasattr(self.backend,'verify_copy') and not getattr(self.backend,'deletion_checks_content',False) and await self.backend.exists(obj):
                        self.status(tr('Проверка оригинала перед удалением: ')+obj['name'],'deleting')
                        await self.backend.verify_copy(obj,destination)
                    self.status(tr('Удаление проверенного оригинала: ')+obj['name'],'deleting')
                    delete_obj=dict(obj,sha256=record[1],resumed_pending=record[2]=='delete_pending')
                    exists=await self.backend.exists(obj)
                    if not exists and record[2]!='delete_pending':
                        related=[x for x in chosen if media_family(x)==media_family(obj) and x['path']!=obj['path']]
                        related_deleted=any(self.db.execute('SELECT status FROM files WHERE device=? AND backend=? AND path=?',
                            (self.backend.identity,self.backend.name,x['path'])).fetchone()==('deleted',) for x in related)
                        if not related_deleted:
                            raise IOError(tr('Исходный файл исчез до удаления: ')+obj['path'])
                    if exists:
                        self.save(obj,destination,record[1],'delete_pending')
                        try:
                            removed=await self.backend.delete(delete_obj)
                        except AmbiguousContentError:
                            if not hasattr(self.backend,'afc'):raise
                            await self.include_duplicate_families(chosen,delete_obj)
                            self.status(tr('Набор дополнен одинаковыми оригиналами. Продолжу после проверки новых копий.'),'retry')
                            return 2
                        except NativeExportUnavailableError:
                            self.log(tr('Оставлен на iPhone: нет точного экспорта Windows: ')+obj['path'])
                            continue
                        if removed is False:
                            continue
                    self.save(obj,destination,record[1],'deleted')
                    self.deleted += 1
                    if hasattr(self.backend,'reconnect') and self.deleted % 1000==0:
                        self.status(tr('Обновляю соединение AFC после удаления'),'deleting')
                        await self.backend.reconnect()
                # A native photo delete can finish only after its rendered edit
                # and Live Photo resources are also removed. Confirm all paths.
                remaining=[]
                for obj in chosen:
                    row=self.db.execute('SELECT destination,sha256,status FROM files WHERE device=? AND backend=? AND path=?',
                        (self.backend.identity,self.backend.name,obj['path'])).fetchone()
                    self.status(tr('Проверка удаления всех версий: ')+obj['name'],'deleting')
                    if await self.backend.exists(obj):
                        remaining.append(obj)
                        if row[2]=='deleted':self.deleted-=1
                        continue
                    if row[2]=='deleted':continue
                    self.save(obj,Path(row[0]),row[1],'deleted')
                    self.deleted+=1
                if remaining:
                    assets=len({media_family(obj) for obj in remaining})
                    atomic_json(self.data/'remaining-sources.json',dict(files=remaining,assets=assets,time=time.time()))
                    self.status(tr('Копии проверены. На iPhone осталось ')+str(assets)+
                        tr(' фото/видео с данными правок. Переподключите разблокированный телефон с открытым приложением «Фото», затем нажмите «Начать / продолжить».'),
                        'attention',remaining_files=len(remaining),remaining_assets=assets)
                    return 3
            if self.move and (self.data/'remaining-sources.json').exists():
                atomic_json(self.data/'remaining-sources.json',dict(files=[],assets=0,time=time.time(),status='complete'))
            self.status(tr('Перенос и проверка завершены'),'complete',selected_files=len(chosen),selected_bytes=total)
            atomic_json(self.data/'result.json',dict(status='complete',files=self.count,bytes=self.completed,
                        deleted_files=self.deleted,backend=self.backend.name,finished=time.time()))
            return 0
        finally:
            await self.backend.close()

async def worker(destination,limit,move,data_dir=None):
    engine=Engine(destination,limit,move,data_dir)
    lock_file=None
    archive_lock=None
    try:
        import msvcrt
        shared=engine.root/'_program'
        shared.mkdir(parents=True,exist_ok=True)
        archive_lock=(shared/'archive-worker.lock').open('a+b')
        if archive_lock.tell()==0:
            archive_lock.write(b'0');archive_lock.flush()
        archive_lock.seek(0)
        msvcrt.locking(archive_lock.fileno(),msvcrt.LK_NBLCK,1)
        lock_file=(engine.data/'worker.lock').open('a+b')
        if lock_file.tell()==0:
            lock_file.write(b'0');lock_file.flush()
        lock_file.seek(0)
        msvcrt.locking(lock_file.fileno(),msvcrt.LK_NBLCK,1)
        return await engine.run()
    except Exception as e:
        engine.log(type(e).__name__+': '+str(e))
        engine.status(str(e),'waiting')
        return 1
    finally:
        engine.db.close()
        if lock_file:
            lock_file.close()
        if archive_lock:
            archive_lock.close()
