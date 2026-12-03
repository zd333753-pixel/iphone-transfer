"""Offline interface catalogs. User media, file paths and values are never sent out."""
import json
import os
from pathlib import Path
import string

ROOT=Path(__file__).resolve().parent/'translations'
_language='ru'
_catalog={}
_english={}
_metadata=None

def languages():
    global _metadata
    if _metadata is None:_metadata=json.loads((ROOT/'languages.json').read_text(encoding='utf-8'))
    return _metadata

def resolve_language(requested,system=None):
    supported={item['code'] for item in languages()}
    if requested=='auto' or not requested:
        if system is None:
            from PySide6.QtCore import QLocale
            system=QLocale.system().name()
        requested=system
    value=str(requested).replace('_','-').lower()
    if value in supported:return value
    if value.startswith('zh'):return 'zh-hant' if any(x in value for x in ('hant','tw','hk','mo')) else 'zh-hans'
    if value.startswith('pt'):return 'pt-pt' if value.startswith('pt-pt') else 'pt-br'
    if value in ('no','no-no'):return 'nb'
    if value=='tl':return 'fil'
    base=value.split('-')[0]
    return base if base in supported else 'en'

def activate(requested='auto',system=None):
    global _language,_catalog,_english
    code=resolve_language(requested,system)
    _english=json.loads((ROOT/'en.json').read_text(encoding='utf-8'))
    _catalog=json.loads((ROOT/(code+'.json')).read_text(encoding='utf-8'))
    _language=code
    os.environ['IPHONE_TRANSFER_LANGUAGE']=code
    return code

def current_language():return _language

def tr(source):
    if _language=='ru':return source
    return _catalog.get(source) or _english.get(source) or source

def tf(source,*values):
    pattern=tr(source)
    try:return pattern.format(*values)
    except (IndexError,KeyError,ValueError):return source.format(*values)

def placeholders(value):
    return tuple(sorted(field for _,field,_,_ in string.Formatter().parse(value) if field is not None))

def install_qt(app,code):
    from PySide6.QtCore import Qt,QTranslator,QLocale,QLibraryInfo
    rtl=next(item['rtl'] for item in languages() if item['code']==code)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft if rtl else Qt.LayoutDirection.LeftToRight)
    QLocale.setDefault(QLocale(code.replace('-','_')))
    class Buttons(QTranslator):
        def isEmpty(self):return False
        def translate(self,context,sourceText,disambiguation=None,n=-1):
            mapping={'Yes':'Да','&Yes':'Да','No':'Нет','&No':'Нет','OK':'ОК','Cancel':'Отмена','Close':'Закрыть','Save':'Сохранить','Open':'Открыть','Browse':'Обзор','Done':'Готово'}
            if context in ('QPlatformTheme','QDialogButtonBox','QMessageBox') and sourceText in mapping:return tr(mapping[sourceText])
            return None
    old=getattr(app,'_interface_button_translator',None)
    if old is not None:app.removeTranslator(old);old.deleteLater()
    old_qt=getattr(app,'_locale_qt_translator',None)
    if old_qt is not None:app.removeTranslator(old_qt);old_qt.deleteLater()
    qt=QTranslator(app)
    if qt.load(QLocale(code.replace('-','_')),'qtbase','_',QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):app.installTranslator(qt)
    app._locale_qt_translator=qt
    translator=Buttons(app);app.installTranslator(translator);app._interface_button_translator=translator
