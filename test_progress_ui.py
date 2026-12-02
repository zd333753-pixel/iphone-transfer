import unittest
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import time
from PySide6.QtWidgets import QApplication
from desktop import OperationMeter,remaining_text,Window

class MeterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def test_unknown_total_then_known_bytes_files_and_eta(self):
        meter=OperationMeter()
        try:
            meter.update_progress(dict(stage='Составление списка',percent=None,files_done=0,files_total=None,bytes_total=None,eta_seconds=None))
            self.assertEqual(meter.bar.maximum(),0)
            self.assertIn('рассчитывается',meter.timing.text())
            meter.update_progress(dict(stage='Проверка копии',percent=25,files_done=2,files_total=8,bytes_done=250_000_000,bytes_total=1_000_000_000,speed_bytes_per_second=10_000_000,eta_seconds=75))
            self.assertEqual(meter.bar.value(),250);self.assertIn('2 из 8',meter.counter.text());self.assertIn('Осталось:',meter.timing.text())
            meter.completed('Завершено')
            self.assertEqual(meter.bar.value(),1000);self.assertEqual(meter.timing.text(),'Завершено')
        finally:meter.close()
    def test_duration_is_explicitly_approximate(self):
        self.assertIn('рассчитывается',remaining_text(None))
        self.assertEqual(remaining_text(75),'Осталось: ~1 мин')
        self.assertEqual(remaining_text(3660),'Осталось: ~1 ч 1 мин')
    def test_new_job_error_cannot_reuse_previous_completed_meter(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'),patch.object(Window,'error'):
            window=Window(SimpleNamespace(destination=folder,screenshot_dir=None));meter=OperationMeter()
            try:
                old=dict(stage='Завершено',percent=100,files_done=5,files_total=5,bytes_done=5,bytes_total=5,eta_seconds=0)
                window.latest_detail=old;meter.update_progress(old);window.detail_target=meter.update_progress
                def failed(progress):raise OSError('No free space')
                window.job(failed,lambda result:None,'Test')
                until=time.time()+3
                while window.busy and time.time()<until:self.app.processEvents();time.sleep(.01)
                self.assertFalse(window.busy);self.assertLess(meter.bar.value(),1000)
                self.assertIn('не завершена',meter.phase.text());self.assertNotIn('5 из 5',meter.counter.text())
            finally:window.close();meter.close();self.app.processEvents()

if __name__=='__main__':unittest.main()
