from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFont
from PySide6.QtCore import QTimer
from desktop import Window,STYLE
out=Path('evidence');out.mkdir(exist_ok=True)
app=QApplication([]);app.setStyle('Fusion');app.setFont(QFont('Segoe UI',10));app.setStyleSheet(STYLE+f'QCheckBox::indicator:checked {{ image:url("{(Path("assets")/"check.svg").resolve().as_posix()}"); }}')
fixture=tempfile.TemporaryDirectory()
with patch.object(Window,'load_archive'),patch.object(Window,'probe'):
    window=Window(SimpleNamespace(destination=fixture.name,screenshot_dir=None));window.show()
    def capture_duplicate():
        dialog=app.activeModalWidget();assert dialog is not None
        dialog.setWindowTitle('ТЕСТ ИНТЕРФЕЙСА — демонстрационные данные')
        window.detail_target(dict(operation='quarantine',stage='ТЕСТ: проверка записанной копии',percent=40.5,files_done=120,files_total=300,bytes_done=40_500_000_000,bytes_total=100_000_000_000,speed_bytes_per_second=80_000_000,eta_seconds=744))
        dialog.grab().save(str(out/'duplicate-progress-demo.png'));dialog.reject();window.navigate('Инструменты');window.resize(940,680)
    def capture_tools():window.grab().save(str(out/'tools-small.png'));window.collection_dialog()
    def capture_collection():
        dialog=app.activeModalWidget();assert dialog is not None
        dialog.grab().save(str(out/'collection-dialog.png'));dialog.reject();window.close();app.quit()
    QTimer.singleShot(0,window.duplicates);QTimer.singleShot(500,capture_duplicate);QTimer.singleShot(900,capture_tools);QTimer.singleShot(1400,capture_collection)
    app.exec()
fixture.cleanup()
print('Draft UI captured; all displayed transfer numbers are labeled test data. No real collection operation was started.')
