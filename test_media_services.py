import hashlib
import json
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch
from media_services import (load_catalog,scan_duplicates,quarantine_duplicates,restore_duplicates,read_photo_albums,verified_copy,PhoneShare,CancelledError,get_thumb)

class ProgressRecorder:
    def __init__(self):self.messages=[]; self.events=[]
    def __call__(self,message):self.messages.append(message)
    def detail(self,event):self.events.append(event)

class MediaServicesTests(unittest.TestCase):
    def test_verified_collection_is_kept_before_older_duplicate_and_marker_is_cached(self):
        import media_services
        from collection_service import create_collection_plan,copy_collection
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);old=root/'a-old';old.mkdir();original=old/'photo.JPG';original.write_bytes(b'original-photo')
            master=root/'z-unified';copy_collection(create_collection_plan([old],master))
            media_services._COLLECTION_PROTECTION_CACHE.clear()
            real_loads=json.loads
            with patch('media_services.json.loads',wraps=real_loads) as reads:
                groups=scan_duplicates([old,master])
                self.assertEqual(Path(groups[0][0]['path']).parent,master.resolve())
                self.assertTrue(media_services._protected(master/'photo.JPG'))
                self.assertTrue(media_services._protected(master))
                self.assertEqual(reads.call_count,1)
            moved=quarantine_duplicates(groups,root/'duplicates')
            self.assertEqual(moved['files'],1);self.assertTrue((master/'photo.JPG').exists());self.assertFalse(original.exists())
            with self.assertRaises(ValueError):quarantine_duplicates([],master/'duplicates')
            self.assertTrue(media_services._protected(root/'AFC'/'not-yet-created.JPG'))

    def test_invalid_collection_marker_is_not_trusted_and_cache_refreshes_after_change(self):
        import media_services
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);data=root/'_program';data.mkdir();manifest=data/'collection-manifest.json';photo=root/'photo.JPG';photo.write_bytes(b'photo')
            manifest.write_text('{}',encoding='utf-8')
            self.assertFalse(media_services._protected(photo))
            media_services._json(manifest,dict(version=1,operation='copy_unique_media',destination=str(root),sources_untouched=True,status='complete',files=[]))
            self.assertTrue(media_services._protected(photo))
            media_services._json(manifest,dict(version=1,operation='wrong',destination=str(root)))
            self.assertFalse(media_services._protected(photo))
    def test_scan_structured_progress_counts_hash_work_and_finishes_monotone(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'a.JPG').write_bytes(b'same'); (root/'b.JPG').write_bytes(b'same')
            (root/'unique.MOV').write_bytes(b'unique-size')
            progress=ProgressRecorder(); groups=scan_duplicates([root],progress)
            self.assertEqual(len(groups),1)
            events=progress.events; final=events[-1]
            self.assertTrue(progress.messages); self.assertIsNone(events[0]['files_total']); self.assertIsNone(events[0]['bytes_total']); self.assertIsNone(events[0]['percent'])
            self.assertEqual(final['operation'],'scan'); self.assertEqual(final['stage'],'Завершено')
            self.assertEqual((final['files_done'],final['files_total']),(2,2))
            self.assertEqual((final['bytes_done'],final['bytes_total']),(8,8)); self.assertEqual(final['percent'],100)
            self.assertEqual([e['files_done'] for e in events],sorted(e['files_done'] for e in events))
            self.assertEqual([e['bytes_done'] for e in events],sorted(e['bytes_done'] for e in events))

    def test_scan_with_no_candidates_has_definite_zero_work_completion(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); (root/'a.JPG').write_bytes(b'unique')
            progress=ProgressRecorder(); self.assertEqual(scan_duplicates([root],progress),[])
            final=progress.events[-1]
            self.assertEqual((final['files_done'],final['files_total'],final['bytes_done'],final['bytes_total']),(0,0,0,0))
            self.assertEqual(final['percent'],100); self.assertEqual(final['eta_seconds'],0)

    def test_quarantine_progress_counts_five_passes_and_commit_before_file_done(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); protected=root/'AFC'; protected.mkdir()
            keeper=protected/'a.JPG'; protected_extra=protected/'b.JPG'; duplicate=root/'c.JPG'
            for path in (keeper,protected_extra,duplicate):path.write_bytes(b'same')
            digest=hashlib.sha256(b'same').hexdigest(); group=[dict(path=str(path),size=4,sha256=digest) for path in (keeper,protected_extra,duplicate)]
            class CommitRecorder(ProgressRecorder):
                def detail(self,event):
                    super().detail(event)
                    if event['files_done']:
                        self_case.assertFalse(duplicate.exists())
                        journals=list((root/'_duplicates').glob('*/restore.json'))
                        self_case.assertEqual(len(journals),1)
                        journal=json.loads(journals[0].read_text(encoding='utf-8'))
                        self_case.assertEqual(journal['moves'][0]['state'],'moved')
            self_case=self; progress=CommitRecorder()
            result=quarantine_duplicates([group],root,progress)
            events=progress.events; final=events[-1]
            self.assertEqual(result['files'],1); self.assertEqual(result['skipped'],1)
            self.assertEqual((final['files_done'],final['files_total']),(1,1))
            self.assertEqual((final['bytes_done'],final['bytes_total']),(20,20)); self.assertEqual(final['percent'],100)
            self.assertTrue(protected_extra.exists()); self.assertTrue(keeper.exists())
            self.assertEqual([e['bytes_done'] for e in events],sorted(e['bytes_done'] for e in events))
            self.assertEqual([e['files_done'] for e in events],sorted(e['files_done'] for e in events))
            self.assertTrue(all(e['percent']<100 for e in events if e['files_total'] and e['files_done']<e['files_total']))

    def test_progress_eta_waits_for_elapsed_data_and_byte_events_are_throttled(self):
        from media_services import _OperationProgress
        clock=[0.0]; progress=ProgressRecorder()
        with patch('media_services.time.monotonic',side_effect=lambda:clock[0]):
            metrics=_OperationProgress(progress,'scan'); metrics.set_stage('enumerate','Список')
            metrics.files_total=1; metrics.bytes_total=100; metrics.set_stage('hash','Проверка')
            clock[0]=.1; metrics.add_bytes(10); metrics.emit(force=True)
            self.assertIsNone(progress.events[-1]['eta_seconds'])
            count=len(progress.events)
            clock[0]=.2; metrics.add_bytes(10)
            clock[0]=.3; metrics.add_bytes(10)
            self.assertEqual(len(progress.events),count)
            clock[0]=.4; metrics.add_bytes(10)
            self.assertEqual(len(progress.events),count+1); self.assertIsNone(progress.events[-1]['eta_seconds'])
            clock[0]=.7; metrics.add_bytes(10)
            self.assertIsNotNone(progress.events[-1]['eta_seconds']); self.assertGreater(progress.events[-1]['speed_bytes_per_second'],0)
            self.assertAlmostEqual(progress.events[-1]['eta_seconds'],.7)

    def test_cancel_during_quarantine_copy_keeps_original_and_moved_count_zero(self):
        import itertools
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); keeper=root/'a.MOV'; duplicate=root/'b.MOV'; content=b'x'*(9*1024*1024)
            keeper.write_bytes(content); duplicate.write_bytes(content); digest=hashlib.sha256(content).hexdigest()
            group=[dict(path=str(path),size=len(content),sha256=digest) for path in (keeper,duplicate)]
            cancel=threading.Event()
            class CancelCopy(ProgressRecorder):
                def detail(self,event):
                    super().detail(event)
                    if event['stage_id']=='copy' and event['bytes_done']>len(content)*2:cancel.set()
            progress=CancelCopy(); clock=itertools.count(0,.3)
            with patch('media_services.time.monotonic',side_effect=lambda:next(clock)):
                with self.assertRaises(CancelledError):quarantine_duplicates([group],root,progress,cancel)
            self.assertTrue(cancel.is_set()); self.assertEqual(duplicate.read_bytes(),content); self.assertEqual(keeper.read_bytes(),content)
            journal=json.loads(next((root/'_duplicates').glob('*/restore.json')).read_text(encoding='utf-8'))
            self.assertTrue(journal['moves']); self.assertTrue(all(row['state']=='planned' for row in journal['moves']))
            self.assertTrue(all(e['files_done']==0 for e in progress.events)); self.assertNotEqual(progress.events[-1]['percent'],100)

    def test_hash_failure_after_copy_keeps_original_and_does_not_report_completion(self):
        import media_services
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); keeper=root/'a.JPG'; duplicate=root/'b.JPG'
            keeper.write_bytes(b'same'); duplicate.write_bytes(b'same'); digest=hashlib.sha256(b'same').hexdigest()
            group=[dict(path=str(path),size=4,sha256=digest) for path in (keeper,duplicate)]
            real_sha=media_services._sha
            def failed_written_hash(path,cancel=None,on_bytes=None):
                actual=real_sha(path,cancel,on_bytes)
                return '0'*64 if Path(path).parent.parent.name=='_duplicates' else actual
            progress=ProgressRecorder()
            with patch('media_services._sha',side_effect=failed_written_hash):
                with self.assertRaises(OSError):quarantine_duplicates([group],root,progress)
            self.assertEqual(duplicate.read_bytes(),b'same'); self.assertEqual(keeper.read_bytes(),b'same')
            self.assertTrue(all(e['files_done']==0 for e in progress.events)); self.assertNotEqual(progress.events[-1]['percent'],100)

    def test_restore_progress_counts_four_passes_and_files_after_durable_journal(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); keeper=root/'a.JPG'; duplicate=root/'b.JPG'
            keeper.write_bytes(b'same'); duplicate.write_bytes(b'same'); digest=hashlib.sha256(b'same').hexdigest()
            group=[dict(path=str(path),size=4,sha256=digest) for path in (keeper,duplicate)]
            moved=quarantine_duplicates([group],root)
            class RestoreRecorder(ProgressRecorder):
                def detail(self,event):
                    super().detail(event)
                    if event['files_done']:
                        self_case.assertEqual(duplicate.read_bytes(),b'same')
                        journal=json.loads(Path(moved['journal']).read_text(encoding='utf-8'))
                        self_case.assertEqual(journal['moves'][0]['state'],'restored')
            self_case=self; progress=RestoreRecorder(); result=restore_duplicates(moved['journal'],progress)
            self.assertEqual(result['files'],1); final=progress.events[-1]
            self.assertEqual(final['operation'],'restore'); self.assertEqual((final['files_done'],final['files_total']),(1,1))
            self.assertEqual((final['bytes_done'],final['bytes_total']),(16,16)); self.assertEqual(final['percent'],100)
            self.assertEqual([e['bytes_done'] for e in progress.events],sorted(e['bytes_done'] for e in progress.events))
            self.assertEqual([e['files_done'] for e in progress.events],sorted(e['files_done'] for e in progress.events))
            progress=ProgressRecorder(); restore_duplicates(moved['journal'],progress)
            self.assertEqual((progress.events[-1]['files_total'],progress.events[-1]['bytes_total'],progress.events[-1]['percent']),(0,0,100))

    def test_verified_copy_progress_counts_stream_and_written_hash(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=root/'a.MOV'; source.write_bytes(b'media-bytes')
            progress=ProgressRecorder(); result=verified_copy([dict(path=str(source))],root/'out',progress)
            self.assertEqual(source.read_bytes(),b'media-bytes'); final=progress.events[-1]
            self.assertEqual(final['operation'],'copy'); self.assertEqual((final['files_done'],final['files_total']),(1,1))
            self.assertEqual((final['bytes_done'],final['bytes_total']),(22,22)); self.assertEqual(final['percent'],100)
            self.assertEqual(result['bytes'],11)

    def test_cancel_restoration_copy_removes_partial_source_but_keeps_quarantine(self):
        import itertools
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); keeper=root/'a.MOV'; duplicate=root/'b.MOV'; content=b'x'*(9*1024*1024)
            keeper.write_bytes(content); duplicate.write_bytes(content); digest=hashlib.sha256(content).hexdigest()
            group=[dict(path=str(path),size=len(content),sha256=digest) for path in (keeper,duplicate)]
            moved=quarantine_duplicates([group],root); cancel=threading.Event()
            class CancelRestore(ProgressRecorder):
                def detail(self,event):
                    super().detail(event)
                    if event['stage_id']=='restore_copy' and event['bytes_done']>len(content)*2:cancel.set()
            progress=CancelRestore(); clock=itertools.count(0,.3)
            with patch('media_services.time.monotonic',side_effect=lambda:next(clock)):
                with self.assertRaises(CancelledError):restore_duplicates(moved['journal'],progress,cancel)
            self.assertTrue(cancel.is_set()); self.assertFalse(duplicate.exists()); self.assertEqual(keeper.read_bytes(),content)
            journal=json.loads(Path(moved['journal']).read_text(encoding='utf-8'))
            self.assertEqual(journal['moves'][0]['state'],'moved')
            self.assertEqual(Path(journal['moves'][0]['destination']).read_bytes(),content)
            self.assertTrue(all(e['files_done']==0 for e in progress.events)); self.assertNotEqual(progress.events[-1]['percent'],100)

    def test_custom_duplicate_folder_is_used_and_can_be_restored(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);original=root/'AFC'/'one.JPG';original.parent.mkdir()
            extra=root/'old'/'two.JPG';extra.parent.mkdir()
            for p in (original,extra):p.write_bytes(b'same-image')
            selected=root/'My chosen folder'
            groups=scan_duplicates([root])
            result=quarantine_duplicates(groups,selected,direct=True)
            output=Path(result['destination'])
            self.assertEqual(output.parent,selected.resolve())
            self.assertTrue(output.name.startswith('Дубли_'))
            self.assertFalse((selected/'_duplicates').exists())
            self.assertTrue(original.exists());self.assertFalse(extra.exists())
            self.assertEqual(restore_duplicates(result['journal'])['files'],1)
            self.assertEqual(extra.read_bytes(),b'same-image')
    def test_quarantine_destination_cannot_be_inside_protected_afc(self):
        with tempfile.TemporaryDirectory() as folder:
            selected=Path(folder)/'AFC'/'duplicates'
            with self.assertRaises(ValueError):quarantine_duplicates([],selected,direct=True)
            self.assertFalse(selected.exists())
    def test_catalog_uses_manifest_dates_and_survives_missing_old_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); data=root/'_program'; data.mkdir(); photo=root/'AFC'/'DCIM'/'100APPLE'/'IMG_0001.WEBP'; photo.parent.mkdir(parents=True); photo.write_bytes(b'image')
            missing=photo.with_name('gone.JPG')
            with sqlite3.connect(data/'manifest.sqlite') as db:
                db.execute('create table files(destination,obj,sha256,status,size)')
                db.execute('insert into files values(?,?,?,?,?)',(str(photo),json.dumps({'mtime':'2024-02-03T04:05:06','path':'/DCIM/100APPLE/IMG_0001.WEBP'}),'digest','verified',5))
                db.execute('insert into files values(?,?,?,?,?)',(str(missing),'{}','digest','verified',7))
            db.close()
            records=load_catalog(root)
            self.assertEqual(len(records),1); self.assertEqual(records[0]['date'],'2024-02-03T04:05:06'); self.assertEqual(records[0]['kind'],'photo'); self.assertEqual(records[0]['sha256'],'digest')

    def test_duplicate_scan_hashes_content_skips_journals_and_same_root(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); (root/'AFC').mkdir(); (root/'other').mkdir(); (root/'_program').mkdir()
            (root/'AFC'/'one.JPG').write_bytes(b'same'); (root/'other'/'two.JPG').write_bytes(b'same'); (root/'other'/'different.JPG').write_bytes(b'else'); (root/'_program'/'hidden.JPG').write_bytes(b'same')
            groups=scan_duplicates([root,root/'AFC'])
            self.assertEqual(len(groups),1); self.assertEqual(len(groups[0]),2); self.assertIn('AFC',groups[0][0]['path'])

    def test_scan_cancelled_has_no_side_effects(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); (root/'a.JPG').write_bytes(b'a'); cancelled=threading.Event(); cancelled.set()
            with self.assertRaises(CancelledError):scan_duplicates([root],cancel=cancelled)
            self.assertEqual((root/'a.JPG').read_bytes(),b'a')

    def test_verified_copy_keeps_original_and_never_overwrites_existing_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=root/'image.JPG'; source.write_bytes(b'original-data'); target=root/'backup'
            first=verified_copy([{'path':str(source)}],target); copied=Path(first['items'][0]['destination']); copied.write_bytes(b'previous-file')
            second=verified_copy([{'path':str(source)}],target)
            self.assertEqual(copied.read_bytes(),b'previous-file'); self.assertEqual(source.read_bytes(),b'original-data')
            self.assertEqual(Path(second['items'][0]['destination']).read_bytes(),b'original-data')
            self.assertEqual(second['items'][0]['sha256'],hashlib.sha256(b'original-data').hexdigest())

    def test_quarantine_leaves_keeper_and_afc_paths_and_writes_restore_record(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); afc=root/'AFC'; afc.mkdir(); other=root/'copy'; other.mkdir()
            keeper=afc/'one.JPG'; protected=afc/'two.JPG'; redundant=other/'three.JPG'
            for path in (keeper,protected,redundant):path.write_bytes(b'same-image')
            digest=hashlib.sha256(b'same-image').hexdigest()
            group=[dict(path=str(path),size=10,sha256=digest) for path in (keeper,protected,redundant)]
            result=quarantine_duplicates([group],root)
            self.assertTrue(keeper.exists()); self.assertTrue(protected.exists()); self.assertFalse(redundant.exists()); self.assertEqual(result['files'],1)
            journal=json.loads(Path(result['journal']).read_text(encoding='utf-8')); moved=journal['moves'][0]
            self.assertEqual(moved['state'],'moved'); self.assertEqual(Path(moved['destination']).read_bytes(),b'same-image'); self.assertEqual(moved['source'],str(redundant.resolve()))

    def test_changed_duplicate_is_never_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); keeper=root/'a.JPG'; duplicate=root/'b.JPG'; keeper.write_bytes(b'same'); duplicate.write_bytes(b'else')
            digest=hashlib.sha256(b'same').hexdigest(); group=[dict(path=str(path),size=4,sha256=digest) for path in (keeper,duplicate)]
            with self.assertRaises(OSError):quarantine_duplicates([group],root)
            self.assertEqual(duplicate.read_bytes(),b'else'); self.assertEqual(keeper.read_bytes(),b'same')

    def test_quarantine_restores_verified_file_and_refuses_occupied_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); keeper=root/'a.JPG'; duplicate=root/'b.JPG'
            keeper.write_bytes(b'same'); duplicate.write_bytes(b'same'); digest=hashlib.sha256(b'same').hexdigest()
            group=[dict(path=str(path),size=4,sha256=digest) for path in (keeper,duplicate)]
            result=quarantine_duplicates([group],root)
            duplicate.write_bytes(b'new-original')
            with self.assertRaises(FileExistsError):restore_duplicates(result['journal'])
            self.assertEqual(duplicate.read_bytes(),b'new-original')
            duplicate.unlink()
            restored=restore_duplicates(result['journal'])
            self.assertEqual(restored['files'],1); self.assertEqual(duplicate.read_bytes(),b'same'); self.assertEqual(keeper.read_bytes(),b'same')
            journal=json.loads(Path(result['journal']).read_text(encoding='utf-8'))
            self.assertEqual(journal['moves'][0]['state'],'restored'); self.assertTrue(Path(journal['moves'][0]['destination']).is_file())
            self.assertEqual(restore_duplicates(result['journal'])['files'],0)

    def test_restore_rejects_changed_keeper_without_creating_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); keeper=root/'a.JPG'; duplicate=root/'b.JPG'
            keeper.write_bytes(b'same'); duplicate.write_bytes(b'same'); digest=hashlib.sha256(b'same').hexdigest()
            result=quarantine_duplicates([[dict(path=str(path),size=4,sha256=digest) for path in (keeper,duplicate)]],root)
            keeper.write_bytes(b'else')
            with self.assertRaises(OSError):restore_duplicates(result['journal'])
            self.assertFalse(duplicate.exists())

    def test_album_membership_uses_variable_coredata_table_numbers(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot=Path(folder)/'Photos.sqlite'
            with sqlite3.connect(snapshot) as db:
                db.execute('create table ZGENERICALBUM(Z_PK INTEGER,ZTITLE TEXT,ZKIND INTEGER,ZTRASHEDSTATE INTEGER)')
                db.execute('create table ZASSET(Z_PK INTEGER,ZDIRECTORY TEXT,ZFILENAME TEXT,ZTRASHEDSTATE INTEGER)')
                db.execute('create table Z_42ASSETS(Z_42ALBUMS INTEGER,Z_7ASSETS INTEGER)')
                db.executemany('insert into ZGENERICALBUM values(?,?,?,?)',[(1,'Путешествия',2,0),(2,'Пустой',2,0),(3,'progress-sync',3571,0),(4,'Удалённый',2,1)])
                db.executemany('insert into ZASSET values(?,?,?,?)',[(1,'DCIM/100APPLE','IMG_0001.HEIC',0),(2,'DCIM/100APPLE','IMG_0002.MOV',0),(3,'DCIM/100APPLE','IMG_0003.JPG',1)])
                db.executemany('insert into Z_42ASSETS values(?,?)',[(1,1),(1,2),(1,3),(3,1),(4,1)])
            db.close()
            albums=read_photo_albums(snapshot)
            self.assertEqual(albums,[dict(id='1',name='Путешествия',paths=['/DCIM/100APPLE/IMG_0001.HEIC','/DCIM/100APPLE/IMG_0002.MOV'])])

    def test_unknown_album_schema_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            snapshot=Path(folder)/'Photos.sqlite'
            sqlite3.connect(snapshot).close()
            with self.assertRaises(ValueError):read_photo_albums(snapshot)

    def test_thumbnail_is_cached_and_source_unchanged(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=root/'test.PNG'; Image.new('RGB',(10,20),'blue').save(source)
            before=source.read_bytes(); first=get_thumb(source,root/'cache'); second=get_thumb(source,root/'cache')
            self.assertEqual(first,second); self.assertEqual(source.read_bytes(),before)
            with Image.open(first) as thumb:self.assertEqual(thumb.size,(280,220))

    def test_phone_share_token_allowlist_range_and_escaped_labels(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=root/'a&b.JPG'; source.write_bytes(b'0123456789'); (root/'secret.JPG').write_bytes(b'secret')
            share=PhoneShare([{'path':str(source)}]); share.start(); base=f'http://127.0.0.1:{share.server.server_port}/{share.token}/'
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                body=opener.open(base,timeout=3).read().decode(); self.assertIn('a&amp;b.JPG',body); self.assertNotIn(str(root),body)
                req=urllib.request.Request(base+'file/0',headers={'Range':'bytes=2-5'})
                with opener.open(req,timeout=3) as response:self.assertEqual(response.status,206); self.assertEqual(response.read(),b'2345')
                for invalid in (base+'file/1',base+'../secret.JPG',base.replace(share.token,'wrong')+'file/0'):
                    with self.assertRaises(urllib.error.HTTPError) as error:opener.open(invalid,timeout=3)
                    self.assertEqual(error.exception.code,404)
            finally:share.stop()
            self.assertIsNone(share.server)

    def test_phone_share_stop_interrupts_existing_handler_connection(self):
        import time
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'large.MOV'
            with source.open('wb') as output:output.truncate(64*1024*1024)
            share=PhoneShare([dict(path=str(source))]); share.start()
            connection=socket.create_connection(('127.0.0.1',share.server.server_port),timeout=3)
            connection.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,4096)
            try:
                connection.sendall(f'GET /{share.token}/file/0 HTTP/1.1\r\nHost: localhost\r\n\r\n'.encode())
                deadline=time.monotonic()+3
                while not share._connections and time.monotonic()<deadline:time.sleep(.01)
                self.assertTrue(share._connections)
                share.stop(); self.assertTrue(share.stopped.is_set()); self.assertIsNone(share.server)
                deadline=time.monotonic()+3
                while share._connections and time.monotonic()<deadline:time.sleep(.01)
                self.assertFalse(share._connections)
            finally:connection.close(); share.stop()

if __name__=='__main__':unittest.main()
