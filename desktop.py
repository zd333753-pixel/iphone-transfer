"""Russian Windows desktop shell for verified iPhone media transfer."""
from i18n import tr, tf
from i18n import languages,activate,install_qt,current_language
import asyncio
import ctypes
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from PySide6.QtCore import Qt,QSize,QTimer,QObject,Signal,QRunnable,QThreadPool,QLocale
from PySide6.QtGui import QColor,QFont,QIcon,QPixmap,QPainter,QPen,QLinearGradient
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QFrame,QLabel,QPushButton,QVBoxLayout,QHBoxLayout,QGridLayout,QStackedWidget,QScrollArea,QComboBox,QLineEdit,QCheckBox,QProgressBar,QFileDialog,QMessageBox,QDialog,QTreeWidget,QTreeWidgetItem,QPlainTextEdit)
from engine import atomic_json
from phone_jobs import discover,discover_albums,enable_wifi,create_session,read_json
from media_services import load_catalog,get_thumb,scan_duplicates,quarantine_duplicates,restore_duplicates,verified_copy,convert_videos,PhoneShare,CancelledError,_walk
from collection_service import create_collection_plan,copy_collection
from photo_parallel import export_photos_parallel as export_photos

BLUE='#0867ff'
STYLE="""
QWidget { font-family:"Segoe UI";font-size:13px;color:#142238; }
QMainWindow,QWidget#workspace { background:#f7faff; }
QFrame#sidebar { background:#edf3ff;border-right:1px solid #dce6f5; }
QLabel#brand { font-size:17px;font-weight:700; }
QLabel#heading { font-size:25px;font-weight:700; }
QLabel#subheading { font-size:15px;font-weight:600; }
QLabel#muted { color:#66758c; }
QFrame#header { background:#fcfdff;border-bottom:1px solid #e2eaf7; }
QFrame#card { background:#fcfdff;border:1px solid #e0e9f8;border-radius:14px; }
QFrame#tile { background:white;border:1px solid #dbe5f4;border-radius:10px; }
QFrame#tile[selected="true"] { background:#e8f1ff;border:2px solid #0867ff; }
QPushButton { background:#edf3ff;color:#075fef;border:1px solid #dce6f8;border-radius:8px;padding:9px 13px;font-weight:600;min-height:18px; }
QPushButton:hover { background:#dceaff;border-color:#b5d0ff; }
QPushButton:pressed { background:#c7ddff; }
QPushButton:disabled { color:#94a2b7;background:#eef2f7;border-color:#e4eaf3; }
QPushButton#primary { color:white;background:#0867ff;border-color:#0867ff; }
QPushButton#primary:hover { background:#0058df; }
QPushButton#primary:disabled { background:#a5c7fb;border-color:#a5c7fb; }
QPushButton#nav { text-align:left;border:0;border-radius:9px;padding:13px 14px;color:#24344d;background:transparent;font-weight:500; }
QPushButton#nav:checked { background:#d1e1ff;color:#05296d;font-weight:700; }
QPushButton#nav:hover { background:#dce8ff; }
QPushButton#link { background:transparent;border:0;font-weight:500; }
QLineEdit,QComboBox { background:white;border:1px solid #dce5f3;border-radius:7px;padding:7px 9px;min-height:18px; }
QComboBox::drop-down { border:0;width:22px; }
QComboBox QAbstractItemView { background:white;selection-background-color:#d7e7ff;color:#142238; }
QCheckBox { spacing:7px; }
QCheckBox::indicator { width:16px;height:16px;border:1px solid #9aabc5;border-radius:4px;background:white; }
QCheckBox::indicator:checked { background:#0867ff;border:1px solid #0867ff; }
QProgressBar { background:#dce6f6;border:0;border-radius:7px;text-align:center;min-height:13px;max-height:13px; }
QProgressBar::chunk { background:#0867ff;border-radius:7px; }
QScrollArea { border:0;background:transparent; }
QWidget#gallerybody { background:#f7faff; }
QScrollBar:vertical { background:transparent;width:9px;margin:2px; }
QScrollBar::handle:vertical { background:#cbd9ee;border-radius:4px;min-height:32px; }
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical { height:0; }
QTreeWidget { background:white;border:1px solid #e0e8f6;border-radius:9px;alternate-background-color:#f5f8ff; }
QHeaderView::section { background:#edf3ff;padding:9px;border:0;font-weight:600; }
QPlainTextEdit { background:#f4f7fc;border:1px solid #e0e8f5;border-radius:8px;padding:8px; }
QToolTip { background:white;color:#142238;border:1px solid #bcd0ef;padding:6px; }
"""
PATHS={
'home':'M3 11 12 3l9 8 M6 10v11h5v-7h4v7h4V10',
'photo':'M4 4h16v16H4z M4 16l5-5 4 4 3-3 4 4 M15 8h.1',
'video':'M3 6h12v12H3z M15 10l6-4v12l-6-4 M7 9l4 3-4 3z',
'album':'M3 5h7l2 3h9v13H3z',
'transfer':'M3 7h17l-4-4 M21 17H4l4 4 M20 7l-4 4 M4 17l4-4',
'sync':'M20 8a8 8 0 0 0-13-4L3 8 M3 3v5h5 M4 16a8 8 0 0 0 13 4l4-4 M21 21v-5h-5',
'phone':'M7 2h10v20H7z M10 5h4 M11 19h2',
'folder':'M3 5h7l2 3h9v12H3z',
'bolt':'M13 2 4 14h7l-1 8 10-13h-7z',
'cloud':'M6 18a5 5 0 1 1 1-10 6 6 0 0 1 12 2 4 4 0 0 1-1 8z',
'duplicates':'M3 3h12v12H3z M9 9h12v12H9z',
'upload':'M12 16V2 M7 7l5-5 5 5 M4 12v9h16v-9',
'settings':'M9 3h6l1 4 4 1 2 5-3 3v5h-6l-3-3-4 1-3-5 2-3-1-5z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
'wifi':'M2 8a16 16 0 0 1 20 0 M5 12a11 11 0 0 1 14 0 M8 16a6 6 0 0 1 8 0 M12 20h.1',
'grid':'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
'list':'M8 5h13 M8 12h13 M8 19h13 M3 5h.1 M3 12h.1 M3 19h.1',
'pc':'M3 4h18v13H3z M9 21h6 M12 17v4',
'info':'M12 8h.1 M12 11v6 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0'}
def icon(name,color=BLUE,size=24):
    svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24"><path d="{PATHS.get(name,PATHS["photo"])}" fill="none" stroke="{color}" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/></svg>'
    pix=QPixmap(size,size);pix.fill(Qt.GlobalColor.transparent);p=QPainter(pix);QSvgRenderer(svg.encode()).render(p);p.end();return QIcon(pix)
def label(text,kind='',wrap=False):
    w=QLabel(text);w.setObjectName(kind);w.setWordWrap(wrap);return w
def button(text,callback=None,kind='',glyph=None):
    w=QPushButton(text);w.setObjectName(kind)
    if glyph:w.setIcon(icon(glyph,'white' if kind=='primary' else BLUE,22));w.setIconSize(QSize(22,22))
    if callback:w.clicked.connect(callback)
    return w
def human(n):
    locale=QLocale(current_language().replace('-','_'));locale.setNumberOptions(QLocale.NumberOption.OmitGroupSeparator)
    if n>=1e9:return tf('{0} ГБ', locale.toString(n/1e9,'f',2))
    if n>=1e6:return tf('{0} МБ', locale.toString(n/1e6,'f',1))
    return tf('{0} КБ', locale.toString(n/1e3,'f',0))
def clear(layout):
    while layout.count():
        item=layout.takeAt(0)
        if item.widget():item.widget().deleteLater()
        elif item.layout():clear(item.layout())
def photo_export_inputs(root):
    root=Path(root).resolve()
    manifest=root/'_program'/'collection-manifest.json'
    if manifest.exists():
        if read_json(manifest,{}).get('status')!='complete':raise ValueError(tr('Сначала дождитесь завершения объединения медиатеки.'))
        items=load_catalog(root)
    else:
        items=load_catalog(root)
        if not items:
            items=[]
            for path in _walk(root):
                if '_metadata' in path.relative_to(root).parts:continue
                if path.name.startswith('._'):
                    with path.open('rb') as stream:
                        if stream.read(4)==bytes.fromhex('00051607'):continue
                items.append(str(path))
    if not items:raise ValueError(tr('В исходной папке не найдены фото и видео.'))
    return items
class Signals(QObject):
    done=Signal(object);error=Signal(str);progress=Signal(str);detail=Signal(object)
class Task(QRunnable):
    def __init__(self,fn):super().__init__();self.fn=fn;self.signals=Signals()
    def run(self):
        def progress(message):self.signals.progress.emit(str(message))
        progress.detail=self.signals.detail.emit
        try:self.signals.done.emit(self.fn(progress))
        except Exception as err:self.signals.error.emit(str(err))
