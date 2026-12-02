import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from PIL import Image
from photo_export import export_photos
from photo_parallel import export_photos_parallel
from media_services import CancelledError

class ParallelExportTests(unittest.TestCase):
    def fixture(self,root,count=8):
        source=root/'sources';source.mkdir();paths=[]
        for index in range(count):
            path=source/(str(index)+'.png');Image.new('RGB',(24,16),(index*20%255,80,140)).save(path);paths.append(path)
        return paths
    def test_parallel_outputs_resume_and_source_preservation(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=self.fixture(root);before=[p.read_bytes() for p in paths];events=[]
            def progress(message):pass
            progress.detail=events.append
            report=export_photos_parallel(paths,root/'JPEG',progress=progress,source_roots=[root/'sources'],workers=4)
            self.assertEqual(report['status'],'complete');self.assertEqual(report['files'],len(paths))
            self.assertEqual(len(list((root/'JPEG').glob('*.jpg'))),len(paths))
            state=json.loads(Path(report['journal']).read_text(encoding='utf-8'))
            self.assertEqual(state['status'],'complete');self.assertEqual(len(state['items']),len(paths))
            for row in state['items'].values():
                output=Path(row['destination']);self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(),row['result_sha256'])
                with Image.open(output) as image:self.assertEqual(image.size,(24,16));image.load()
            self.assertEqual([p.read_bytes() for p in paths],before)
            self.assertEqual(events[-1]['percent'],100.)
            self.assertTrue(all(e['percent']<100 for e in events[:-1]))
            resumed=export_photos_parallel(paths,root/'JPEG',workers=4)
            self.assertEqual(resumed['resumed_files'],len(paths));self.assertEqual(resumed['created_files'],0)
            self.assertEqual(len(list((root/'JPEG').glob('*.jpg'))),len(paths))
    def test_resumes_existing_sequential_outputs_without_duplicate_files(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=self.fixture(root)
            serial=export_photos(paths[:3],root/'JPEG','jpeg',98)
            old={p.name:p.read_bytes() for p in (root/'JPEG').glob('*.jpg')}
            result=export_photos_parallel(paths,root/'JPEG',workers=4)
            self.assertEqual(result['resumed_files'],3);self.assertEqual(result['created_files'],len(paths)-3)
            self.assertEqual(len(list((root/'JPEG').glob('*.jpg'))),len(paths))
            for name,data in old.items():self.assertEqual((root/'JPEG'/name).read_bytes(),data)
    def test_partial_result_never_emits_success_100_percent(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=self.fixture(root);bad=root/'sources'/'broken.heic';bad.write_bytes(b'not an image');paths.append(bad);events=[]
            def progress(message):pass
            progress.detail=events.append
            result=export_photos_parallel(paths,root/'JPEG',progress=progress)
            self.assertEqual(result['status'],'partial');self.assertEqual(result['failed_files'],1)
            self.assertLess(events[-1]['percent'],100.)
            self.assertEqual(json.loads(Path(result['journal']).read_text(encoding='utf-8'))['status'],'partial')
            self.assertEqual(bad.read_bytes(),b'not an image')
    def test_cancellation_has_durable_resume_and_no_temporary_files(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=self.fixture(root);cancel=threading.Event()
            def progress(message):pass
            progress.detail=lambda event:cancel.set() if event['files_done'] else None
            with self.assertRaises(CancelledError):export_photos_parallel(paths,root/'JPEG',progress=progress,cancel=cancel)
            state=json.loads((root/'JPEG'/'_photo_export'/'jpeg-q98.json').read_text(encoding='utf-8'))
            self.assertEqual(state['status'],'paused');self.assertFalse(list((root/'JPEG').glob('*.tmp')))
            result=export_photos_parallel(paths,root/'JPEG')
            self.assertEqual(result['files'],len(paths));self.assertEqual(len(list((root/'JPEG').glob('*.jpg'))),len(paths))
    def test_fatal_worker_failure_cannot_mark_main_manifest_complete(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=self.fixture(root)
            with patch('photo_parallel.export_photos',side_effect=OSError('fixture write failure')):
                with self.assertRaises(OSError):export_photos_parallel(paths,root/'JPEG')
            state=json.loads((root/'JPEG'/'_photo_export'/'jpeg-q98.json').read_text(encoding='utf-8'))
            self.assertEqual(state['status'],'failed');self.assertFalse(list((root/'JPEG').glob('*.jpg')))
    def test_target_in_sources_is_rejected_before_export(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);paths=self.fixture(root)
            with self.assertRaises(ValueError):export_photos_parallel(paths,root/'sources'/'JPEG',source_roots=[root/'sources'])
            self.assertFalse((root/'sources'/'JPEG').exists())
    def test_worker_count_change_does_not_replace_new_record_with_historical_part(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'sources';source.mkdir();a=None;b=None
            for number in range(1000):
                path=source/(str(number)+'.png');identifier=hashlib.sha256(os.path.normcase(str(path.resolve())).encode()).hexdigest();value=int(identifier,16)
                if a is None and value%3==2 and value%4==0:a=path
                if b is None and value%4==2:b=path
                if a is not None and b is not None:break
            self.assertIsNotNone(a);self.assertIsNotNone(b)
            Image.new('RGB',(24,16),'red').save(a);Image.new('RGB',(24,16),'blue').save(b)
            export_photos_parallel([a,b],root/'JPEG',workers=3)
            Image.new('RGB',(24,16),'green').save(a)
            report=export_photos_parallel([a,b],root/'JPEG',workers=4)
            rows=json.loads(Path(report['journal']).read_text(encoding='utf-8'))['items']
            identifier=hashlib.sha256(os.path.normcase(str(a.resolve())).encode()).hexdigest()
            self.assertEqual(rows[identifier]['source_sha256'],hashlib.sha256(a.read_bytes()).hexdigest())
            outputs=set((root/'JPEG').glob('*.jpg'))
            resumed=export_photos([a,b],root/'JPEG','jpeg',98)
            self.assertEqual(resumed['resumed_files'],2);self.assertEqual(resumed['created_files'],0)
            self.assertEqual(set((root/'JPEG').glob('*.jpg')),outputs)

if __name__=='__main__':unittest.main()
