import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from app import main

class ExportRequestTests(unittest.TestCase):
    def test_request_runs_photo_service_without_phone_worker_or_desktop(self):
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/'source.png';source.write_bytes(b'fixture');path=Path(d)/'job.json';path.write_text(json.dumps(dict(operation='photo_export',paths=[str(source)],target='output',quality=98)),encoding='utf-8')
            with patch('sys.argv',['app','--export-request',str(path)]),patch('photo_export.export_photos',return_value=dict(status='complete',files=1,failed_files=0)) as export,patch('app.worker') as phone:
                self.assertEqual(main(),0)
            phone.assert_not_called();self.assertEqual(export.call_args.args[:4],([str(source)],'output','jpeg',98))
    def test_blank_target_is_rejected_before_service(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'job.json';path.write_text(json.dumps(dict(operation='photo_export',paths=['source.png'],target=' ')),encoding='utf-8')
            with patch('sys.argv',['app','--export-request',str(path)]),patch('photo_export.export_photos') as export:
                self.assertEqual(main(),2)
            export.assert_not_called()
    def test_partial_export_returns_failure_exit_code(self):
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/'source.png';source.write_bytes(b'fixture');path=Path(d)/'job.json';path.write_text(json.dumps(dict(operation='photo_export',paths=[str(source)],target='output')),encoding='utf-8')
            with patch('sys.argv',['app','--export-request',str(path)]),patch('photo_export.export_photos',return_value=dict(status='partial',failed_files=1)):
                self.assertEqual(main(),2)
    def test_nonphotos_and_missing_files_are_rejected_without_creating_target(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);video=root/'video.mp4';video.write_bytes(b'fixture');target=root/'output';job=root/'job.json'
            for source in [video,root/'missing.mp4',root/'missing.png']:
                job.write_text(json.dumps(dict(operation='photo_export',paths=[str(source)],target=str(target))),encoding='utf-8')
                with patch('sys.argv',['app','--export-request',str(job)]),patch('photo_export.export_photos') as export:
                    self.assertEqual(main(),2)
                export.assert_not_called();self.assertFalse(target.exists())
    def test_zero_exported_photos_can_never_return_success(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=root/'source.png';source.write_bytes(b'fixture');job=root/'job.json'
            job.write_text(json.dumps(dict(operation='photo_export',paths=[str(source)],target=str(root/'output'))),encoding='utf-8')
            with patch('sys.argv',['app','--export-request',str(job)]),patch('photo_export.export_photos',return_value=dict(status='complete',files=0,failed_files=0)):
                self.assertEqual(main(),2)

if __name__=='__main__':unittest.main()