def remaining_text(seconds):
    if seconds is None:return tr('Осталось: рассчитывается…')
    seconds=max(0,int(seconds))
    if seconds<60:return tf('Осталось: ~{0} сек', f'{seconds}')
    if seconds<3600:return tf('Осталось: ~{0} мин', f'{max(1, round(seconds / 60))}')
    return tf('Осталось: ~{0} ч {1} мин', f'{seconds // 3600}', f'{seconds % 3600 // 60}')
class OperationMeter(QFrame):
    """Visible progress for hashing, verified copying and duplicate relocation."""
    def __init__(self,parent=None):
        super().__init__(parent);self.setObjectName('card')
        layout=QVBoxLayout(self);layout.setContentsMargins(12,10,12,10);layout.setSpacing(6)
        self.phase=label(tr('Готово к проверке'),'subheading',True);layout.addWidget(self.phase)
        self.bar=QProgressBar();self.bar.setRange(0,1000);self.bar.setValue(0);self.bar.setTextVisible(False);layout.addWidget(self.bar)
        self.counter=label(tr('Этап, файлы и объём появятся после запуска.'),'muted',True);layout.addWidget(self.counter)
        self.timing=label(tr('Время ожидания появится после начала обработки.'),'muted',True);layout.addWidget(self.timing)
        self.latest=None
    def update_progress(self,event):
        self.latest=event;percent=event.get('percent')
        if percent is None:self.bar.setRange(0,0)
        else:self.bar.setRange(0,1000);self.bar.setValue(max(0,min(1000,round(percent*10))))
        self.phase.setText(event.get('stage') or event.get('message',tr('Обработка…')))
        done=event.get('files_done',0);total=event.get('files_total')
        counter=tf('Файлов: {0}', f'{done}') if total is None else tf('Файлов: {0} из {1}', f'{done}', f'{total}')
        if event.get('bytes_total') is not None:counter+=tf(' · Обработано: {0} из {1}', f"{human(event.get('bytes_done', 0))}", f"{human(event['bytes_total'])}")
        if percent is not None:counter=f'{percent:.1f}% · '+counter
        self.counter.setText(counter)
        speed=event.get('speed_bytes_per_second',0) or 0
        timing=(tf('Скорость обработки: {0}/с · ', f'{human(speed)}') if speed else '')+remaining_text(event.get('eta_seconds'))
        self.timing.setText(timing)
    def completed(self,message):
        self.bar.setRange(0,1000);self.bar.setValue(1000);self.phase.setText(message);self.timing.setText(tr('Завершено'))
class Hero(QWidget):
    def __init__(self,small=False):super().__init__();self.setMinimumHeight(145 if small else 200);self.small=small
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing);p.translate(self.width()/2-220,10);p.scale(1,0.82 if self.small else 1)
        grad=QLinearGradient(0,0,440,160);grad.setColorAt(0,QColor('#dbe8ff'));grad.setColorAt(1,QColor('#9bbfff'))
        p.setPen(QPen(QColor('#183f82'),3));p.setBrush(grad);p.drawRoundedRect(35,9,75,153,14,14)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor('#183f82'));p.drawRoundedRect(56,9,34,8,4,4)
        p.setPen(QPen(QColor('#356abb'),3));p.drawLine(62,144,83,144)
        p.setFont(QFont('Segoe UI',11,QFont.Weight.DemiBold));p.setPen(QColor('#255ba6'));p.drawText(49,90,'iPhone')
        p.setPen(QPen(QColor('#173e80'),3));p.setBrush(grad);p.drawRoundedRect(275,30,140,98,5,5)
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor('#3675d3'));p.drawRoundedRect(260,132,171,8,3,3)
        p.setBrush(QColor('white'));p.drawRect(329,60,20,20);p.drawRect(352,60,20,20);p.drawRect(329,83,20,20);p.drawRect(352,83,20,20)
        p.setPen(QPen(QColor(BLUE),3))
        for x in (158,179,200):p.drawLine(x,74,x+10,84);p.drawLine(x+10,84,x,94)
        p.end()
