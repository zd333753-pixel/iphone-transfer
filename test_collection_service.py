from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import threading
import json
from collection_service import create_collection_plan,copy_collection

class CollectionTests(unittest.TestCase):
    def test_core_plan_treats_appledouble_as_metadata_without_cli_normalization(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source';source.mkdir();target=root/'unified'
            fork=source/'._photo.JPG';fork.write_bytes(bytes.fromhex('00051607')+b'fork-data')
            real=source/'._real.JPG';real.write_bytes(b'real image bytes')
            plan=create_collection_plan([source],target)
            self.assertEqual(plan['source_media_files'],1);self.assertEqual(plan['unique_media_files'],1);self.assertEqual(plan['support_files'],1)
            support=next(row for row in plan['items'] if row['support'])
            self.assertEqual(support['relative'],str(Path('_metadata')/'source-01'/'._photo.JPG'))
            copy_collection(plan)
            self.assertFalse((target/'._photo.JPG').exists());self.assertEqual((target/support['relative']).read_bytes(),fork.read_bytes())
            self.assertEqual((target/'._real.JPG').read_bytes(),real.read_bytes());self.assertTrue(fork.exists());self.assertTrue(real.exists())
    def test_incremental_ledger_and_resume_after_interruption(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);source=base/'source';source.mkdir();target=base/'target'
            (source/'one.JPG').write_bytes(b'photo-one')
            (source/'two.JPG').write_bytes(b'photo-two')
            plan=create_collection_plan([source],target);cancel=threading.Event()
            def progress(message):pass
            progress.detail=lambda event:cancel.set() if event['files_done']==1 else None
            from media_services import CancelledError
            with self.assertRaises(CancelledError):copy_collection(plan,progress,cancel)
            manifest=json.loads((target/'_program'/'collection-manifest.json').read_text(encoding='utf-8'))
            committed=[json.loads(line) for line in Path(manifest['verification_ledger']).read_text(encoding='utf-8').splitlines()]
            self.assertEqual(len(committed),1)
            self.assertTrue(Path(committed[0]['destination']).is_file())
            result=copy_collection(plan)
            self.assertEqual(result['files'],2)
            manifest=json.loads((target/'_program'/'collection-manifest.json').read_text(encoding='utf-8'))
            committed=[json.loads(line) for line in Path(manifest['verification_ledger']).read_text(encoding='utf-8').splitlines()]
            self.assertEqual(manifest['status'],'complete')
            self.assertEqual(committed,manifest['files'])
            self.assertEqual(len(list(target.glob('*.JPG'))),2)
    def test_same_names_different_content_and_edited_versions_are_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);one=base/'one';two=base/'two';target=base/'unified';one.mkdir();two.mkdir()
            (one/'IMG_0001.JPG').write_bytes(b'original')
            (two/'IMG_0001.JPG').write_bytes(b'edited')
            (two/'alias.JPG').write_bytes(b'original')
            (one/'IMG_0001.MOV').write_bytes(b'live-photo')
            (one/'IMG_0001.AAE').write_bytes(b'edit-instructions')
            plan=create_collection_plan([one,two],target)
            self.assertEqual(plan['unique_media_files'],3);self.assertEqual(plan['support_files'],1)
            result=copy_collection(plan)
            photos=list(target.glob('*.JPG'))
            self.assertEqual(len(photos),2);self.assertEqual({p.read_bytes() for p in photos},{b'original',b'edited'})
            self.assertEqual((target/'IMG_0001.MOV').read_bytes(),b'live-photo')
            self.assertEqual(len(list((target/'_metadata').rglob('*.AAE'))),1)
            self.assertEqual((one/'IMG_0001.JPG').read_bytes(),b'original')
            self.assertEqual(result['files'],3);self.assertTrue(result['sources_untouched'])
            from media_services import load_catalog
            self.assertEqual(len(load_catalog(target)),3)
            self.assertEqual(copy_collection(plan)['files'],3)
            self.assertEqual(len(list(target.glob('*.JPG'))),2)
    def test_source_changed_after_plan_is_not_published(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);source=base/'source';source.mkdir();photo=source/'one.JPG';photo.write_bytes(b'before');target=base/'target'
            plan=create_collection_plan([source],target);photo.write_bytes(b'after!')
            with self.assertRaises(OSError):copy_collection(plan)
            self.assertFalse((target/'one.JPG').exists());self.assertEqual(photo.read_bytes(),b'after!')
    def test_existing_different_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);source=base/'source';source.mkdir();(source/'one.JPG').write_bytes(b'original');target=base/'target'
            plan=create_collection_plan([source],target);target.mkdir();(target/'one.JPG').write_bytes(b'user-file')
            with self.assertRaises(FileExistsError):copy_collection(plan)
            self.assertEqual((target/'one.JPG').read_bytes(),b'user-file')
    def test_replan_accounts_for_verified_existing_outputs_on_tight_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);source=base/'source';source.mkdir();(source/'one.JPG').write_bytes(b'original');target=base/'target'
            plan=create_collection_plan([source],target);copy_collection(plan)
            with patch('collection_service.shutil.disk_usage',return_value=SimpleNamespace(free=512*1024*1024+1)):
                resumed=create_collection_plan([source],target)
            self.assertTrue(resumed['can_copy']);self.assertEqual(resumed['remaining_bytes'],0);self.assertEqual(resumed['existing_verified_files'],1)
    def test_insufficient_space_stops_before_creating_collection(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);source=base/'source';source.mkdir();(source/'one.JPG').write_bytes(b'original');target=base/'target'
            plan=create_collection_plan([source],target)
            with patch('collection_service.shutil.disk_usage',return_value=SimpleNamespace(free=0)):
                with self.assertRaises(OSError):copy_collection(plan)
            self.assertFalse(target.exists());self.assertEqual((source/'one.JPG').read_bytes(),b'original')
    def test_collection_cannot_be_inside_source(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);(base/'one.JPG').write_bytes(b'original')
            with self.assertRaises(ValueError):create_collection_plan([base],base/'nested')
    def test_cancel_during_copy_keeps_sources_and_removes_partial_output(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);source=base/'source';source.mkdir();photo=source/'one.JPG';photo.write_bytes(b'x'*(5*1024*1024));target=base/'target'
            plan=create_collection_plan([source],target);cancel=threading.Event()
            def progress(text):pass
            progress.detail=lambda event:cancel.set() if event['bytes_done']>0 else None
            from media_services import CancelledError
            with self.assertRaises(CancelledError):copy_collection(plan,progress,cancel)
            self.assertTrue(photo.exists());self.assertFalse((target/'one.JPG').exists())
            self.assertFalse(list(target.glob('*.part')))
    def test_bad_written_checksum_does_not_publish_or_change_original(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);source=base/'source';source.mkdir();photo=source/'one.JPG';photo.write_bytes(b'original');target=base/'target'
            plan=create_collection_plan([source],target)
            with patch('collection_service._sha',return_value='wrong'):
                with self.assertRaises(OSError):copy_collection(plan)
            self.assertEqual(photo.read_bytes(),b'original');self.assertFalse((target/'one.JPG').exists())

if __name__=='__main__':unittest.main()
