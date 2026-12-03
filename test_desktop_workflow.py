"""User-visible desktop and isolation regression checks; fixture data only."""
import asyncio
from contextlib import closing
import json
import msvcrt
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch,AsyncMock
from PySide6.QtCore import Qt,QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QLineEdit,QPushButton
from desktop import Window,STYLE
from engine import Engine,worker
from phone_jobs import create_session

class SessionTests(unittest.TestCase):
    def test_isolated_copy_worker_preserves_phone_and_writes_verified_media(self):
        from test_engine import FakeDevice
        with tempfile.TemporaryDirectory() as folder:
            phone=FakeDevice();objects=asyncio.run(phone.inventory(lambda x:None))
            root=Path(folder);session=create_session(root,dict(identity=phone.identity,objects=objects,transport='USB'))
            with patch('engine.AFC.connect',new=AsyncMock(return_value=phone)):
                self.assertEqual(asyncio.run(worker(root,0,False,session)),0)
            self.assertEqual((root/'AFC'/'DCIM'/'100APPLE'/'a.JPG').read_bytes(),b'first-photo')
            self.assertEqual(len(phone.data),2);self.assertFalse(phone.deleted)
            self.assertTrue(json.loads((session/'result.json').read_text())['status']=='complete')
            self.assertFalse((root/'_program'/'manifest.sqlite').exists())
    def test_selection_copies_full_live_and_edit_family_without_deletion_intent(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            objects=[
                dict(path='/DCIM/100APPLE/IMG_0001.HEIC',name='IMG_0001.HEIC',folder='/DCIM/100APPLE',size=3,mtime='2026-01-01'),
                dict(path='/DCIM/100APPLE/IMG_0001.MOV',name='IMG_0001.MOV',folder='/DCIM/100APPLE',size=4,mtime='2026-01-01'),
                dict(path='/PhotoData/Mutations/DCIM/100APPLE/IMG_0001/Adjustments/FullSizeRender.jpg',name='FullSizeRender.jpg',folder='/PhotoData/Mutations/DCIM/100APPLE/IMG_0001/Adjustments',family_folder='/DCIM/100APPLE',family_stem='img_0001',size=5,mtime='2026-01-01'),
                dict(path='/DCIM/100APPLE/IMG_0002.JPG',name='IMG_0002.JPG',folder='/DCIM/100APPLE',size=2,mtime='2026-01-01')]
            original=Engine(root,0)
            original.db.execute('insert into settings values("device","fixture")')
            original.db.commit();original.db.close()
            session=create_session(root,dict(identity='fixture',objects=objects,transport='USB'),[objects[0]['path']])
            selected=json.loads((session/'selection.json').read_text())
            self.assertEqual(len(selected),3)
            self.assertNotIn(objects[-1],selected)
            self.assertNotEqual(session,root/'_program')
            with closing(sqlite3.connect(session/'manifest.sqlite')) as db:
                self.assertEqual(db.execute('select value from settings where name="device"').fetchone(),('fixture',))
            self.assertEqual(json.loads((session/'job.json').read_text())['operation'],'copy')
    def test_second_session_cannot_write_archive_while_first_worker_has_lock(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);shared=root/'_program';shared.mkdir()
            with (shared/'archive-worker.lock').open('w+b') as held:
                held.write(b'0');held.flush();held.seek(0)
                msvcrt.locking(held.fileno(),msvcrt.LK_NBLCK,1)
                with patch.object(Engine,'run',new_callable=AsyncMock) as run:
                    code=asyncio.run(worker(root,0,False,shared/'sessions'/'second'))
                    self.assertEqual(code,1);run.assert_not_awaited()
            self.assertFalse((root/'AFC').exists())

class InterfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setStyle('Fusion');cls.app.setStyleSheet(STYLE)
    def test_autocopy_poll_keeps_wifi_transport(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe') as probe:
            w=Window(SimpleNamespace(destination=folder,screenshot_dir=None))
            try:
                w.auto.blockSignals(True);w.auto.setChecked(True);w.auto.blockSignals(False)
                w.device=dict(transport='Network');w.config['wifi_host']='192.0.2.10';w.last_probe=0
                probe.reset_mock();w.poll()
                probe.assert_called_once_with(transport='Network',host='192.0.2.10',automatic=True)
                w.device=None;w.config['last_transport']='Network';w.last_probe=0
                probe.reset_mock();w.poll()
                probe.assert_called_once_with(transport='Network',host='192.0.2.10',automatic=True)
            finally:w.close()
    def test_photo_export_dialog_dispatches_owner_selected_paths_and_format(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'):
            base=Path(folder);source=base/'source';source.mkdir();target=base/'JPEG'
            from PIL import Image
            Image.new('RGB',(4,3),'red').save(source/'photo.png')
            w=Window(SimpleNamespace(destination=str(source),screenshot_dir=None))
            try:
                def fill():
                    dialog=QApplication.activeModalWidget()
                    dialog.findChild(QLineEdit,'photoExportSource').setText(str(source))
                    dialog.findChild(QLineEdit,'photoExportTarget').setText(str(target))
                    dialog.findChild(QPushButton,'photoExportStart').click()
                with patch.object(w,'local_job') as job:
                    QTimer.singleShot(0,fill);w.photo_export_dialog()
                fn=job.call_args.args[1]
                with patch('desktop.export_photos',return_value={'files':1}) as export:
                    self.assertEqual(fn(lambda message:None),{'files':1})
                self.assertEqual(export.call_args.kwargs['format'],'jpeg')
                self.assertEqual(export.call_args.kwargs['quality'],98)
                # Windows TEMP may use an 8.3 alias; compare canonical paths.
                self.assertEqual(export.call_args.args[1],target.resolve())
                self.assertEqual(len(export.call_args.args[0]),1)
            finally:w.close()
    def test_removed_private_feature_is_absent_even_with_old_enabled_settings(self):
        from engine import atomic_json
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'):
            data=Path(folder)/'_program';data.mkdir();settings=data/'desktop-settings.json'
            atomic_json(settings,dict(private_backup_enabled=True,private_device_id='fixture',private_server={'host':'fixture'},open_after=False))
            w=Window(SimpleNamespace(destination=folder,screenshot_dir=None))
            try:
                self.assertFalse(hasattr(w,'private_backup_dialog'));self.assertFalse(hasattr(w,'launch_private_sync'))
                self.assertFalse(any('Приватная резервная копия' in b.text() for b in w.findChildren(QPushButton)))
                w.poll()
                config=json.loads(settings.read_text(encoding='utf-8'))
                self.assertFalse(any(k.startswith('private_') for k in config));self.assertFalse(config['open_after'])
            finally:w.close()
    def test_blank_export_destination_does_not_start_copy(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'):
            w=Window(SimpleNamespace(destination=folder,screenshot_dir=None));visible=[]
            try:
                def reject_blank():
                    d=QApplication.activeModalWidget();d.findChild(QLineEdit,'photoExportTarget').clear();d.findChild(QPushButton,'photoExportStart').click();visible.append(d.isVisible());d.reject()
                with patch.object(w,'local_job') as job,patch('desktop.QMessageBox.warning') as warning:
                    QTimer.singleShot(0,reject_blank);w.photo_export_dialog()
                job.assert_not_called();warning.assert_called_once();self.assertEqual(visible,[True])
            finally:w.close()
    def test_partial_local_job_never_shuts_down_or_claims_complete(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'):
            w=Window(SimpleNamespace(destination=folder,screenshot_dir=None))
            try:
                w.bar.setRange(0,1000);w.bar.setValue(1000)
                def execute(operation,done,*args):done(operation(lambda message:None))
                with patch.object(w,'job',side_effect=execute),patch.object(w,'finish_options') as finish:
                    w.local_job('Export',lambda p:dict(status='partial',files=1,failed_files=1,journal='report.json'))
                finish.assert_not_called()
                self.assertIn('ошибками',w.transfer_title.text())
                self.assertNotIn('100%',w.progress_label.text())
                self.assertLess(w.bar.value(),1000)
            finally:w.close()
    def test_grid_list_selection_filter_and_navigation(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'):
            w=Window(SimpleNamespace(destination=folder,screenshot_dir=None));w.show()
            try:
                w.catalog=[dict(id=str(i),path='',name=f'IMG_{i}.JPG',size=100+i,kind='photo',date='2026-01-01',album='2026-01',source='archive') for i in range(3)]
                QTest.mouseClick(w.nav['Фото'],Qt.MouseButton.LeftButton)
                w.tiles[0].check.setChecked(True);self.assertEqual(len(w.selected),1)
                w.switch_view(True)
                first=w.table.topLevelItem(0)
                self.assertEqual(first.checkState(0),Qt.CheckState.Checked)
                first.setCheckState(0,Qt.CheckState.Unchecked);self.assertFalse(w.selected)
                w.switch_view(False);self.assertFalse(w.tiles[0].check.isChecked())
                extra=[dict(id=str(i),path='',name=f'OTHER_{i}.JPG',size=100,kind='photo',date='2026-01-01',album='2026-01',source='archive') for i in range(3,80)]
                w.catalog.extend(extra);w.render_gallery();w.switch_view(True)
                self.assertEqual(w.table.topLevelItemCount(),80)
                w.search.setText('IMG_1');self.assertEqual(len(w.visible_items()),1)
                w.select_visible(True);self.assertEqual(w.selected,{'1'})
                for name in ('Инструменты','Перенос','Альбомы','Главная'):
                    QTest.mouseClick(w.nav[name],Qt.MouseButton.LeftButton)
                    self.assertTrue(w.nav[name].isChecked());self.assertEqual(w.page_name,name)
                self.assertFalse(w.active)
            finally:w.close();self.app.processEvents()
    def test_shutdown_requires_current_success_and_cancel_aborts_own_countdown(self):
        from engine import atomic_json
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'),patch('desktop.subprocess.run') as shutdown:
            w=Window(SimpleNamespace(destination=folder,screenshot_dir=None))
            try:
                w.open_after.setChecked(False);w.shutdown_after.setChecked(True)
                w.session=Path(folder)/'job';w.session.mkdir()
                atomic_json(w.session/'job.json',dict(selected_bytes=100))
                atomic_json(w.session/'status.json',dict(phase='complete',time=1,verified_bytes=100,verified_files=1))
                w.job_started=time.time();w.active=True;w.launched=time.time()
                w.child=SimpleNamespace(poll=lambda:0)
                w.poll();shutdown.assert_not_called();self.assertTrue(w.active)
                atomic_json(w.session/'status.json',dict(phase='complete',time=time.time(),verified_bytes=100,verified_files=1))
                w.child=SimpleNamespace(poll=lambda:0);w.poll()
                self.assertFalse(w.active);self.assertTrue(w.shutdown_token)
                self.assertIn('/s',shutdown.call_args.args[0])
                w.pause();self.assertFalse(w.shutdown_token)
                self.assertEqual(shutdown.call_args.args[0],['shutdown','/a'])
            finally:w.close();self.app.processEvents()
    def test_custom_duplicate_folder_cancel_and_exact_confirmation(self):
        from PySide6.QtWidgets import QMessageBox
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'):
            w=Window(SimpleNamespace(destination=folder,screenshot_dir=None))
            try:
                with patch('desktop.QFileDialog.getExistingDirectory',return_value=''),patch('desktop.QMessageBox.question') as confirm,patch.object(w,'job') as job:
                    w.move_duplicate_groups([],w,lambda result:None)
                    confirm.assert_not_called();job.assert_not_called()
                chosen=Path(folder)/'My duplicates'
                with patch('desktop.QFileDialog.getExistingDirectory',return_value=str(chosen)),patch('desktop.QMessageBox.question',return_value=QMessageBox.StandardButton.Yes) as confirm,patch('desktop.quarantine_duplicates',return_value={}) as backend,patch.object(w,'job',side_effect=lambda fn,done,description:fn(lambda text:None)):
                    w.move_duplicate_groups([],w,lambda result:None)
                    self.assertIn(str(chosen.resolve()),confirm.call_args.args[2])
                    self.assertEqual(backend.call_args.args[1],chosen.resolve())
                    self.assertTrue(backend.call_args.kwargs['direct'])
            finally:w.close();self.app.processEvents()

if __name__=='__main__':unittest.main()