class Tile(QFrame):
    changed=Signal(str,bool);opened=Signal(dict)
    def __init__(self,item,checked):
        super().__init__();self.item=item;self.setObjectName('tile');self.setProperty('selected',checked);self.setFixedSize(142,155);self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        box=QVBoxLayout(self);box.setContentsMargins(6,5,6,7);box.setSpacing(3)
        top=QHBoxLayout();self.check=QCheckBox();self.check.setChecked(checked);self.check.setAccessibleName(tr('Выбрать ')+item['name']);self.check.toggled.connect(self.toggle);top.addWidget(self.check);top.addStretch();top.addWidget(label(tr('ВИДЕО') if item['kind']=='video' else item.get('date','')[:10],'muted'));box.addLayout(top)
        self.image=QLabel();self.image.setFixedSize(128,88);self.image.setAlignment(Qt.AlignmentFlag.AlignCenter);self.image.setPixmap(icon('video' if item['kind']=='video' else 'photo','#a8bfdf',46).pixmap(46,46));box.addWidget(self.image)
        name=label(item['name']);name.setStyleSheet('font-size:11px;');box.addWidget(name);self.setToolTip(tf('{0}\n{1} · {2}\nДвойной щелчок — открыть', f"{item['name']}", f"{item.get('date', '')}", f"{human(item['size'])}"))
    def toggle(self,on):self.setProperty('selected',on);self.style().unpolish(self);self.style().polish(self);self.changed.emit(self.item['id'],on)
    def mousePressEvent(self,event):self.check.setChecked(not self.check.isChecked())
    def mouseDoubleClickEvent(self,event):self.opened.emit(self.item)
    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Space:self.check.toggle()
        elif event.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter):self.opened.emit(self.item)
        else:super().keyPressEvent(event)
    def set_image(self,path):
        pix=QPixmap(path)
        if not pix.isNull():
            pix=pix.scaled(128,88,Qt.AspectRatioMode.KeepAspectRatioByExpanding,Qt.TransformationMode.SmoothTransformation)
            self.image.setPixmap(pix.copy((pix.width()-128)//2,(pix.height()-88)//2,128,88))
class Window(QMainWindow):
    def __init__(self,args):
        super().__init__();self.args=args;self.root=Path(args.destination).resolve();self.root.mkdir(parents=True,exist_ok=True);self.data=self.root/'_program';self.data.mkdir(exist_ok=True)
        self.config_path=self.data/'desktop-settings.json';self.config=read_json(self.config_path,{}) or {}
        if self.config.get('destination') and Path(self.config['destination']).is_dir():
            self.root=Path(self.config['destination']).resolve();self.data=self.root/'_program';self.data.mkdir(exist_ok=True);self.config_path=self.data/'desktop-settings.json';self.config.update(read_json(self.config_path,{}) or {})
        self.pool=QThreadPool(self);self.pool.setMaxThreadCount(3);self.thumbs=QThreadPool(self);self.thumbs.setMaxThreadCount(2);self.tasks=[];self.catalog=[];self.device=None;self.phone_items=[];self.selected=set();self.page_name=tr('Главная');self.filter_month='';self.limit=72;self.busy=False;self.child=None;self.active=False;self.session=None;self.last_status=None;self.cancel=threading.Event();self.share=None;self.last_probe=0;self.last_auto=0;self.auto_seen=set();self.job_started=0;self.samples=[];self.shutdown_token=False;self.detail_target=None
        obsolete=[key for key in self.config if key.startswith('private_')]
        if obsolete:
            for key in obsolete:self.config.pop(key)
            atomic_json(self.config_path,self.config)
        self.setWindowTitle('iPhone Transfer');self.setWindowIcon(icon('phone'));self.resize(1120,780);self.setMinimumSize(940,680)
        base=QWidget();base.setObjectName('workspace');self.setCentralWidget(base);main=QHBoxLayout(base);main.setContentsMargins(0,0,0,0);main.setSpacing(0)
        side=QFrame();side.setObjectName('sidebar');side.setFixedWidth(200);nav=QVBoxLayout(side);nav.setContentsMargins(12,20,12,16);nav.setSpacing(8)
        brand=QHBoxLayout();ph=QLabel();ph.setPixmap(icon('phone',BLUE,28).pixmap(28,28));brand.addWidget(ph);brand.addWidget(label('iPhone Transfer','brand'));nav.addLayout(brand);nav.addSpacing(22);self.nav={}
        for text,glyph in [(tr('Главная'),'home'),(tr('Фото'),'photo'),(tr('Видео'),'video'),(tr('Альбомы'),'album'),(tr('Перенос'),'transfer'),(tr('Инструменты'),'sync')]:
            b=button(text,lambda checked=False,t=text:self.navigate(t),'nav',glyph);b.setCheckable(True);self.nav[text]=b;nav.addWidget(b)
        nav.addStretch();nav.addWidget(label(tr('Оригиналы сохраняются.\nС проверкой каждой копии.'),'muted',True));nav.addSpacing(12);self.disk_label=label('','muted',True);nav.addWidget(self.disk_label);main.addWidget(side)
        right=QVBoxLayout();right.setSpacing(0);right.setContentsMargins(0,0,0,0);main.addLayout(right,1)
        header=QFrame();header.setObjectName('header');h=QHBoxLayout(header);h.setContentsMargins(24,16,24,16);ph=QLabel();ph.setPixmap(icon('phone','#142238',31).pixmap(31,31));h.addWidget(ph);info=QVBoxLayout();self.device_title=label('iPhone','subheading');self.device_status=label(tr('Не подключён · архив доступен'),'muted');info.addWidget(self.device_title);info.addWidget(self.device_status);h.addLayout(info);h.addStretch();storage=QVBoxLayout();self.storage_label=label(tr('Память устройства'),'muted');self.storage=QProgressBar();self.storage.setFixedWidth(205);self.storage.setTextVisible(False);self.storage.setValue(0);storage.addWidget(self.storage_label);storage.addWidget(self.storage);h.addLayout(storage);h.addWidget(button('',self.show_device_info,'link','info'));right.addWidget(header)
        self.stack=QStackedWidget();right.addWidget(self.stack,1);self.home=self.build_home();self.stack.addWidget(self.home);self.gallery=self.build_gallery();self.stack.addWidget(self.gallery);self.albums=self.build_albums();self.stack.addWidget(self.albums);self.transfer=self.build_transfer();self.stack.addWidget(self.transfer);self.tools=self.build_tools();self.stack.addWidget(self.tools)
        self.language_combo=QComboBox();self.language_combo.setObjectName('interfaceLanguage');self.language_combo.setAccessibleName('Language');self.language_combo.setFixedWidth(175);self.language_combo.setMaxVisibleItems(18)
        self.language_combo.addItem(tr('Автоматически — язык Windows'),'auto')
        for item in sorted(languages(),key=lambda item:item['name'].casefold()):self.language_combo.addItem(item['name'],item['code'])
        index=self.language_combo.findData(self.config.get('language','auto'));self.language_combo.setCurrentIndex(max(0,index));self.language_combo.currentIndexChanged.connect(self.change_language)
        h.insertWidget(h.count()-1,self.language_combo)
        self.toast=label(tr('Готово к работе'),'muted');self.toast.setStyleSheet('padding:9px 24px;border-top:1px solid #e3eaf5;font-size:12px;');right.addWidget(self.toast)
        self.timer=QTimer(self);self.timer.timeout.connect(self.poll);self.timer.start(600);self.navigate(tr('Главная'));self.load_archive()
        QTimer.singleShot(900,lambda:self.probe(automatic=True))
        if args.screenshot_dir:
            self.capture_dir=Path(args.screenshot_dir);self.capture_dir.mkdir(parents=True,exist_ok=True);QTimer.singleShot(7000,self.capture_screens)
    def progress_text(self,text):self.toast.setText(text);self.transfer_message.setText(text)
    def error(self,text):self.toast.setText(tr('Не удалось: ')+text);self.transfer_message.setText(text);QMessageBox.warning(self,'iPhone Transfer',text)
    def save_config(self):atomic_json(self.config_path,self.config)
    def change_language(self,index):
        self.config['language']=self.language_combo.itemData(index);self.save_config()
        QMessageBox.information(self,tr('Язык интерфейса'),tr('Язык изменится после перезапуска программы. Текущие операции продолжатся.'))
    def build_home(self):
        page=QWidget();v=QVBoxLayout(page);v.setContentsMargins(35,18,35,25);v.addStretch();v.addWidget(Hero());title=label(tr('Перенос фото и видео\nс iPhone на Windows'),'heading');title.setAlignment(Qt.AlignmentFlag.AlignCenter);v.addWidget(title);sub=label(tr('Подключите iPhone или откройте сохранённый архив'),'muted');sub.setAlignment(Qt.AlignmentFlag.AlignCenter);v.addWidget(sub);v.addSpacing(20);grid=QHBoxLayout()
        for title,glyph,action in [(tr('Фото и видео'),'photo',lambda:self.navigate(tr('Фото'))),(tr('Оригинальное\nкачество'),'sync',self.open_settings),(tr('Выбор\nальбомов'),'folder',lambda:self.navigate(tr('Альбомы'))),(tr('Проверенный\nперенос'),'bolt',lambda:self.navigate(tr('Перенос')))]:
            card=QFrame();card.setObjectName('card');c=QVBoxLayout(card);c.setContentsMargins(8,15,8,12);im=QLabel();im.setAlignment(Qt.AlignmentFlag.AlignCenter);im.setPixmap(icon(glyph,BLUE,31).pixmap(31,31));c.addWidget(im);c.addWidget(button(title,action,'link'));grid.addWidget(card)
        v.addLayout(grid);v.addSpacing(20);b=button(tr('Подключить iPhone'),self.probe,'primary','phone');b.setMinimumWidth(335);v.addWidget(b,0,Qt.AlignmentFlag.AlignHCenter);v.addWidget(button(tr('Или подключиться по Wi-Fi'),self.wifi_dialog,'link','wifi'),0,Qt.AlignmentFlag.AlignHCenter);v.addStretch();return page
    def build_gallery(self):
        page=QWidget();v=QVBoxLayout(page);v.setContentsMargins(22,20,22,15);v.setSpacing(12);line=QHBoxLayout();self.gallery_title=label(tr('Фото'),'heading');line.addWidget(self.gallery_title);line.addStretch();self.source=QComboBox();self.source.addItems([tr('Архив на ПК'),'iPhone']);self.source.currentIndexChanged.connect(self.source_changed);line.addWidget(self.source);line.addWidget(button(tr('Обновить'),self.refresh_source,'','sync'));v.addLayout(line)
        tools=QHBoxLayout();tools.addWidget(button(tr('Выбрать все'),lambda:self.select_visible(True),'link'));tools.addWidget(button(tr('Снять выбор'),lambda:self.select_visible(False),'link'));tools.addStretch();self.search=QLineEdit();self.search.setPlaceholderText(tr('Поиск по имени'));self.search.setMaximumWidth(150);self.search.textChanged.connect(self.render_gallery);tools.addWidget(self.search);self.sort=QComboBox();self.sort.addItems([tr('Сначала новые'),tr('Сначала старые'),tr('По имени'),tr('По размеру')]);self.sort.currentIndexChanged.connect(self.render_gallery);tools.addWidget(self.sort);tools.addWidget(button('',lambda:self.switch_view(False),'','grid'));tools.addWidget(button('',lambda:self.switch_view(True),'','list'));v.addLayout(tools)
        self.gallery_info=label(tr('Загрузка архива…'),'muted');v.addWidget(self.gallery_info);self.gallery_views=QStackedWidget();self.scroll=QScrollArea();self.scroll.setWidgetResizable(True);self.grid_body=QWidget();self.grid_body.setObjectName('gallerybody');self.grid_layout=QVBoxLayout(self.grid_body);self.grid_layout.setContentsMargins(0,0,5,0);self.scroll.setWidget(self.grid_body);self.gallery_views.addWidget(self.scroll)
        self.table=QTreeWidget();self.table.setHeaderLabels([tr('Имя'),tr('Дата'),tr('Размер')]);self.table.setAlternatingRowColors(True);self.table.setRootIsDecorated(False);self.table.itemChanged.connect(self.table_changed);self.table.itemDoubleClicked.connect(lambda item,col:self.open_item(item.data(0,Qt.ItemDataRole.UserRole)));self.gallery_views.addWidget(self.table);v.addWidget(self.gallery_views,1)
        bottom=QHBoxLayout();self.selection_label=label(tr('Выбрано: 0 файлов'),'muted');bottom.addWidget(self.selection_label);bottom.addStretch();bottom.addWidget(button(tr('На iPhone'),self.share_selected,'','upload'));self.import_button=button(tr('Скопировать на ПК'),self.copy_selected,'primary','pc');bottom.addWidget(self.import_button);v.addLayout(bottom);return page
    def build_albums(self):
        page=QWidget();v=QVBoxLayout(page);v.setContentsMargins(28,25,28,20);line=QHBoxLayout();line.addWidget(label(tr('Альбомы'),'heading'));line.addStretch();line.addWidget(button(tr('Архив по месяцам'),self.render_albums));line.addWidget(button(tr('Альбомы iPhone'),self.load_phone_albums,'','phone'));v.addLayout(line);v.addWidget(label(tr('Откройте месяц архива или выберите настоящий альбом подключённого iPhone.'),'muted',True));s=QScrollArea();s.setWidgetResizable(True);body=QWidget();self.album_layout=QGridLayout(body);self.album_layout.setAlignment(Qt.AlignmentFlag.AlignTop);s.setWidget(body);v.addWidget(s);return page
    def build_transfer(self):
        page=QWidget();v=QVBoxLayout(page);v.setContentsMargins(36,24,36,24);self.transfer_title=label(tr('Перенос файлов на ПК'),'heading');self.transfer_title.setAlignment(Qt.AlignmentFlag.AlignCenter);v.addWidget(self.transfer_title);self.transfer_message=label(tr('Выберите файлы на iPhone или скопируйте всю медиатеку.'),'muted',True);self.transfer_message.setAlignment(Qt.AlignmentFlag.AlignCenter);v.addWidget(self.transfer_message);v.addStretch();v.addWidget(Hero(True));v.addSpacing(20);self.bar=QProgressBar();self.bar.setRange(0,1000);self.bar.setTextVisible(False);v.addWidget(self.bar);self.progress_label=label(tr('Готово к работе'),'subheading');v.addWidget(self.progress_label);self.speed_label=label(tr('Оригиналы на телефоне сохраняются.'),'muted');v.addWidget(self.speed_label);v.addStretch();self.open_after=QCheckBox(tr('После завершения открыть папку с файлами'));self.open_after.setChecked(self.config.get('open_after',True));v.addWidget(self.open_after);self.shutdown_after=QCheckBox(tr('Выключить компьютер после успешного переноса'));self.shutdown_after.setToolTip(tr('Только после успешного копирования. Перед выключением — 60 секунд на отмену.'));v.addWidget(self.shutdown_after)
        row=QHBoxLayout();row.addWidget(button(tr('Скопировать всё с iPhone'),self.copy_all,'primary','phone'));row.addWidget(button(tr('Продолжить'),self.resume,'','sync'));row.addStretch();row.addWidget(button(tr('Пауза / отмена'),self.pause));v.addLayout(row);self.history_label=label('','muted',True);v.addWidget(self.history_label);return page
    def tool_card(self,title,text,glyph,action_text,action,extra=None):
        card=QFrame();card.setObjectName('card');v=QVBoxLayout(card);v.setContentsMargins(17,18,17,16);im=QLabel();im.setPixmap(icon(glyph,BLUE,34).pixmap(34,34));v.addWidget(im);v.addSpacing(8);v.addWidget(label(title,'subheading',True));v.addWidget(label(text,'muted',True));v.addStretch()
        if extra:v.addWidget(extra)
        if action_text:v.addWidget(button(action_text,action))
        card.setMinimumHeight(max(220,v.sizeHint().height()));return card
    def build_tools(self):
        page=QWidget();v=QVBoxLayout(page);v.setContentsMargins(24,25,24,20);top=QHBoxLayout();top.addWidget(label(tr('Дополнительные функции'),'heading'));top.addStretch();top.addWidget(button(tr('Собрать медиатеку'),self.collection_dialog,'','folder'));v.addLayout(top);v.addSpacing(14);grid=QGridLayout();grid.setSpacing(14)
        actions=QHBoxLayout();actions.addWidget(button(tr('Экспорт фото → JPEG / PNG'),self.photo_export_dialog,'','photo'));actions.addStretch();v.addLayout(actions)
        self.auto=QCheckBox(tr('Автоперенос включён'));self.auto.setChecked(self.config.get('auto',False));self.auto.toggled.connect(self.toggle_auto)
        grid.addWidget(self.tool_card(tr('Автоперенос'),tr('Копировать новые фото и видео при подключении. Пока программа открыта.'),'sync',None,None,self.auto),0,0)
        grid.addWidget(self.tool_card(tr('Резервная копия медиа'),tr('Проверенная копия архива в другую папку или на диск.'),'cloud',tr('Создать'),self.backup),0,1)
        grid.addWidget(self.tool_card(tr('Поиск дубликатов'),tr('Найти точные совпадения в архиве и других папках.'),'duplicates',tr('Найти'),self.duplicates),0,2)
        grid.addWidget(self.tool_card(tr('Конвертация видео'),tr('Создать совместимые MP4 (H.264). Оригиналы сохраняются.'),'upload',tr('Выбрать видео'),self.convert),1,0)
        grid.addWidget(self.tool_card(tr('Папка сохранения'),str(self.root),'folder',tr('Изменить'),self.choose_destination),1,1)
        checks=QWidget();cv=QVBoxLayout(checks);cv.setContentsMargins(0,0,0,0)
        for text in (tr('Дата съёмки'),tr('Геоданные и метаданные'),tr('Оригинальное качество')):
            c=QCheckBox(text);c.setChecked(True);c.setEnabled(False);cv.addWidget(c)
        grid.addWidget(self.tool_card(tr('Настройки'),tr('Оригиналы копируются без преобразования.'),'settings',tr('Открыть'),self.open_settings,checks),1,2);v.addLayout(grid);v.addStretch()
        page.setMinimumHeight(v.minimumSize().height())
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.Shape.NoFrame);scroll.setWidget(page);return scroll
    def navigate(self,name):
        self.page_name=name
        for text,b in self.nav.items():b.setChecked(text==name)
        self.stack.setCurrentWidget({tr('Главная'):self.home,tr('Фото'):self.gallery,tr('Видео'):self.gallery,tr('Альбомы'):self.albums,tr('Перенос'):self.transfer,tr('Инструменты'):self.tools}[name])
        if name in (tr('Фото'),tr('Видео')):self.gallery_title.setText(name);self.limit=72;self.render_gallery()
        if name==tr('Альбомы'):self.render_albums()
    def job(self,fn,done,description=''):
        if self.busy or self.active:
            QMessageBox.information(self,tr('Операция выполняется'),tr('Сначала завершите или остановите текущую операцию.'));return
        self.latest_detail=None
        if self.detail_target:self.progress_detail(dict(stage=tr('Подготовка операции'),files_done=0,files_total=None,bytes_done=0,bytes_total=None,eta_seconds=None,percent=None))
        self.busy=True;self.cancel.clear();self.toast.setText(description);t=Task(fn);self.tasks.append(t);t.signals.progress.connect(self.progress_text);t.signals.detail.connect(self.progress_detail)
        def finish(result):
            self.busy=False
            try:done(result)
            except Exception as err:self.error(str(err))
            if t in self.tasks:self.tasks.remove(t)
        def failed(message):
            self.busy=False;self.bar.setRange(0,1000)
            if self.detail_target:
                event=dict(getattr(self,'latest_detail',{}) or {})
                event.update(stage=tr('Операция остановлена') if self.cancel.is_set() else tr('Операция не завершена'),eta_seconds=None,speed_bytes_per_second=0,percent=min(99,event.get('percent') or 0))
                self.progress_detail(event)
            self.error(message)
            if t in self.tasks:self.tasks.remove(t)
        t.signals.done.connect(finish);t.signals.error.connect(failed);self.pool.start(t)
    def progress_detail(self,event):
        self.latest_detail=event
        if self.detail_target:
            try:self.detail_target(event)
            except RuntimeError:self.detail_target=None
        percent=event.get('percent')
        if percent is None:self.bar.setRange(0,0)
        else:self.bar.setRange(0,1000);self.bar.setValue(max(0,min(1000,round(percent*10))))
        total=event.get('files_total');done=event.get('files_done',0)
        self.progress_label.setText(tf('Обработано файлов: {0}', f'{done}') if total is None else tf('Обработано файлов: {0} из {1}', f'{done}', f'{total}'))
        self.speed_label.setText(remaining_text(event.get('eta_seconds')))
    def load_archive(self):
        self.job(lambda p:load_catalog(self.root),self.archive_loaded,tr('Читаю сохранённую медиатеку…'))
    def archive_loaded(self,items):
        self.catalog=items;self.toast.setText(tf('В архиве {0} фото и видео · {1}', f'{len(items):,}', f"{human(sum((i['size'] for i in items)))}").replace(',',' '));self.render_gallery();self.render_albums()
        try:self.disk_label.setText(tr('Папка сохранения\n')+str(self.root)+tr('\n\nСвободно ')+human(shutil.disk_usage(self.root).free))
        except OSError:pass
        if self.last_probe==0:QTimer.singleShot(50,lambda:self.probe(automatic=True))
    def source_changed(self):self.selected.clear();self.filter_month='';self.limit=72;self.render_gallery()
    def current_items(self):return self.phone_items if self.source.currentIndex()==1 else self.catalog
    def visible_items(self):
        items=self.current_items();kind='video' if self.page_name==tr('Видео') else 'photo';query=self.search.text().casefold().strip()
        items=[i for i in items if i['kind']==kind and (not query or query in i['name'].casefold()) and (not self.filter_month or i.get('album')==self.filter_month)]
        sort=self.sort.currentIndex();return sorted(items,key=(lambda i:i['name'].casefold()) if sort==2 else (lambda i:i['size']) if sort==3 else lambda i:i.get('date',''),reverse=sort in (0,3))
    def render_gallery(self,*args):
        if not hasattr(self,'grid_layout'):return
        items=self.visible_items();self.gallery_info.setText(tf('{0} файлов · {1}', f'{len(items):,}', f"{human(sum((i['size'] for i in items)))}")+(' · '+self.filter_month if self.filter_month else ''))
        clear(self.grid_layout);self.table.blockSignals(True);self.table.clear();cols=max(3,(self.gallery.width()-55)//154);previous='';grid=None;column=0;self.tiles=[]
        # Cancel queued old previews when changing a gallery filter.
        self.thumbs.clear()
        for item in items[:self.limit]:
            date=item.get('date','')[:10] or tr('Без даты')
            if date!=previous:
                self.grid_layout.addWidget(label(date+'  ·  '+item.get('album',''),'subheading'));grid=QGridLayout();grid.setHorizontalSpacing(10);grid.setVerticalSpacing(10);grid.setAlignment(Qt.AlignmentFlag.AlignLeft);self.grid_layout.addLayout(grid);column=0;previous=date
            tile=Tile(item,item['id'] in self.selected);tile.changed.connect(self.change_selection);tile.opened.connect(self.open_item);grid.addWidget(tile,column//cols,column%cols);column+=1;self.tiles.append(tile)
            path=item.get('path')
            if path and Path(path).is_file():
                t=Task(lambda progress,p=path:get_thumb(p,self.data/'_thumbnails'));self.tasks.append(t)
                def thumb_done(result,widget=tile,task=t):
                    try:widget.set_image(str(result))
                    except RuntimeError:pass
                    if task in self.tasks:self.tasks.remove(task)
                t.signals.done.connect(thumb_done);t.signals.error.connect(lambda error,task=t:self.tasks.remove(task) if task in self.tasks else None);self.thumbs.start(t)
        for item in items:
            entry=QTreeWidgetItem([item['name'],item.get('date','')[:10],human(item['size'])]);entry.setData(0,Qt.ItemDataRole.UserRole,item);entry.setCheckState(0,Qt.CheckState.Checked if item['id'] in self.selected else Qt.CheckState.Unchecked);self.table.addTopLevelItem(entry)
        if len(items)>self.limit:self.grid_layout.addWidget(button(tf('Показать ещё ({0})', f'{len(items) - self.limit}'),self.show_more))
        if not items:self.grid_layout.addWidget(label(tr('Файлов нет. Подключите iPhone или выберите другую папку.'),'muted',True))
        self.grid_layout.addStretch();self.table.blockSignals(False);self.table.setColumnWidth(0,340);self.table.setColumnWidth(1,145);self.update_selection()
    def show_more(self):self.limit+=72;self.render_gallery()
    def switch_view(self,table):self.render_gallery();self.gallery_views.setCurrentIndex(1 if table else 0)
    def change_selection(self,key,on):
        if on:self.selected.add(key)
        else:self.selected.discard(key)
        self.update_selection()
    def table_changed(self,item,column):self.change_selection(item.data(0,Qt.ItemDataRole.UserRole)['id'],item.checkState(0)==Qt.CheckState.Checked)
    def update_selection(self):
        items=[i for i in self.current_items() if i['id'] in self.selected];self.selection_label.setText(tf('Выбрано: {0} файлов ({1})', f'{len(items)}', f"{human(sum((i['size'] for i in items)))}"));self.import_button.setText(tr('Скопировать на ПК') if self.source.currentIndex()==1 else tr('Скопировать выбранное'))
    def select_visible(self,on):
        keys={i['id'] for i in self.visible_items()}
        if on:self.selected.update(keys)
        else:self.selected.difference_update(keys)
        self.render_gallery()
    def open_item(self,item):
        if item.get('path') and Path(item['path']).exists():os.startfile(item['path'])
        else:QMessageBox.information(self,tr('Просмотр'),tr('Сначала скопируйте этот файл на ПК. Оригинал на iPhone сохраняется.'))
    def render_albums(self):
        clear(self.album_layout);groups={}
        for item in self.catalog:groups.setdefault(item.get('album') or tr('Без даты'),[]).append(item)
        for idx,(month,items) in enumerate(sorted(groups.items(),reverse=True)):
            self.album_layout.addWidget(self.tool_card(month,tf('{0} файлов · {1}', f'{len(items)}', f"{human(sum((i['size'] for i in items)))}"),'album',tr('Открыть'),lambda checked=False,m=month:self.open_album(m)),idx//3,idx%3)
    def open_album(self,month):
        self.source.setCurrentIndex(0);self.filter_month=month;self.navigate(tr('Фото'));self.filter_month=month;self.render_gallery()
    def load_phone_albums(self):
        if not self.device or 'identity' not in self.device:self.probe();return
        def show(albums):
            clear(self.album_layout)
            if not albums:self.album_layout.addWidget(label(tr('Нет непустых пользовательских альбомов.'),'muted'),0,0)
            for index,album in enumerate(albums):
                paths=set(album['paths']);count=sum(item['id'] in paths for item in self.phone_items)
                self.album_layout.addWidget(self.tool_card(album['name'],tf('{0} доступных фото и видео', f'{count}'),'album',tr('Скопировать альбом'),lambda checked=False,ids=paths:self.begin_phone_copy(ids)),index//3,index%3)
        self.job(lambda p:asyncio.run(discover_albums(self.root,self.device['transport'],self.config.get('wifi_host',''),p)),show,tr('Читаю альбомы iPhone…'))
    def refresh_source(self):
        if self.source.currentIndex()==1:self.probe()
        else:self.load_archive()
    def probe(self,checked=False,transport='USB',host='',automatic=False):
        if automatic and getattr(self.args,'no_phone_probe',False):return
        if self.busy or self.active:return
        self.last_probe=time.time()
        def success(result):
            if self.config.get('last_transport')!=result['transport']:
                self.config['last_transport']=result['transport'];self.save_config()
            self.device=result;self.phone_items=result['items'];self.device_title.setText(result['name']);self.device_status.setText(tr('● Подключён · ')+('Wi-Fi' if result['transport']=='Network' else 'USB'));self.device_status.setStyleSheet('color:#178d48;');total=result['total'];self.storage_label.setText(tf('Занято: {0} из {1}', f"{human(total - result['free'])}", f'{human(total)}') if total else tr('iPhone подключён'));self.storage.setValue(int(100*(total-result['free'])/total) if total else 0);self.toast.setText(tf('iPhone подключён · {0} фото и видео', f"{len(result['items'])}"));self.render_gallery()
            if self.auto.isChecked():self.autocopy(result)
        self.busy=True;t=Task(lambda progress:asyncio.run(discover(self.root,transport,host,True,progress)));self.tasks.append(t)
        def failed(message):
            self.busy=False;self.device=None;self.phone_items=[];self.device_status.setText(tr('Не подключён · архив доступен'));self.device_status.setStyleSheet('color:#66758c;');self.storage.setValue(0);self.toast.setText(message)
            if not automatic and not self.args.screenshot_dir:QMessageBox.information(self,tr('Подключение iPhone'),message)
            if t in self.tasks:self.tasks.remove(t)
        def done(result):
            self.busy=False;success(result)
            if t in self.tasks:self.tasks.remove(t)
        t.signals.progress.connect(self.progress_text);t.signals.done.connect(done);t.signals.error.connect(failed);self.pool.start(t)
    def wifi_dialog(self):
        d=QDialog(self);d.setWindowTitle(tr('Подключение по Wi-Fi'));d.setMinimumWidth(480);v=QVBoxLayout(d);v.addWidget(label(tr('iPhone и ПК в одной сети'),'subheading'));v.addWidget(label(tr('Сначала подключите iPhone кабелем и разрешите доверие. Включите доступ по Wi-Fi, затем укажите IP-адрес из настроек сети iPhone.'),'muted',True));host=QLineEdit();host.setPlaceholderText(tr('IP-адрес iPhone, например 192.168.1.25'));host.setText(self.config.get('wifi_host',''));v.addWidget(host)
        def enable():d.accept();self.job(lambda p:asyncio.run(enable_wifi(self.root)),lambda msg:QMessageBox.information(self,'Wi-Fi',msg),tr('Включаю доступ по Wi-Fi…'))
        v.addWidget(button(tr('Включить Wi-Fi через USB'),enable))
        def connect():
            self.config['wifi_host']=host.text().strip();self.save_config();d.accept();self.probe(transport='Network',host=self.config['wifi_host'])
        v.addWidget(button(tr('Подключиться по Wi-Fi'),connect,'primary','wifi'));d.exec()
    def show_device_info(self):QMessageBox.information(self,tr('Устройство'),tf('Архив: {0}\n\n', f'{self.root}')+(tf('{0}\n{1}\nСоединение: {2}', f"{self.device['name']}", f"{self.device['identity']}", f"{self.device['transport']}") if self.device and 'identity' in self.device else tr('iPhone пока не подключён. Подключите кабель и разблокируйте телефон.')))
    def copy_selected(self):
        items=[i for i in self.current_items() if i['id'] in self.selected]
        if not items:QMessageBox.information(self,tr('Выбор файлов'),tr('Сначала отметьте фото или видео.'));return
        if self.source.currentIndex()==1:self.begin_phone_copy([i['id'] for i in items])
        else:
            target=QFileDialog.getExistingDirectory(self,tr('Куда скопировать выбранные файлы?'))
            if target:self.local_job(tr('Копирование выбранных файлов'),lambda p:verified_copy(items,Path(target),p,self.cancel))
    def copy_all(self):
        if not self.device:self.probe();return
        self.begin_phone_copy(None)
    def begin_phone_copy(self,ids):
        if self.busy or self.active:return
        if not self.device:self.probe();return
        try:self.session=create_session(self.root,self.device,ids)
        except Exception as err:self.error(str(err));return
        self.config['last_session']=str(self.session);self.save_config();self.active=True;self.samples=[];self.job_started=time.time();self.last_status=None;self.navigate(tr('Перенос'));self.launch_worker()
    def launch_worker(self):
        command=([sys.executable] if getattr(sys,'frozen',False) else [sys.executable,str(Path(__file__).with_name('app.py'))]);command+=['--worker','--destination',str(self.root),'--limit-gb','0','--session-dir',str(self.session)]
        env=os.environ.copy();env['IPHONE_TRANSPORT']=self.device['transport'] if self.device else 'USB';env['IPHONE_NETWORK_HOST']=self.config.get('wifi_host','')
        self.child=subprocess.Popen(command,env=env,creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);self.launched=time.time();ctypes.windll.kernel32.SetThreadExecutionState(0x80000001);self.transfer_title.setText(tr('Перенос файлов на ПК…'));self.transfer_message.setText(tr('Проверяю выбранные файлы и сохранённые копии…'))
    def resume(self):
        if self.active or self.busy:return
        saved=read_json(self.data/'desktop-last-session.json',{}) or {};path=saved.get('path')
        if not path or not Path(path,'selection.json').exists():QMessageBox.information(self,tr('Продолжение'),tr('Нет незавершённого переноса. Выберите файлы или нажмите «Скопировать всё с iPhone».'));return
        self.session=Path(path);job=read_json(self.session/'job.json',{}) or {};self.device=self.device or dict(transport=job.get('transport','USB'));self.active=True;self.job_started=time.time();self.samples=[];self.last_status=None;self.launch_worker()
    def pause(self):
        self.cancel.set();self.active=False
        if self.child and self.child.poll() is None:self.child.terminate();self.child.wait(timeout=5)
        self.child=None;ctypes.windll.kernel32.SetThreadExecutionState(0x80000000);self.transfer_title.setText(tr('Перенос приостановлен'));self.transfer_message.setText(tr('Проверенные копии сохранены. Можно продолжить с того же места.'));self.toast.setText(tr('Операция остановлена'))
        if self.shutdown_token:subprocess.run(['shutdown','/a'],creationflags=subprocess.CREATE_NO_WINDOW,capture_output=True);self.shutdown_token=False
    def poll(self):
        if self.active and self.session:
            status=read_json(self.session/'status.json',self.last_status);self.last_status=status
            if status and status.get('time',0)>=self.job_started:
                total=(read_json(self.session/'job.json',{}) or {}).get('selected_bytes',1);done=status.get('verified_bytes',0);now=time.time();progress_bytes=done+status.get('current_file_bytes',0);self.bar.setRange(0,1000);self.bar.setValue(min(1000,int(1000*done/max(1,total))));self.progress_label.setText(tf('{0}  ·  {1} файлов · {2} из {3}', f'{done / max(1, total):.0%}', f"{status.get('verified_files', 0)}", f'{human(done)}', f'{human(total)}'));self.transfer_message.setText(status.get('message',''));self.samples.append((now,progress_bytes));self.samples=[s for s in self.samples if now-s[0]<30]
                if len(self.samples)>2:
                    elapsed=now-self.samples[0][0];speed=max(0,(progress_bytes-self.samples[0][1])/max(1,elapsed));left=max(0,total-done)/speed if speed else 0;self.speed_label.setText(tf('Скорость: {0}/с  ·  Осталось: ~{1} мин', f'{human(speed)}', f'{int(left / 60)}') if speed else tr('Проверка копий…'))
            if self.child:
                code=self.child.poll()
                if code==0 and status and status.get('phase')=='complete' and status.get('time',0)>=self.job_started:
                    self.active=False;self.child=None;self.bar.setValue(1000);self.transfer_title.setText(tr('Перенос завершён'));self.transfer_message.setText(tr('Все выбранные файлы скопированы и проверены. Оригиналы сохранены на iPhone.'));self.toast.setText(tr('Копирование завершено'));ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
                    self.finish_options(self.root)
                    self.load_archive()
                elif code is not None:
                    self.child=None;self.retry_at=time.time()+10;self.transfer_message.setText(tr('Ожидание iPhone. Повторное подключение через 10 секунд.'))
                elif time.time()-max(self.launched,(status or {}).get('time',0))>100:self.child.kill();self.child.wait();self.child=None;self.retry_at=time.time()+2
            elif time.time()>=getattr(self,'retry_at',0):self.launch_worker()
        if self.auto.isChecked() and not self.busy and not self.active and time.time()-self.last_probe>45:
            transport=(self.device or {}).get('transport',self.config.get('last_transport','USB'))
            self.probe(transport=transport,host=self.config.get('wifi_host','') if transport=='Network' else '',automatic=True)
    def local_job(self,title,fn):
        if self.active or self.busy:return
        self.navigate(tr('Перенос'));self.transfer_title.setText(title);self.bar.setRange(0,0);self.job_started=time.time();self.progress_label.setText(tr('Выполняется…'));self.speed_label.setText(tr('Исходные файлы сохраняются.'))
        def done(result):
            self.bar.setRange(0,1000);self.bar.setValue(1000);self.transfer_title.setText(tr('Операция завершена'));self.transfer_message.setText(tf('Обработано: {0} файлов · {1}', f"{result.get('files', 0)}", f"{human(result.get('bytes', 0))}"));self.progress_label.setText(tr('100% · Готово'));self.speed_label.setText(tr('Исходные файлы сохранены.'));self.toast.setText(tr('Готово'));self.finish_options(result.get('destination'));self.load_archive()
        def operation(progress):
            try:return fn(progress)
            except CancelledError:return dict(canceled=True,files=0,bytes=0)
        def completed(result):
            self.last_operation_result=result
            if result.get('canceled'):
                self.bar.setRange(0,1000);self.transfer_title.setText(tr('Операция остановлена'));self.transfer_message.setText(tr('Готовые файлы сохранены. Исходные файлы не изменены.'));return
            if result.get('status') in ('partial','failed') or result.get('failed_files',0):
                self.bar.setRange(0,1000);self.bar.setValue(min(990,self.bar.value()));self.transfer_title.setText(tr('Операция завершена с ошибками'))
                self.transfer_message.setText(tf('Готово: {0} файлов. Ошибок: {1}. Оригиналы сохранены. Журнал: {2}', f"{result.get('files', 0)}", f"{result.get('failed_files', 0)}", f"{result.get('journal', result.get('manifest', ''))}"))
                self.progress_label.setText(tr('Проверьте отчёт перед повторным запуском'));self.toast.setText(tr('Часть файлов требует проверки'));return
            done(result)
        self.job(operation,completed,title)
    def finish_options(self,destination=None):
        if self.open_after.isChecked() and destination and Path(destination).is_dir():os.startfile(str(destination))
        if self.shutdown_after.isChecked():
            subprocess.run(['shutdown','/s','/t','60','/c',tr('iPhone Transfer: операция завершена.')],creationflags=subprocess.CREATE_NO_WINDOW,capture_output=True)
            self.shutdown_token=True;self.toast.setText(tr('Выключение через 60 секунд. «Пауза / отмена» отменяет выключение.'))
    def toggle_auto(self,on):self.config['auto']=on;self.save_config();self.toast.setText(tr('Автоперенос: включён, пока программа открыта') if on else tr('Автоперенос выключен'))
    def autocopy(self,device):
        if self.active or time.time()-self.last_auto<45:return
        signature={(o['path'],o['size'],o.get('mtime')) for o in device['objects']};new=signature-self.auto_seen;self.auto_seen=signature;self.last_auto=time.time()
        if new:self.begin_phone_copy([p for p,size,mtime in new])
    def backup(self):
        target=QFileDialog.getExistingDirectory(self,tr('Папка для резервной копии'))
        if target:self.local_job(tr('Резервная копия медиа'),lambda p:verified_copy(self.catalog,Path(target),p,self.cancel))
    def convert(self):
        paths,_=QFileDialog.getOpenFileNames(self,tr('Выберите видео для конвертации'),str(self.root),tr('Видео')+' (*.mov *.mp4 *.m4v)')
        if not paths:return
        target=QFileDialog.getExistingDirectory(self,tr('Куда сохранить MP4?'))
        if target:self.local_job(tr('Конвертация видео в MP4'),lambda p:convert_videos([dict(path=path,name=Path(path).name) for path in paths],Path(target),p,self.cancel))
    def photo_export_dialog(self):
        if self.active or self.busy:return
        d=QDialog(self);d.setWindowTitle(tr('Фото в JPEG или PNG'));d.resize(760,480);v=QVBoxLayout(d)
        v.addWidget(label(tr('Совместимые копии фотографий'),'heading'))
        v.addWidget(label(tr('Оригиналы сохраняются. Готовые JPEG копируются без повторного сжатия; видео не преобразуются.'),'muted',True))
        default=self.root
        source=QLineEdit(str(default if default.exists() else self.root));source.setObjectName('photoExportSource')
        target=QLineEdit(str((default.parent if default.exists() else self.root.parent)/'Фото JPEG'));target.setObjectName('photoExportTarget')
        for title,field in [(tr('Исходная медиатека'),source),(tr('Папка совместимых копий'),target)]:
            v.addWidget(label(title,'subheading'));row=QHBoxLayout();row.addWidget(field)
            def choose(checked=False,field=field):
                selected=QFileDialog.getExistingDirectory(d,tr('Выберите папку'),field.text())
                if selected:field.setText(selected)
            row.addWidget(button(tr('Обзор'),choose));v.addLayout(row)
        format_box=QComboBox();format_box.setObjectName('photoExportFormat');format_box.addItem(tr('JPEG · высокое качество, широкая совместимость'),'jpeg');format_box.addItem(tr('PNG · без потерь декодированных пикселей, больше размер'),'png');v.addWidget(format_box)
        v.addWidget(label(tr('JPEG пересжимается с потерями, качество 98/100. PNG сохраняет декодированные пиксели; HDR и все метаданные остаются в оригиналах.'),'muted',True))
        v.addStretch();buttons=QHBoxLayout();buttons.addStretch();buttons.addWidget(button(tr('Отмена'),d.reject));start=button(tr('Создать копии'),kind='primary');start.setObjectName('photoExportStart');buttons.addWidget(start);v.addLayout(buttons)
        def begin():
            if not source.text().strip() or not target.text().strip():
                QMessageBox.warning(d,tr('Папки экспорта'),tr('Укажите исходную папку и папку для JPEG / PNG.'));return
            root=Path(source.text()).resolve();destination=Path(target.text()).resolve();mode=format_box.currentData()
            def operation(progress):
                items=photo_export_inputs(root)
                return export_photos(items,destination,format=mode,quality=98,progress=progress,cancel=self.cancel,source_roots=[root])
            d.accept();self.local_job(tr('Экспорт фотографий в ')+mode.upper(),operation)
        start.clicked.connect(begin);d.exec()
    def duplicates(self):
        d=QDialog(self);d.setWindowTitle(tr('Поиск точных дубликатов'));d.resize(820,700);v=QVBoxLayout(d);v.addWidget(label(tr('Сравнение содержимого файлов'),'heading'));v.addWidget(label(tr('Поиск ничего не удаляет. Папку для лишних копий вы выбираете перед перемещением. Проверенные оригиналы в AFC защищены.'),'muted',True));paths=QPlainTextEdit();paths.setMaximumHeight(90);defaults=[str(self.root)];paths.setPlainText('\n'.join(p for p in defaults if Path(p).exists()));v.addWidget(paths);meter=OperationMeter();v.addWidget(meter);self.detail_target=meter.update_progress;status=label(tr('Каждая папка — с новой строки.'),'muted',True);v.addWidget(status);tree=QTreeWidget();tree.setHeaderLabels([tr('Файл'),tr('Размер')]);tree.setColumnWidth(0,560);v.addWidget(tree,1);buttons=QHBoxLayout();scan=button(tr('Найти'));move=button(tr('Переместить лишние копии'));move.setEnabled(False);buttons.addWidget(scan);buttons.addWidget(move);v.addLayout(buttons);groups=[]
        def found(result):
            groups.clear();groups.extend(result);tree.clear()
            for index,group in enumerate(result,1):
                parent=QTreeWidgetItem([tf('Группа {0} · {1} совпадений', f'{index}', f'{len(group)}'),human(group[0]['size'])]);tree.addTopLevelItem(parent)
                for i,item in enumerate(group):QTreeWidgetItem(parent,[(tr('Сохранить · ') if i==0 else '')+item['path'],human(item['size'])])
            status.setText(tf('Найдено групп: {0}. Первая копия в каждой группе сохраняется.', f'{len(result)}'));meter.completed(tr('Сравнение завершено'));move.setEnabled(bool(result));scan.setEnabled(True)
        def start():
            roots=[Path(p.strip()) for p in paths.toPlainText().splitlines() if p.strip()]
            if any(not p.is_dir() for p in roots):QMessageBox.warning(d,tr('Папки'),tr('Проверьте пути: одна из папок недоступна.'));return
            scan.setEnabled(False);self.job(lambda p:scan_duplicates(roots,p,self.cancel),found,tr('Ищу одинаковые файлы…'))
        def quarantine():
            def moved(result):
                status.setText(tf('Перемещено: {0}. Папка: {1}', f"{result.get('files', 0)}", f"{result.get('destination', '')}"))
                meter.completed(tr('Перемещение и проверка завершены'))
                move.setEnabled(False)
            self.move_duplicate_groups(groups,d,moved)
        restore=button(tr('Восстановить из журнала'))
        def restore_from_journal():
            path,_=QFileDialog.getOpenFileName(d,tr('Журнал перемещения дубликатов'),self.config.get('duplicates_destination',str(self.root/'_duplicates')),tr('Журнал')+' (*.json)')
            if path:self.job(lambda p:restore_duplicates(Path(path),p,self.cancel),lambda result:status.setText(tf('Восстановлено файлов: {0}', f"{result.get('files', 0)}")),tr('Восстанавливаю копии…'))
        restore.clicked.connect(restore_from_journal);v.addWidget(restore)
        stop=button(tr('Остановить'),lambda:self.cancel.set());buttons.addWidget(stop)
        idle_timer=QTimer(d);idle_timer.timeout.connect(lambda:scan.setEnabled(not self.busy and not self.active));idle_timer.start(400)
        def close_dialog(code):
            self.cancel.set()
            if self.detail_target==meter.update_progress:self.detail_target=None
        d.finished.connect(close_dialog)
        scan.clicked.connect(start);move.clicked.connect(quarantine);d.exec()
    def move_duplicate_groups(self,groups,parent,done):
        if self.busy or self.active:return
        default=self.config.get('duplicates_destination',str(self.root/'_duplicates'))
        selected=QFileDialog.getExistingDirectory(parent,tr('Куда переместить лишние копии?'),default)
        if not selected:return
        destination=Path(selected).resolve()
        if 'afc' in {part.casefold() for part in destination.parts}:
            QMessageBox.warning(parent,tr('Папка дубликатов'),tr('Выберите папку вне защищённого архива AFC.'));return
        message=tf('Лишние копии будут перемещены в:\n{0}\n\nВнутри будет создана отдельная папка «Дубли_дата-время» с журналом восстановления.\nОригиналы в AFC сохраняются. Продолжить?', f'{destination}')
        if QMessageBox.question(parent,tr('Переместить дубликаты?'),message)!=QMessageBox.StandardButton.Yes:return
        self.config['duplicates_destination']=str(destination);self.save_config()
        self.job(lambda p:quarantine_duplicates(groups,destination,p,self.cancel,direct=True),done,tr('Проверяю и перемещаю дубликаты…'))
    def collection_dialog(self):
        d=QDialog(self);d.setWindowTitle(tr('Единая папка фото и видео'));d.resize(840,700)
        layout=QVBoxLayout(d);layout.addWidget(label(tr('Собрать медиатеку в одну папку'),'heading'))
        layout.addWidget(label(tr('В общую папку попадёт одна точная копия каждого фото и видео. Разные снимки с одинаковыми именами сохранятся под разными именами. Исходные архивы не удаляются.'),'muted',True))
        roots=QPlainTextEdit();roots.setMaximumHeight(100);roots.setPlainText('\n'.join(str(p) for p in (self.root,) if p.is_dir()));layout.addWidget(roots)
        target_row=QHBoxLayout();destination=QLineEdit(self.config.get('collection_destination',str(self.root.parent/'Общая медиатека')));target_row.addWidget(destination)
        def choose():
            selected=QFileDialog.getExistingDirectory(d,tr('Общая папка фото и видео'),destination.text())
            if selected:destination.setText(selected)
        target_row.addWidget(button(tr('Выбрать папку'),choose));layout.addLayout(target_row)
        videos=QCheckBox(tr('Включить видео и Live Photo'));videos.setChecked(True);layout.addWidget(videos)
        meter=OperationMeter();layout.addWidget(meter);self.detail_target=meter.update_progress
        status=label(tr('Сначала будет рассчитан точный объём и проверено свободное место.'),'muted',True);layout.addWidget(status);layout.addStretch()
        row=QHBoxLayout();plan_button=button(tr('Посчитать уникальные'));copy_button=button(tr('Собрать в общую папку'),kind='primary');copy_button.setEnabled(False);row.addWidget(plan_button);row.addWidget(copy_button);row.addWidget(button(tr('Остановить'),lambda:self.cancel.set()));layout.addLayout(row);plan=[None]
        def parameters():
            return [Path(line.strip()).resolve() for line in roots.toPlainText().splitlines() if line.strip()],Path(destination.text().strip()).resolve(),videos.isChecked()
        def planned(result):
            plan[0]=result;atomic_json(self.data/'collection-plan-last.json',result)
            text=tf('Уникальных фото и видео: {0}. Всего: {1}. Нужно дописать: {2}. Свободно: {3}.', f"{result['unique_media_files']}", f"{human(result['bytes'])}", f"{human(result['remaining_bytes'])}", f"{human(result['free_bytes'])}")
            if not result['can_copy']:text+=tr(' Места недостаточно. Исходные архивы не изменены.')
            status.setText(text);copy_button.setEnabled(result['can_copy']);meter.completed(tr('План общей медиатеки готов'));plan_button.setEnabled(True)
        def calculate():
            try:
                source_folders,target,include=parameters()
                if not destination.text().strip():raise ValueError(tr('Укажите общую папку.'))
            except Exception as error:self.error(str(error));return
            plan_button.setEnabled(False);copy_button.setEnabled(False)
            self.job(lambda progress:create_collection_plan(source_folders,target,progress,self.cancel,include_videos=include),planned,tr('Проверяю состав общей медиатеки…'))
        def collect():
            if not plan[0]:return
            source_folders,target,include=parameters();current=plan[0]
            if current['destination']!=str(target) or current['roots']!=[str(p) for p in source_folders] or current['include_videos']!=include:
                QMessageBox.information(d,tr('Изменились параметры'),tr('Сначала пересчитайте план для выбранных папок.'));return
            self.config['collection_destination']=str(target);self.save_config()
            def completed(result):
                status.setText(tf('Скопировано уникальных фото и видео: {0}. Все копии проверены. Папка: {1}', f"{result['files']}", f"{result['destination']}"))
                meter.completed(tr('Единая медиатека готова'));copy_button.setEnabled(False)
            self.job(lambda progress:copy_collection(current,progress,self.cancel),completed,tr('Собираю общую медиатеку…'))
        def close_dialog(code):
            self.cancel.set()
            if self.detail_target==meter.update_progress:self.detail_target=None
        idle_timer=QTimer(d);idle_timer.timeout.connect(lambda:plan_button.setEnabled(not self.busy and not self.active));idle_timer.start(400)
        plan_button.clicked.connect(calculate);copy_button.clicked.connect(collect);d.finished.connect(close_dialog);d.exec()
    def share_selected(self):
        items=[i for i in self.current_items() if i['id'] in self.selected and i.get('path') and Path(i['path']).is_file()]
        if not items:QMessageBox.information(self,tr('На iPhone'),tr('Выберите сохранённые на ПК файлы. Файлы только на iPhone сначала скопируйте.'));return
        d=QDialog(self);d.setWindowTitle(tr('Передача на iPhone по Wi-Fi'));d.resize(470,480);v=QVBoxLayout(d);v.addWidget(label(tr('Откройте на iPhone'),'heading'));v.addWidget(label(tr('Телефон и ПК должны быть в одной сети. Откройте страницу, скачайте файл и выберите «Поделиться → Сохранить в Фото».'),'muted',True))
        try:self.share=PhoneShare(items);url=self.share.start()
        except Exception as err:self.error(str(err));return
        import qrcode
        image=qrcode.make(url);buf=io.BytesIO();image.save(buf,format='PNG');pix=QPixmap();pix.loadFromData(buf.getvalue());qr=QLabel();qr.setAlignment(Qt.AlignmentFlag.AlignCenter);qr.setPixmap(pix.scaled(225,225));v.addWidget(qr);address=QLineEdit(url);address.setReadOnly(True);v.addWidget(address);v.addWidget(label(tr('Доступ только к выбранным файлам. После закрытия окна передача отключается.'),'muted',True));v.addWidget(button(tr('Закрыть передачу'),d.accept));d.exec();self.share.stop();self.share=None
    def choose_destination(self):
        if self.active or self.busy:QMessageBox.information(self,tr('Папка'),tr('Сначала остановите или завершите операцию.'));return
        path=QFileDialog.getExistingDirectory(self,tr('Папка для новых фото и видео'),str(self.root))
        if not path:return
        self.root=Path(path).resolve();self.data=self.root/'_program';self.data.mkdir(parents=True,exist_ok=True);self.config['destination']=str(self.root);self.save_config();self.config_path=self.data/'desktop-settings.json';self.save_config();self.selected.clear();self.load_archive();self.toast.setText(tr('Папка изменена. Существующие файлы не перемещаются.'));self.history_label.setText(str(self.root))
    def open_settings(self):
        d=QDialog(self);d.setWindowTitle(tr('Настройки'));d.setMinimumWidth(500);v=QVBoxLayout(d);v.addWidget(label(tr('Копирование без потери качества'),'heading'));v.addWidget(label(tr('Сохраняются оригинальные файлы, встроенная дата съёмки, геоданные, Live Photo и версии с правками. Конвертация создаёт отдельные MP4.'),'muted',True));v.addWidget(label(tr('Папка: ')+str(self.root),'muted',True));v.addWidget(button(tr('Изменить папку'),lambda:(d.accept(),self.choose_destination()),'','folder'));v.addWidget(button(tr('Подключение по Wi-Fi'),lambda:(d.accept(),self.wifi_dialog()),'','wifi'));setting_open=QCheckBox(tr('После завершения открыть папку'));setting_open.setChecked(self.open_after.isChecked());v.addWidget(setting_open);v.addWidget(label(tr('Автоперенос работает только при открытой программе. Удаление оригиналов с телефона отключено.'),'muted',True));v.addWidget(button(tr('Сохранить'),d.accept,'primary'));d.exec();self.open_after.setChecked(setting_open.isChecked());self.config['open_after']=self.open_after.isChecked();self.save_config()
    def capture_screens(self):
        self.navigate(tr('Главная'));self.grab().save(str(self.capture_dir/'home.png'));self.navigate(tr('Фото'));QTimer.singleShot(3500,self.capture_gallery)
    def capture_gallery(self):
        self.grab().save(str(self.capture_dir/'photos.png'));self.navigate(tr('Инструменты'));self.grab().save(str(self.capture_dir/'tools.png'));self.navigate(tr('Перенос'));self.grab().save(str(self.capture_dir/'transfer.png'));self.resize(940,680);self.navigate(tr('Инструменты'));QTimer.singleShot(300,self.capture_small)
    def capture_small(self):
        self.grab().save(str(self.capture_dir/'tools-small.png'));self.resize(1120,780);self.navigate(tr('Главная'))
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'resize_timer'):self.resize_timer.stop()
        else:
            self.resize_timer=QTimer(self);self.resize_timer.setSingleShot(True)
            self.resize_timer.timeout.connect(lambda:self.render_gallery() if self.page_name in (tr('Фото'),tr('Видео')) else None)
        self.resize_timer.start(180)
    def closeEvent(self,event):
        self.pause()
        if self.share:self.share.stop()
        self.cancel.set();self.pool.waitForDone(15000);self.thumbs.waitForDone(3000);super().closeEvent(event)

def run(args):
    app=QApplication.instance() or QApplication(sys.argv);app.setStyle('Fusion')
    config=read_json(Path(args.destination)/'_program'/'desktop-settings.json',{}) or {}
    if config.get('destination'):
        config.update(read_json(Path(config['destination'])/'_program'/'desktop-settings.json',{}) or {})
    code=activate(config.get('language','auto'));install_qt(app,code)
    tick=(Path(__file__).parent/'assets'/'check.svg').as_posix()
    rtl=app.layoutDirection()==Qt.LayoutDirection.RightToLeft
    app.setStyleSheet(STYLE+f'QCheckBox::indicator:checked {{ image:url("{tick}"); }}'+('QPushButton#nav { text-align:right; }' if rtl else ''))
    app.setFont(QFont('Segoe UI',10));window=Window(args);window.show();return app.exec()
