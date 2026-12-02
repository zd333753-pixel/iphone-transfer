import asyncio
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from engine import Engine, AFC, atomic_json, safe_destination, unbacked_family_members

class FakeDevice:
    name='afc'
    identity='test-device'
    def __init__(self,corrupt=False):
        self.data={'/DCIM/100APPLE/a.JPG':b'first-photo','/DCIM/100APPLE/b.MOV':b'video-data'}
        self.deleted=[]
        self.corrupt=corrupt
    async def inventory(self,progress):
        return [dict(path=p,name=Path(p).name,size=len(d),identity=p,folder=str(Path(p).parent)) for p,d in self.data.items()]
    async def read(self,obj,output,progress):
        data=self.data[obj['path']]
        if output:output.write(data)
        progress(len(data))
        return hashlib.sha256(data+(b'bad' if self.corrupt and output is None else b'')).hexdigest()
    async def delete(self,obj):
        self.deleted.append(obj['path']);del self.data[obj['path']]
    async def exists(self,obj):return obj['path'] in self.data
    async def close(self):pass

class SafetyTests(unittest.TestCase):
    def make_batch_backend(self, hashes, approved_count=1):
        phone,obj,state=self.make_delete_backend(hashes,approved_count)
        sources=next(iter(phone.content_groups.values()))
        for source in sources:
            source.update(path=source['path'].replace('.JPG','.MOV'),
                name=source['name'].replace('.JPG','.MOV'),folder='/DCIM/100APPLE')
        state['active']={source['path'] for source in sources}
        for candidate in phone._wpd_size_index[4]:
            candidate['name']='EXPORT_'+candidate['identity']+'.MOV'
            candidate['path']='exports/'+candidate['name']
        async def delete_many(objects):
            state['events'].append('batch:'+','.join(item['identity'] for item in objects))
            state['active'].clear()
        phone._wpd.delete_many=delete_many
        return phone,[dict(source,sha256=obj['sha256']) for source in sources],state

    def test_pending_video_group_is_journaled_before_one_native_batch(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,objects,state=self.make_batch_backend({'a':digest,'b':digest},2)
        self.assertEqual(asyncio.run(phone.batch_delete_pending(objects)),2)
        self.assertEqual(state['events'],['pending:2','batch:a,b'])
        self.assertFalse(state['active'])

    def test_video_batch_never_deletes_same_size_wrong_content(self):
        phone,objects,state=self.make_batch_backend({'wrong':hashlib.sha256(b'else').hexdigest()})
        self.assertEqual(asyncio.run(phone.batch_delete_pending(objects)),0)
        self.assertEqual(state['events'],[])
        self.assertTrue(state['active'])

    def test_unselected_identical_video_blocks_entire_batch(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,objects,state=self.make_batch_backend({'a':digest,'b':digest})
        with self.assertRaises(IOError):asyncio.run(phone.batch_delete_pending(objects))
        self.assertEqual(state['events'],[])
        self.assertTrue(state['active'])

    def test_video_batch_cannot_expand_beyond_requested_asset_families(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,objects,state=self.make_batch_backend({'a':digest,'b':digest},2)
        with self.assertRaises(IOError):asyncio.run(phone.batch_delete_pending(objects[:1]))
        self.assertEqual(state['events'],[])
        self.assertEqual(len(state['active']),2)

    def test_invalid_family_copy_prevents_any_native_batch_mutation(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,objects,state=self.make_batch_backend({'a':digest})
        async def invalid_copy(sources):raise IOError('local family checksum changed')
        phone.mark_pending=invalid_copy
        with self.assertRaises(IOError):asyncio.run(phone.batch_delete_pending(objects))
        self.assertEqual(state['events'],[])
        self.assertTrue(state['active'])

    def test_native_acknowledgement_never_skips_a_still_exported_original(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,obj,state=self.make_delete_backend({'still-present':digest})
        phone.native_requests={obj['path']}
        asyncio.run(phone.delete(obj))
        self.assertFalse(state['active'])
        self.assertEqual(state['events'],['pending:1','delete:still-present'])

    def test_acknowledged_absent_export_is_deferred_until_raw_source_disappears(self):
        phone,obj,state=self.make_delete_backend({})
        phone.native_requests={obj['path']}
        self.assertIs(asyncio.run(phone.delete(obj)),False)
        self.assertTrue(state['active'])
        self.assertEqual(state['events'],[])

    def test_secondary_adjustment_data_matches_native_dat_before_deletion(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,obj,state=self.make_delete_backend({'IMG_A0001.DAT':digest})
        obj.update(name='AdjustmentsSecondary.data',support_only=True)
        asyncio.run(phone.delete(obj))
        self.assertFalse(state['active'])
        self.assertEqual(state['events'],['pending:1','delete:IMG_A0001.DAT'])

    def test_portrait_dat_cannot_be_separated_from_photo_by_limit(self):
        from engine import select_media
        items=[dict(path='/DCIM/a/'+name,name=name,folder='/DCIM/a',size=size)
            for name,size in [('IMG_0001.HEIC',10),('IMG_A0001.DAT',5),('IMG_O0001.AAE',3)]]
        self.assertEqual(select_media(items,17),[])
        self.assertEqual(len(select_media(items,18)),3)

    def test_duplicate_batch_planning_excludes_hidden_and_preserves_full_families(self):
        from engine import media_family
        def item(name,size):return dict(path='/DCIM/a/'+name,name=name,folder='/DCIM/a',size=size)
        chosen=[item('a.JPG',10),item('b.MOV',20),item('tail.MOV',70)]
        added=[item('a2.JPG',10),item('a2.AAE',3),item('b2.MOV',20),item('hidden.JPG',10),item('wrong.JPG',10)]
        good_a=hashlib.sha256(b'a').hexdigest();good_b=hashlib.sha256(b'b').hexdigest()
        class Phone:
            name='afc';identity='test'
            async def inventory(self,progress):return chosen+added
            async def read(self,obj,output,progress):
                return good_a if obj['name'] in ('a2.JPG','hidden.JPG') else good_b if obj['name']=='b2.MOV' else 'wrong'
        with tempfile.TemporaryDirectory() as directory:
            engine=Engine(directory,100,True);engine.backend=Phone()
            try:
                for source in chosen:
                    engine.save(source,Path(directory)/source['name'],good_a if source['name']=='a.JPG' else good_b,
                        'delete_pending' if source['name']=='a.JPG' else 'verified')
                atomic_json(engine.data/'excluded-hidden-families.json',[media_family(added[3])])
                asyncio.run(engine.include_duplicate_families(chosen,dict(chosen[0],sha256=good_a)))
                planned=json.loads((engine.data/'selection.json').read_text())
                self.assertEqual({source['name'] for source in planned},{'a.JPG','b.MOV','a2.JPG','a2.AAE','b2.MOV'})
                self.assertLessEqual(sum(source['size'] for source in planned),100)
                self.assertEqual(engine.db.execute('SELECT COUNT(*) FROM files').fetchone()[0],3)
            finally:engine.db.close()

    def test_status_reader_lock_preserves_watchdog_heartbeat(self):
        from app import read_status
        previous={'time':1000,'phase':'deleting'}
        with patch.object(Path,'read_text',side_effect=PermissionError('sharing lock')):
            self.assertIs(read_status(Path('status.json'),previous),previous)

    def test_invalid_status_read_preserves_last_valid_progress(self):
        from app import read_status
        previous={'time':1000,'deleted_files':2419}
        with patch.object(Path,'read_text',return_value='{'):
            self.assertIs(read_status(Path('status.json'),previous),previous)

    def test_unexported_video_edit_preview_is_deferred_without_mutation(self):
        phone,obj,state=self.make_delete_backend({})
        obj['path']='/PhotoData/Mutations/DCIM/100APPLE/IMG_0001/Adjustments/IMG_0001.JPG'
        self.assertIs(asyncio.run(phone.delete(obj)),False)
        self.assertTrue(state['active'])
        self.assertEqual(state['events'],[])

    def test_duplicate_expansion_keeps_touched_families_and_byte_limit(self):
        from engine import extend_selection_with_families,media_family
        def obj(name,size):return dict(path='/DCIM/a/'+name,name=name,folder='/DCIM/a',size=size)
        old=[obj('a.JPG',10),obj('b.MOV',40),obj('c.JPG',30)]
        duplicate=obj('d.MOV',40)
        chosen=extend_selection_with_families(old,[duplicate],{media_family(old[1])},100)
        self.assertEqual(sum(o['size'] for o in chosen),90)
        self.assertEqual({o['name'] for o in chosen},{'a.JPG','b.MOV','d.MOV'})

    def test_duplicate_expansion_cannot_drop_touched_or_split_family(self):
        from engine import extend_selection_with_families,media_family
        old=[dict(path='/DCIM/a/a.JPG',name='a.JPG',folder='/DCIM/a',size=70)]
        extra=[dict(path='/DCIM/a/b.JPG',name='b.JPG',folder='/DCIM/a',size=20),
               dict(path='/DCIM/a/b.MOV',name='b.MOV',folder='/DCIM/a',size=20)]
        with self.assertRaises(IOError):
            extend_selection_with_families(old,extra,{media_family(old[0])},100)

    def test_cached_unrelated_hash_skips_only_unrelated_file(self):
        good=hashlib.sha256(b'data').hexdigest()
        wrong=hashlib.sha256(b'else').hexdigest()
        phone,obj,state=self.make_delete_backend({'unrelated':wrong,'target':good})
        phone._wpd_hashes={('unrelated',4):wrong}
        calls=[]
        original=phone._wpd.read
        async def read(item,output,progress):
            calls.append(item['identity'])
            return await original(item,output,progress)
        phone._wpd.read=read
        asyncio.run(phone.delete(obj))
        self.assertEqual(calls,['target'])
        self.assertFalse(state['active'])

    def test_cached_matching_hash_never_replaces_fresh_content_check(self):
        good=hashlib.sha256(b'data').hexdigest()
        phone,obj,state=self.make_delete_backend({'changed':hashlib.sha256(b'else').hexdigest()})
        phone._wpd_hashes={('changed',4):good}
        with self.assertRaises(IOError):asyncio.run(phone.delete(obj))
        self.assertTrue(state['active'])
        self.assertEqual(state['events'],[])

    def test_interrupted_native_delete_defers_without_claiming_removal(self):
        phone,obj,state=self.make_delete_backend({})
        obj['resumed_pending']=True
        self.assertIs(asyncio.run(phone.delete(obj)),False)
        self.assertTrue(state['active'])
        self.assertEqual(state['events'],[])

    def test_windows_reconnect_identity_refreshes_only_before_read(self):
        from engine import WPD
        from types import SimpleNamespace
        item=SimpleNamespace(Path='new-handle',ExtendedProperty=lambda key:4)
        folder=SimpleNamespace(GetFolder=SimpleNamespace(ParseName=lambda name:item))
        phone=WPD.__new__(WPD)
        phone.folders={'202410_a':folder}
        obj=dict(folder='202410_a',name='image.HEIC',path='202410_a/image.HEIC',size=4,identity='old-handle')
        with self.assertRaises(ValueError):phone.find(obj)
        self.assertEqual(obj['identity'],'old-handle')
        self.assertIs(phone.find(obj,refresh=True),item)
        self.assertEqual(obj['identity'],'new-handle')
        self.assertIs(phone.find(obj),item)

    def test_edit_instruction_plist_is_matched_to_native_aae_content(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,obj,state=self.make_delete_backend({'native-AAE':digest})
        obj.update(name='Adjustments.plist',support_only=True)
        asyncio.run(phone.delete(obj))
        self.assertFalse(state['active'])
        self.assertEqual(state['events'],['pending:1','delete:native-AAE'])

    def test_empty_windows_folder_after_deletions_is_valid(self):
        from engine import WPD
        from types import SimpleNamespace
        folder=SimpleNamespace(GetFolder=SimpleNamespace(Items=lambda:[]))
        phone=WPD.__new__(WPD)
        phone.folders={'202401_a':folder}
        self.assertEqual(asyncio.run(phone.inventory(lambda message:None)),[])

    def test_external_render_cannot_be_split_from_original_by_limit(self):
        from engine import select_media
        original=dict(folder='/DCIM/100APPLE',name='IMG_0719.JPG',path='/DCIM/100APPLE/IMG_0719.JPG',size=10)
        rendered=dict(folder='/PhotoData/Mutations/DCIM/100APPLE/IMG_0719/Adjustments',
            name='FullSizeRender.jpg',path='/PhotoData/render.jpg',size=7,
            family_folder='/DCIM/100APPLE',family_stem='img_0719')
        self.assertEqual(select_media([original,rendered],16),[])
        self.assertEqual(len(select_media([original,rendered],17)),2)

    def test_original_removal_waits_for_native_rendered_resource(self):
        class EditedPhone(FakeDevice):
            def __init__(self):
                super().__init__()
                self.data={'/DCIM/100APPLE/IMG_0001.JPG':b'original',
                    '/PhotoData/Mutations/DCIM/100APPLE/IMG_0001/Adjustments/FullSizeRender.jpg':b'edited'}
            async def inventory(self,progress):
                items=await super().inventory(progress)
                for item in items:
                    item.update(family_folder='/DCIM/100APPLE',family_stem='img_0001')
                return items
            async def delete(self,obj):
                self.deleted.append(obj['path'])
                if obj['path'].startswith('/DCIM/'):
                    return False
                self.data.clear()
                return True
        with tempfile.TemporaryDirectory() as d:
            phone=EditedPhone()
            self.assertEqual(self.run_engine(d,phone),0)
            report=json.loads((Path(d)/'_program/result.json').read_text())
            self.assertEqual(report['deleted_files'],2)
            self.assertFalse(phone.data)

    def test_retained_native_resource_cannot_produce_complete_report(self):
        class RetainingPhone(FakeDevice):
            async def delete(self,obj):return False
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.run_engine(d,RetainingPhone()),3)
            self.assertFalse((Path(d)/'_program/result.json').exists())
            state=json.loads((Path(d)/'_program/status.json').read_text())
            self.assertEqual(state['phase'],'attention')
            self.assertEqual(state['remaining_assets'],2)

    def test_unavailable_native_export_preserves_source_and_continues_other_files(self):
        from engine import NativeExportUnavailableError
        class MissingExportPhone(FakeDevice):
            async def delete(self,obj):
                if obj['name']=='a.JPG':
                    raise NativeExportUnavailableError('No exact Windows export')
                return await super().delete(obj)
        with tempfile.TemporaryDirectory() as d:
            phone=MissingExportPhone()
            self.assertEqual(self.run_engine(d,phone),3)
            self.assertEqual(set(phone.data),{'/DCIM/100APPLE/a.JPG'})
            self.assertEqual(phone.deleted,['/DCIM/100APPLE/b.MOV'])
            state=json.loads((Path(d)/'_program/status.json').read_text())
            self.assertEqual(state['deleted_files'],1)
            self.assertEqual(state['remaining_assets'],1)
            self.assertFalse((Path(d)/'_program/result.json').exists())

    def test_partial_move_resumes_after_phone_finishes_pending_removal(self):
        class PartlyRetainingPhone(FakeDevice):
            async def delete(self,obj):
                if obj['name']=='b.MOV':return False
                return await super().delete(obj)
        with tempfile.TemporaryDirectory() as d:
            phone=PartlyRetainingPhone()
            self.assertEqual(self.run_engine(d,phone),3)
            state=json.loads((Path(d)/'_program/status.json').read_text())
            self.assertEqual(state['deleted_files'],1)
            self.assertEqual(state['remaining_assets'],1)
            phone.data.clear()
            self.assertEqual(self.run_engine(d,phone),0)
            result=json.loads((Path(d)/'_program/result.json').read_text())
            self.assertEqual(result['deleted_files'],2)
            self.assertEqual(json.loads((Path(d)/'_program/remaining-sources.json').read_text())['files'],[])

    def test_reappearing_source_prevents_false_completion_and_is_preserved(self):
        class RestoringPhone(FakeDevice):
            async def delete(self,obj):
                await super().delete(obj)
                if obj['name']=='b.MOV':
                    self.data['/DCIM/100APPLE/a.JPG']=b'restored-different-data'
        with tempfile.TemporaryDirectory() as d:
            phone=RestoringPhone()
            self.assertEqual(self.run_engine(d,phone),3)
            self.assertFalse((Path(d)/'_program/result.json').exists())
            self.assertEqual(phone.data['/DCIM/100APPLE/a.JPG'],b'restored-different-data')
            state=json.loads((Path(d)/'_program/status.json').read_text())
            self.assertEqual(state['deleted_files'],1)

    def test_new_edit_after_backup_blocks_asset_deletion(self):
        members=[{'folder':'/DCIM/100APPLE','name':'IMG_0001.HEIC','path':'/DCIM/100APPLE/IMG_0001.HEIC'}]
        listings={'/DCIM/100APPLE':['IMG_0001.HEIC','IMG_E0001.JPG','IMG_0002.HEIC']}
        self.assertEqual(unbacked_family_members(members,listings),['/DCIM/100APPLE/IMG_E0001.JPG'])

    def make_delete_backend(self,candidate_hashes,approved_count=1):
        digest=hashlib.sha256(b'data').hexdigest()
        sources=[{'path':'/DCIM/100APPLE/IMG_'+str(i)+'.JPG','name':'IMG_'+str(i)+'.JPG','size':4} for i in range(approved_count)]
        state={'active':{x['path'] for x in sources},'events':[]}
        class Windows:
            async def read(self,obj,output,progress):return candidate_hashes[obj['identity']]
            async def delete(self,obj):
                state['events'].append('delete:'+obj['identity'])
                if state['active']:state['active'].remove(sorted(state['active'])[0])
            async def close(self):pass
        phone=AFC.__new__(AFC)
        phone._wpd=Windows()
        phone._wpd_size_index={4:[{'identity':key,'name':'EXPORT_'+key+'.JPG','size':4} for key in candidate_hashes]}
        phone.content_groups={(4,digest):sources}
        async def exists(obj):return obj['path'] in state['active']
        async def pending(objects):state['events'].append('pending:'+str(len(objects)))
        phone.exists=exists
        phone.mark_pending=pending
        return phone,dict(sources[0],sha256=digest),state

    def test_windows_alias_is_matched_by_content_before_deletion(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,obj,state=self.make_delete_backend({'different-name':digest})
        asyncio.run(phone.delete(obj))
        self.assertEqual(state['events'],['pending:1','delete:different-name'])
        self.assertFalse(state['active'])

    def test_same_size_wrong_content_is_never_deleted(self):
        phone,obj,state=self.make_delete_backend({'wrong-image':hashlib.sha256(b'else').hexdigest()})
        with self.assertRaises(IOError):asyncio.run(phone.delete(obj))
        self.assertEqual(state['events'],[])
        self.assertTrue(state['active'])

    def test_unselected_identical_duplicate_prevents_deletion(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,obj,state=self.make_delete_backend({'copy-a':digest,'copy-b':digest})
        with self.assertRaises(IOError):asyncio.run(phone.delete(obj))
        self.assertEqual(state['events'],[])

    def test_all_verified_duplicates_are_journaled_before_group_deletion(self):
        digest=hashlib.sha256(b'data').hexdigest()
        phone,obj,state=self.make_delete_backend({'copy-a':digest,'copy-b':digest},approved_count=2)
        asyncio.run(phone.delete(obj))
        self.assertEqual(state['events'],['pending:2','delete:copy-a','delete:copy-b'])
        self.assertFalse(state['active'])

    def run_engine(self,root,device,move=True,limit=100):
        async def connect(expected=None):return device
        e=Engine(root,limit,move)
        try:
            with patch('engine.AFC.connect',connect):return asyncio.run(e.run())
        finally:e.db.close()

    def test_verified_move_and_restart_do_not_expand_selection(self):
        with tempfile.TemporaryDirectory() as d:
            phone=FakeDevice()
            self.assertEqual(self.run_engine(d,phone),0)
            self.assertEqual(len(phone.deleted),2)
            phone.data['/DCIM/100APPLE/new.JPG']=b'new'
            self.assertEqual(self.run_engine(d,phone),0)
            self.assertEqual(len(phone.deleted),2)
            self.assertIn('/DCIM/100APPLE/new.JPG',phone.data)
            report=json.loads((Path(d)/'_program/result.json').read_text())
            self.assertEqual(report['files'],2)

    def test_wrong_source_hash_prevents_all_deletion(self):
        with tempfile.TemporaryDirectory() as d:
            phone=FakeDevice(corrupt=True)
            async def no_sleep(seconds):pass
            with patch('engine.asyncio.sleep',no_sleep):
                self.assertEqual(self.run_engine(d,phone),2)
            self.assertEqual(phone.deleted,[])
            self.assertEqual(len(phone.data),2)
            self.assertFalse((Path(d)/'AFC/DCIM/100APPLE/a.JPG').exists())

    def test_byte_limit_cannot_delete_unselected_files(self):
        with tempfile.TemporaryDirectory() as d:
            phone=FakeDevice()
            self.assertEqual(self.run_engine(d,phone,limit=11),0)
            self.assertEqual(len(phone.deleted),1)
            report=json.loads((Path(d)/'_program/result.json').read_text())
            self.assertLessEqual(report['bytes'],11)

    def test_destination_cannot_escape(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):safe_destination(Path(d),'../../outside.JPG')

    def test_limit_cannot_separate_original_from_edited_photo(self):
        with tempfile.TemporaryDirectory() as d:
            phone=FakeDevice()
            phone.data={'/DCIM/100APPLE/IMG_0001.JPG':b'first-photo',
                        '/DCIM/100APPLE/IMG_E0001.JPG':b'edited-photo'}
            with self.assertRaises(ValueError):self.run_engine(d,phone,limit=11)
            self.assertEqual(phone.deleted,[])

    def test_independent_source_checksum_must_match(self):
        with tempfile.TemporaryDirectory() as d:
            local=Path(d)/'photo.JPG'
            local.write_bytes(b'correct-local-copy')
            phone=AFC.__new__(AFC)
            async def read(obj,output,progress):return 'incorrect-sha256'
            phone.read=read
            with self.assertRaises(IOError):asyncio.run(phone.verify_copy({'path':'/DCIM/photo.JPG'},local))

    def test_temporary_windows_reader_lock_does_not_fail_status(self):
        with tempfile.TemporaryDirectory() as d:
            import os
            actual_replace=os.replace
            attempts=[]
            def temporary_lock(source,destination):
                attempts.append(1)
                if len(attempts)<3:raise PermissionError('temporary reader lock')
                actual_replace(source,destination)
            path=Path(d)/'status.json'
            with patch('engine.os.replace',temporary_lock):atomic_json(path,{'phase':'running'})
            self.assertEqual(json.loads(path.read_text())['phase'],'running')
            self.assertEqual(len(attempts),3)

    def test_device_resource_exhaustion_reconnects_and_retries(self):
        phone=AFC.__new__(AFC)
        attempts=[]
        reconnects=[]
        async def operation():
            attempts.append(1)
            if len(attempts)==1:raise IOError('AFC status NO_RESOURCES')
            return 'recovered'
        async def reconnect():reconnects.append(1)
        phone.reconnect=reconnect
        self.assertEqual(asyncio.run(phone.resource_retry(operation)),'recovered')
        self.assertEqual(len(reconnects),1)

    def test_failed_handle_close_cannot_be_ignored(self):
        from datetime import datetime
        modified=datetime(2026,1,1)
        class Server:
            async def stat(self,path):return {'st_size':4,'st_mtime':modified}
            async def fopen(self,path,mode):return 7
            async def fread(self,handle,size):return b'data'
            async def fclose(self,handle):raise IOError('close failed')
        phone=AFC.__new__(AFC)
        phone.afc=Server()
        obj={'path':'/DCIM/photo.JPG','size':4,'mtime':modified.isoformat()}
        with self.assertRaisesRegex(IOError,'close failed'):
            asyncio.run(phone.read(obj,None,lambda n:None))

    def test_abrupt_disconnect_reconnects_instead_of_failing_every_file(self):
        phone=AFC.__new__(AFC)
        calls=[]
        async def operation():
            calls.append('operation')
            if calls.count('operation')==1:raise IOError('Connection was terminated abruptly.')
            return 'resumed'
        async def reconnect():calls.append('reconnect')
        phone.reconnect=reconnect
        self.assertEqual(asyncio.run(phone.resource_retry(operation)),'resumed')
        self.assertEqual(calls,['operation','reconnect','operation'])

if __name__=='__main__':unittest.main()
