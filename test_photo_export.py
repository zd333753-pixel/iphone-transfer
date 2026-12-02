import hashlib
import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch
from PIL import Image,ImageCms,ImageOps
from photo_export import export_photos,_safe_stem,CancelledError

class PhotoExportTests(unittest.TestCase):
    def fixture(self,root,name='image.png',mode='RGB'):
        source=root/'sources'/name; source.parent.mkdir(parents=True,exist_ok=True)
        Image.new(mode,(6,4),(60,120,180,100) if mode=='RGBA' else (60,120,180)).save(source)
        return source
    def entry(self,report):
        journal=json.loads(Path(report['journal']).read_text(encoding='utf-8'))
        return next(row for row in journal['items'].values() if row.get('status')=='complete')
    def qt_read(self,path,size):
        from PySide6.QtGui import QImageReader
        reader=QImageReader(str(path)); reader.setAutoTransform(True); result=reader.read()
        self.assertFalse(result.isNull(),reader.errorString()); self.assertEqual((result.width(),result.height()),size)
    def test_oriented_jpeg_exif_icc_and_separate_decoder(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=root/'sources'/'portrait.png'; source.parent.mkdir()
            image=Image.new('RGB',(6,4),(20,50,190)); exif=Image.Exif(); exif[274]=6; exif[306]='2024:02:03 04:05:06'
            icc=ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes(); image.save(source,exif=exif,icc_profile=icc)
            before=source.read_bytes(); result=export_photos([dict(path=str(source))],root/'JPEG','jpeg',100,source_roots=[source.parent])
            self.assertEqual(result['status'],'complete'); row=self.entry(result); output=Path(row['destination'])
            with Image.open(output) as converted:
                self.assertEqual(converted.size,(4,6)); self.assertEqual(converted.getexif()[274],1); self.assertEqual(converted.getexif()[306],'2024:02:03 04:05:06'); self.assertEqual(converted.info['icc_profile'],icc)
                self.assertEqual(converted.layer[0][1:3],(1,1)) # JPEG 4:4:4 luma sampling
            self.assertEqual(source.read_bytes(),before); self.qt_read(output,(4,6))
    def test_png_preserves_decoded_rgba_pixels_and_separate_decoder(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=self.fixture(root,'alpha.webp','RGBA')
            with Image.open(source) as original:expected=original.convert('RGBA').tobytes()
            before=source.read_bytes(); report=export_photos([dict(path=str(source))],root/'PNG','png')
            row=self.entry(report)
            with Image.open(row['destination']) as result:self.assertEqual(result.convert('RGBA').tobytes(),expected)
            self.assertEqual(source.read_bytes(),before); self.qt_read(row['destination'],(6,4))
    def test_existing_jpeg_is_byte_copy_without_another_lossy_generation(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=self.fixture(root,'image.jpg'); before=source.read_bytes()
            report=export_photos([dict(path=str(source))],root/'JPEG','jpeg',100); row=self.entry(report)
            self.assertEqual(row['conversion'],'original_copy'); self.assertEqual(Path(row['destination']).read_bytes(),before)
    def test_jpeg_mpo_keeps_all_embedded_frames_without_lossy_reencoding(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'sources'/'hdr.jpg';source.parent.mkdir()
            primary=Image.new('RGB',(8,6),(30,80,150));gainmap=Image.new('L',(4,3),100)
            primary.save(source,format='MPO',save_all=True,append_images=[gainmap])
            before=source.read_bytes()
            with Image.open(source) as image:self.assertEqual(image.format,'MPO');self.assertEqual(image.n_frames,2)
            report=export_photos([source],root/'JPEG','jpeg',98);self.assertEqual(report['status'],'complete',report['failures'])
            row=self.entry(report);output=Path(row['destination'])
            self.assertEqual(row['conversion'],'original_copy');self.assertEqual(output.read_bytes(),before)
            with Image.open(output) as image:
                self.assertEqual(image.n_frames,2);image.seek(1);image.load();self.assertEqual(image.size,(4,3))
            self.qt_read(output,(8,6))
            self.assertEqual(export_photos([source],root/'JPEG','jpeg',98)['resumed_files'],1)
    def test_multiview_heic_exports_all_views_in_jpeg_mpo_and_resumes(self):
        import pillow_heif
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'sources'/'views.heic';source.parent.mkdir()
            container=pillow_heif.from_pillow(Image.new('RGB',(8,6),'red'))
            container.add_from_pillow(Image.new('RGB',(4,3),'green'));container.add_from_pillow(Image.new('RGB',(4,3),'blue'))
            container.save(source,save_all=True,quality=100);before=source.read_bytes()
            with Image.open(source) as image:self.assertEqual(image.n_frames,3)
            report=export_photos([source],root/'JPEG','jpeg',98);self.assertEqual(report['failed_files'],0,report['failures'])
            row=self.entry(report);self.assertEqual(row['frames'],3);self.assertEqual(row['frame_display_sizes'],[[8,6],[4,3],[4,3]])
            with Image.open(row['destination']) as image:
                self.assertEqual(image.format,'MPO');self.assertEqual(image.n_frames,3)
                for index,size in enumerate([(8,6),(4,3),(4,3)]):image.seek(index);image.load();self.assertEqual(image.size,size)
            self.qt_read(row['destination'],(8,6));self.assertEqual(source.read_bytes(),before)
            self.assertEqual(export_photos([source],root/'JPEG','jpeg',98)['resumed_files'],1)
    def test_png_preserves_16bit_greyscale(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=root/'sources'/'deep.tiff'; source.parent.mkdir()
            samples=[0,1,1000,32000,60000,65535]; Image.frombytes('I;16',(3,2),struct.pack('<6H',*samples)).save(source)
            report=export_photos([dict(path=str(source))],root/'PNG','png')
            self.assertEqual(report['failed_files'],0,report['failures'])
            with Image.open(self.entry(report)['destination']) as result:self.assertEqual(list(result.get_flattened_data()),samples)
    def test_generated_heic_exports_to_jpeg_and_png(self):
        import pillow_heif
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=root/'sources'/'synthetic.heic'; source.parent.mkdir()
            pillow_heif.from_pillow(Image.new('RGB',(8,6),(25,100,180))).save(source,quality=100)
            before=source.read_bytes()
            for format in ('jpeg','png'):
                report=export_photos([dict(path=str(source))],root/format,format)
                self.assertEqual(report['failed_files'],0,report['failures']); self.qt_read(self.entry(report)['destination'],(8,6))
            self.assertEqual(source.read_bytes(),before)
    def test_colliding_names_and_repeated_items_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); a=self.fixture(root,'a/image.png'); b=self.fixture(root,'b/image.png')
            report=export_photos([dict(path=str(a)),dict(path=str(b)),dict(path=str(a))],root/'JPEG','jpeg')
            journal=json.loads(Path(report['journal']).read_text(encoding='utf-8')); paths=[row['destination'] for row in journal['items'].values()]
            self.assertEqual(report['files'],2); self.assertEqual(len(set(paths)),2)
            self.assertEqual(_safe_stem('CON.JPG'),'Фото_CON'); self.assertNotIn(':',_safe_stem('foo:bar.PNG'))
    def test_cancel_then_resume_verifies_existing_output_without_reencoding(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); a=self.fixture(root,'a.png'); b=self.fixture(root,'b.png'); cancel=threading.Event()
            def stop_second(message):
                if message.startswith('Проверка: 2 '):cancel.set()
            items=[dict(path=str(a)),dict(path=str(b))]
            with self.assertRaises(CancelledError):export_photos(items,root/'JPEG','jpeg',progress=stop_second,cancel=cancel)
            outputs=list((root/'JPEG').glob('*.jpg')); self.assertEqual(len(outputs),1); first_mtime=outputs[0].stat().st_mtime_ns
            cancel.clear(); report=export_photos(items,root/'JPEG','jpeg',cancel=cancel)
            self.assertEqual((report['created_files'],report['resumed_files']),(1,1)); self.assertEqual(outputs[0].stat().st_mtime_ns,first_mtime)
    def test_corrupt_resume_output_is_retained_and_new_verified_copy_is_created(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=self.fixture(root)
            first=export_photos([dict(path=str(source))],root/'JPEG'); output=Path(self.entry(first)['destination']); output.write_bytes(b'corrupt')
            report=export_photos([dict(path=str(source))],root/'JPEG')
            self.assertEqual(report['resumed_files'],0); self.assertEqual(report['created_files'],1); self.assertEqual(output.read_bytes(),b'corrupt')
            self.assertNotEqual(self.entry(report)['destination'],str(output))
    def test_target_within_source_tree_is_rejected_before_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=self.fixture(root)
            target=source.parent/'export'
            with self.assertRaises(ValueError):export_photos([dict(path=str(source))],target)
            self.assertFalse(target.exists())
            with self.assertRaises(ValueError):export_photos([dict(path=str(source))],root/'JPEG',quality=94)
    def test_decode_verification_failure_does_not_publish_result_or_modify_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=self.fixture(root); before=source.read_bytes()
            with patch('photo_export._verify',side_effect=OSError('decoder rejected result')):report=export_photos([dict(path=str(source))],root/'JPEG')
            self.assertEqual(report['status'],'partial'); self.assertEqual(report['failed_files'],1); self.assertFalse(list((root/'JPEG').glob('*.jpg'))); self.assertEqual(source.read_bytes(),before)
    def test_changed_source_before_commit_does_not_publish_derived_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=self.fixture(root)
            def change_source(message):
                if message.startswith('Сверка неизменности оригинала:'):source.write_bytes(b'changed externally')
            report=export_photos([dict(path=str(source))],root/'JPEG',progress=change_source)
            self.assertEqual(report['failed_files'],1); self.assertEqual(source.read_bytes(),b'changed externally'); self.assertFalse(list((root/'JPEG').glob('*.jpg')))
    def test_raw_and_animation_are_reported_and_do_not_silently_lose_data(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); raw=root/'sources'/'image.dng'; raw.parent.mkdir(); raw.write_bytes(b'raw original')
            gif=raw.with_name('animation.gif'); frames=[Image.new('RGB',(4,4),color) for color in ('red','blue')]; frames[0].save(gif,save_all=True,append_images=frames[1:],duration=100)
            report=export_photos([dict(path=str(raw)),dict(path=str(gif))],root/'PNG','png')
            self.assertEqual(report['failed_files'],2); self.assertEqual(report['files'],0); self.assertEqual(raw.read_bytes(),b'raw original'); self.assertTrue(gif.exists())
    def test_progress_reports_confirmed_files_and_unknown_output_size(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder); source=self.fixture(root)
            class Recorder:
                def __init__(self):self.events=[]
                def __call__(self,message):pass
                def detail(self,event):self.events.append(event)
            progress=Recorder(); report=export_photos([dict(path=str(source))],root/'JPEG',progress=progress)
            self.assertEqual(report['files'],1); final=progress.events[-1]
            self.assertEqual((final['files_done'],final['files_total'],final['percent']),(1,1,100)); self.assertIsNone(final['bytes_total'])
            self.assertTrue(all(e['eta_seconds'] is None for e in progress.events if e['files_done']==0))
            self.assertEqual([e['bytes_done'] for e in progress.events],sorted(e['bytes_done'] for e in progress.events))

    def test_incremental_ledger_avoids_full_manifest_per_photo_and_replays_uncheckpointed_rows(self):
        import photo_export
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);sources=[self.fixture(root,f'image{i:02}.jpg') for i in range(40)]
            items=[dict(path=str(source)) for source in sources]
            real_json=photo_export._json; snapshots=[]
            def observe(path,data):
                if Path(path).name=='jpeg-q95.json':snapshots.append(len(data['items']))
                return real_json(path,data)
            with patch('photo_export._json',side_effect=observe):report=export_photos(items,root/'JPEG')
            self.assertEqual(report['files'],40);self.assertLessEqual(len(snapshots),4)
            manifest=Path(report['manifest']);data=json.loads(manifest.read_text(encoding='utf-8'))
            events=[json.loads(line) for line in Path(data['event_ledger']).read_text(encoding='utf-8').splitlines()]
            self.assertEqual(len(events),120);self.assertEqual(sum(row['row']['status']=='complete' for row in events),40)
            # Model process loss after the durable ledger write but before a full checkpoint.
            data['items']={};data['last_sequence']=0;data['status']='running';real_json(manifest,data)
            resumed=export_photos(items,root/'JPEG')
            self.assertEqual((resumed['created_files'],resumed['resumed_files']),(0,40));self.assertEqual(len(list((root/'JPEG').glob('*.jpg'))),40)

    def test_resume_repairs_only_unfinished_final_ledger_write(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=self.fixture(root);items=[dict(path=str(source))]
            report=export_photos(items,root/'JPEG');data=json.loads(Path(report['manifest']).read_text(encoding='utf-8'));ledger=Path(data['event_ledger'])
            with ledger.open('ab') as output:output.write(b'{"sequence":')
            resumed=export_photos(items,root/'JPEG')
            self.assertEqual(resumed['resumed_files'],1);self.assertTrue(list(ledger.parent.glob('*.torn-*')))
            with ledger.open('ab') as output:output.write(b'not-json\n')
            with self.assertRaises(ValueError):export_photos(items,root/'JPEG')

if __name__=='__main__':unittest.main()
