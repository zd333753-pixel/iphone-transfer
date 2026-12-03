"""Offline catalogs, placeholder integrity, locale resolution and UI behavior."""
import ast
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt,QCoreApplication
from PySide6.QtWidgets import QApplication,QPushButton
import i18n

ROOT=Path(__file__).resolve().parent

class CatalogTests(unittest.TestCase):
    def tearDown(self):
        i18n.activate('ru')
        os.environ.pop('IPHONE_TRANSFER_LANGUAGE',None)
    def test_exactly_74_real_catalogs_with_all_messages(self):
        rows=i18n.languages();self.assertEqual(len(rows),74);self.assertEqual(len({row['code'] for row in rows}),74)
        base=json.loads((ROOT/'translations'/'ru.json').read_text(encoding='utf-8'))
        for row in rows:
            catalog=json.loads((ROOT/'translations'/(row['code']+'.json')).read_text(encoding='utf-8'))
            self.assertEqual(set(catalog),set(base),row['code'])
            for key,value in catalog.items():
                self.assertIsInstance(value,str);self.assertTrue(value.strip(),(row['code'],key))
                self.assertNotRegex(value,r'(?i)ZXQ(?:PH|ITEM)')
                self.assertEqual(i18n.placeholders(value),i18n.placeholders(key),(row['code'],key))
                self.assertEqual(value.count('\n'),key.count('\n'),(row['code'],key))
                self.assertTrue(any(c.isalpha() for c in value),(row['code'],key))
    def test_all_runtime_translation_keys_exist(self):
        base=json.loads((ROOT/'translations'/'ru.json').read_text(encoding='utf-8'))
        for filename in ('desktop.py','engine.py','media_services.py','phone_jobs.py','collection_service.py','photo_export.py','photo_parallel.py','app.py','purge_verified.py'):
            tree=ast.parse((ROOT/filename).read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in ('tr','tf') and node.args and isinstance(node.args[0],ast.Constant):
                    self.assertIn(node.args[0].value,base,(filename,node.lineno))
    def test_system_language_and_regional_variants(self):
        for requested,expected in [('ru_RU','ru'),('en_US','en'),('zh_TW','zh-hant'),('zh_CN','zh-hans'),('zh_HK','zh-hant'),('pt_PT','pt-pt'),('pt_BR','pt-br'),('no_NO','nb'),('tl','fil'),('xx_YY','en')]:
            self.assertEqual(i18n.resolve_language('auto',requested),expected)
    def test_dynamic_values_never_translated_or_reformatted(self):
        path=r'C:\users\Иван\صورة\image{private}.HEIC'
        for code in ('ru','en','de','ar','zh-hans'):
            i18n.activate(code)
            result=i18n.tf('Скопировано: {0}',path) if 'Скопировано: {0}' in i18n._catalog else i18n.tf('Файлов: {0}',path)
            self.assertIn(path,result)
    def test_navigation_ids_have_no_translation_collisions(self):
        for row in i18n.languages():
            i18n.activate(row['code'])
            labels=[i18n.tr(key) for key in ('Главная','Фото','Видео','Альбомы','Перенос','Инструменты')]
            self.assertEqual(len(set(labels)),6,(row['code'],labels))
    def test_imported_progress_strings_are_translated_when_emitted(self):
        from media_services import _OperationProgress
        class Callback:
            def __call__(self,message):pass
            def detail(self,event):self.event=event
        i18n.activate('en');callback=Callback();progress=_OperationProgress(callback,'fixture');progress.emit(force=True)
        self.assertEqual(callback.event['stage'],i18n.tr('Составление списка'))
        self.assertNotEqual(callback.event['stage'],'Составление списка')

class InterfaceLanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def tearDown(self):
        i18n.activate('ru');i18n.install_qt(self.app,'ru');os.environ.pop('IPHONE_TRANSFER_LANGUAGE',None)
    def test_unknown_qt_messages_fall_back_instead_of_disappearing(self):
        i18n.activate('en');i18n.install_qt(self.app,'en')
        self.assertEqual(QCoreApplication.translate('QPlatformTheme','&Yes'),'Yes')
        self.assertEqual(QCoreApplication.translate('FixtureContext','Unknown native label'),'Unknown native label')
    def test_language_setting_persists_without_interrupting_current_operation(self):
        from desktop import Window
        i18n.activate('ru')
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'):
            window=Window(SimpleNamespace(destination=folder,screenshot_dir=None,no_phone_probe=True))
            try:
                self.assertEqual(window.language_combo.count(),75)
                window.busy=True
                with patch('desktop.QMessageBox.information') as notice:
                    window.language_combo.setCurrentIndex(window.language_combo.findData('de'))
                self.assertEqual(window.config['language'],'de');notice.assert_called_once();self.assertTrue(window.busy)
                saved=json.loads(window.config_path.read_text(encoding='utf-8'));self.assertEqual(saved['language'],'de')
                self.assertEqual(i18n.current_language(),'ru')
            finally:window.close()
    def test_every_language_can_open_all_main_pages(self):
        from desktop import Window
        with tempfile.TemporaryDirectory() as folder,patch.object(Window,'load_archive'),patch.object(Window,'probe'):
            for row in i18n.languages():
                i18n.activate(row['code']);i18n.install_qt(self.app,row['code'])
                window=Window(SimpleNamespace(destination=folder,screenshot_dir=None,no_phone_probe=True))
                try:
                    for name in ('Главная','Фото','Видео','Альбомы','Перенос','Инструменты'):
                        window.navigate(i18n.tr(name));self.assertEqual(window.page_name,i18n.tr(name))
                    expected=Qt.LayoutDirection.RightToLeft if row['rtl'] else Qt.LayoutDirection.LeftToRight
                    self.assertEqual(window.layoutDirection(),expected)
                    self.assertFalse(any('Приватная резервная копия' in button.text() for button in window.findChildren(QPushButton)))
                finally:window.close()

if __name__=='__main__':unittest.main()
