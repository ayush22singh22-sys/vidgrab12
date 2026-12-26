"""ui.py - VidGrab's window. The interface stays neutral; the thumbnails bring the colour."""

import json
import logging
import os
import queue
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from PySide6.QtCore import (Property, QByteArray, QEasingCurve, QEvent, QObject, QPoint,
                            QPropertyAnimation, QRectF, QSize, Qt, QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QFontDatabase, QFontMetrics, QIcon,
                           QImage, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QMenu, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
                               QStackedLayout, QVBoxLayout, QWidget)

import downloader as dl
import engine

log = logging.getLogger('vidgrab')

VERSION = '2.0.0'
WORKERS = 2

BG, SURFACE, RAISED = '#121314', '#1A1B1D', '#242528'
LINE, TEXT, MUTED = '#2C2D31', '#F2F1ED', '#9A9B9F'
GOOD, BAD = '#8FCFA5', '#F09A8D'

QSS = f"""
* {{ color: {TEXT}; outline: none; }}
#window, #list, #listArea {{ background: {BG}; }}
QLabel {{ background: transparent; }}
#muted {{ color: {MUTED}; }}
#hint {{ color: {BAD}; }}
#box {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 14px; }}
#box[active="true"] {{ border-color: #55565C; }}
QPlainTextEdit {{ background: transparent; border: none;
    selection-background-color: #4A4B52; selection-color: {TEXT}; }}
#primary {{ background: {TEXT}; color: {BG}; border: none; border-radius: 10px; padding: 0 20px; }}
#primary:hover {{ background: #FFFFFF; }}
#primary:pressed {{ background: #D9D8D3; }}
#soft {{ background: {RAISED}; border: none; border-radius: 10px; padding: 0 14px; }}
#soft:hover {{ background: #2F3034; }}
#quiet {{ background: transparent; border: none; border-radius: 8px; padding: 0 10px; color: {MUTED}; }}
#quiet:hover {{ background: {RAISED}; color: {TEXT}; }}
#icon {{ background: transparent; border: none; border-radius: 8px; }}
#icon:hover {{ background: {RAISED}; }}
QPushButton:focus {{ border: 1px solid #6B6C73; }}
#row {{ background: transparent; border-radius: 12px; }}
#row:hover {{ background: #17181A; }}
QMenu {{ background: {RAISED}; border: 1px solid #36373C; border-radius: 10px; padding: 5px; }}
QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: #34353A; }}
QMenu::item:checked {{ color: {TEXT}; }}
QScrollArea {{ border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: #393A3F; border-radius: 4px; min-height: 32px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent; height: 0; }}
#card {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 16px; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid #36373C; padding: 4px 6px; }}
"""

ICONS = {
    'folder': '<path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    'settings': '<path d="M4 8h9M19 8h1M4 16h1M11 16h9"/><circle cx="16" cy="8" r="2.6"/><circle cx="8" cy="16" r="2.6"/>',
    'close': '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    'retry': '<path d="M19 12a7 7 0 1 1-2.2-5.1M19 4v4h-4"/>',
    'play': '<path d="M8 5.5v13l10.5-6.5z"/>',
    'chevron': '<path d="M7 10l5 5 5-5"/>',
    'link': '<path d="M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.700-5.700l-1.300 1.300M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.700 5.700l1.300-1.300"/>',
    'note': '<path d="M9 18V6l10-2v12"/><circle cx="6.500" cy="18" r="2.500"/><circle cx="16.500" cy="16" r="2.500"/>',
}


def icon_pixmap(name: str, color: str = MUTED, size: int = 20, ratio: float = 2.0) -> QPixmap:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def font(size: float, weight=QFont.Weight.Normal) -> QFont:
    f = QFont(QApplication.font())
    f.setPixelSize(round(size))
    f.setWeight(weight)
    return f


def label(text='', size=13, weight=QFont.Weight.Normal, name='') -> QLabel:
    w = QLabel(text)
    w.setFont(font(size, weight))
    w.setObjectName(name)
    w.setTextFormat(Qt.TextFormat.PlainText)
    return w


def button(text, name, slot, height=36, weight=QFont.Weight.Medium) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName(name)
    b.setFont(font(13, weight))
    b.setFixedHeight(height)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    b.clicked.connect(slot)
    return b


def icon_button(name, tip, slot, size=32) -> QPushButton:
    b = button('', 'icon', slot, size)
    b.setFixedWidth(size)
    b.setIcon(QIcon(icon_pixmap(name)))
    b.setIconSize(QSize(19, 19))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    return b


# --------------------------------------------------------------------------
# Settings kept between sessions
# --------------------------------------------------------------------------

class Settings:
    def __init__(self):
        self.path = engine.data_dir() / 'settings.json'
        downloads = Path.home() / 'Downloads'
        # People coming from the first version keep their folder, so duplicates are still found
        folder = downloads if (downloads / dl.RECORDS_FILE).exists() else downloads / 'VidGrab'
        self.values = {'folder': str(folder), 'mode': dl.MODE_VIDEO, 'video_quality': 'Best',
                       'audio_quality': '320 kbps', 'browser': 'none', 'separate_folders': True}
        try:
            stored = json.loads(self.path.read_text(encoding='utf-8'))
            self.values.update({k: v for k, v in stored.items()
                                if k in self.values and type(v) is type(self.values[k])})
        except (OSError, ValueError, AttributeError):
            pass

    def __getitem__(self, key):
        return self.values[key]

    def __setitem__(self, key, value):
        self.values[key] = value
        try:
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.values, indent=2), encoding='utf-8')
            os.replace(tmp, self.path)
        except OSError:
            log.exception('Could not save settings')


# --------------------------------------------------------------------------
# Background work
# --------------------------------------------------------------------------

class Job(QObject):
    """One link in the list. Signals carry news from the worker thread to the window."""
    progress = Signal(str, float, str, str)
    info = Signal(dict)
    thumbnail = Signal(QImage)
    finished = Signal(dict)

    def __init__(self, url: str, options: dict):
        super().__init__()
        self.url, self.options = url, options
        self.active = True
        self.renew()

    def renew(self, **changes):
        self.options.update(changes)
        self.active = True
        self.task = dl.DownloadTask(self.url, on_progress=self.progress.emit,
                                    on_info=self._on_info, **self.options)

    def _on_info(self, details: dict):
        self.info.emit(details)
        if details.get('thumbnail'):
            self.load_thumbnail(details['thumbnail'])

    def load_thumbnail(self, url: str):
        def work():
            try:
                req = urllib.request.Request(url, headers={'User-Agent': dl.USER_AGENT})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    image = QImage.fromData(resp.read(8_000_000))
                if not image.isNull():
                    self.thumbnail.emit(image.scaledToHeight(
                        216, Qt.TransformationMode.SmoothTransformation))
            except Exception as e:
                log.info('No thumbnail: %s', e)
        threading.Thread(target=work, daemon=True).start()

    def run(self):
        vid = dl.youtube_id(self.url)
        if vid:         # known straight from the link, so it can show right away
            self.load_thumbnail(f'https://i.ytimg.com/vi/{vid}/mqdefault.jpg')
        self.finished.emit(self.task.run())


class Workers:
    def __init__(self):
        self.jobs = queue.Queue()
        for _ in range(WORKERS):
            threading.Thread(target=self._loop, daemon=True).start()
        self._ready = threading.Event()
        threading.Thread(target=self._prepare, daemon=True).start()

    def _prepare(self):
        try:
            engine.load()
        except Exception:
            log.exception('yt-dlp did not load, fetching a fresh copy')
            try:
                engine.update(repair=True)
                engine.load()
            except Exception:
                log.exception('Repair failed')
        finally:
            self._ready.set()
        try:
            version = engine.update()
            if version:
                log.info('yt-dlp %s is ready for the next start', version)
        except Exception as e:
            log.warning('Update check failed: %s', e)

    def _loop(self):
        while True:
            job = self.jobs.get()
            self._ready.wait()
            try:
                job.run()
            except Exception as e:
                log.exception('Job crashed')
                job.finished.emit({'status': 'error', 'message': dl.friendly_error(str(e)), 'files': []})


# --------------------------------------------------------------------------
# Small widgets
# --------------------------------------------------------------------------

class Elided(QLabel):
    """A one-line label that shortens with an ellipsis instead of stretching the window."""

    def __init__(self, text='', size=13, weight=QFont.Weight.Normal, name=''):
        super().__init__()
        self.setFont(font(size, weight))
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.full = ''
        self.set(text)

    def set(self, text):
        self.full = text
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        shown = self.fontMetrics().elidedText(self.full, Qt.TextElideMode.ElideRight, self.width())
        self.setText(shown)
        self.setToolTip(self.full if shown != self.full else '')


class Segmented(QWidget):
    changed = Signal(int)

    def __init__(self, options, index=0):
        super().__init__()
        self.options, self.index = options, index
        self._pos = float(index)
        self.setFont(font(13, QFont.Weight.Medium))
        self.cell = max(QFontMetrics(self.font()).horizontalAdvance(o) for o in options) + 30
        self.setFixedSize(self.cell * len(options) + 6, 36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName('Format')
        self.anim = QPropertyAnimation(self, b'pos_', self)
        self.anim.setDuration(160)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get(self):
        return self._pos

    def _set(self, value):
        self._pos = value
        self.update()

    pos_ = Property(float, _get, _set)

    def select(self, index):
        index = max(0, min(len(self.options) - 1, index))
        if index == self.index:
            return
        self.index = index
        self.anim.stop()
        self.anim.setStartValue(self._pos)
        self.anim.setEndValue(float(index))
        self.anim.start()
        self.changed.emit(index)

    def mousePressEvent(self, event):
        self.select(int((event.position().x() - 3) // self.cell))

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        self.select(self.index + step) if step else super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor('#6B6C73') if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor(SURFACE))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#323338'))
        p.drawRoundedRect(QRectF(3 + self._pos * self.cell, 3, self.cell, 30), 8, 8)
        for i, text in enumerate(self.options):
            p.setPen(QColor(TEXT if i == self.index else MUTED))
            p.drawText(QRectF(3 + i * self.cell, 0, self.cell, 36), Qt.AlignmentFlag.AlignCenter, text)


class Dropdown(QPushButton):
    picked = Signal(str)

    def __init__(self, options, current, labels=None):
        super().__init__()
        self.setObjectName('soft')
        self.setFont(font(13, QFont.Weight.Medium))
        self.setFixedHeight(36)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)     # icon after the text
        self.setIcon(QIcon(icon_pixmap('chevron')))
        self.setIconSize(QSize(16, 16))
        self.clicked.connect(self._open)
        self.set_options(options, current, labels)

    def set_options(self, options, current, labels=None):
        self.options, self.labels = options, labels or {}
        self.current = current if current in options else options[0]
        self.setText(self.labels.get(self.current, self.current))

    def _open(self):
        menu = QMenu(self)
        menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        menu.setFont(font(13))
        menu.setMinimumWidth(self.width())
        for option in self.options:
            action = menu.addAction(self.labels.get(option, option))
            action.setData(option)
            if option == self.current:
                bold = font(13, QFont.Weight.DemiBold)
                action.setFont(bold)
        chosen = menu.exec(self.mapToGlobal(QPoint(0, self.height() + 4)))
        if chosen and chosen.data() != self.current:
            self.current = chosen.data()
            self.setText(self.labels.get(self.current, self.current))
            self.picked.emit(self.current)


class Switch(QCheckBox):
    def __init__(self, checked, name):
        super().__init__()
        self.setChecked(checked)
        self.setFixedSize(40, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(name)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        p.setPen(QColor('#8A8B92') if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor(TEXT if on else '#3A3B40'))
        p.drawRoundedRect(QRectF(.5, .5, 39, 23), 11.5, 11.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(BG if on else MUTED))
        p.drawEllipse(QRectF(19.5 if on else 3.5, 3.5, 17, 17))


class Bar(QWidget):
    """Thin progress line; slides back and forth while the length of the work is unknown."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(3)
        self._value, self._phase, self.busy = 0.0, 0.0, False
        self.anim = QPropertyAnimation(self, b'value', self)
        self.anim.setDuration(250)
        self.timer = QTimer(self, interval=16, timeout=self._tick)

    def _get(self):
        return self._value

    def _set(self, v):
        self._value = v
        self.update()

    value = Property(float, _get, _set)

    def _tick(self):
        self._phase = (self._phase + 0.012) % 1
        self.update()

    def set_busy(self, busy):
        self.busy = busy
        self.timer.start() if busy else self.timer.stop()
        self.update()

    def go(self, percent):
        self.set_busy(False)
        self.anim.stop()
        self.anim.setStartValue(self._value)
        self.anim.setEndValue(float(percent))
        self.anim.start()

    def reset(self):
        self.anim.stop()
        self._set(0.0)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(LINE))
        r = QRectF(self.rect())
        p.drawRoundedRect(r, 1.5, 1.5)
        p.setBrush(QColor(TEXT))
        if self.busy:
            p.setClipRect(r)
            w = r.width() * .28
            p.drawRoundedRect(QRectF(self._phase * (r.width() + w) - w, 0, w, 3), 1.5, 1.5)
        elif self._value > 0:
            p.drawRoundedRect(QRectF(0, 0, max(3, r.width() * self._value / 100), 3), 1.5, 1.5)


class Thumb(QWidget):
    def __init__(self, audio: bool):
        super().__init__()
        self.setFixedSize(112, 63)
        self.image = None
        self.placeholder = icon_pixmap('note' if audio else 'play', '#5B5C62', 22)

    def set_image(self, image: QImage):
        self.image = image
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 8, 8)
        p.setClipPath(path)
        p.fillRect(self.rect(), QColor(RAISED))
        if not self.image:
            p.drawPixmap(45, 20, self.placeholder)
            return
        iw, ih = self.image.width(), self.image.height()
        if iw * 63 >= ih * 112 * .9:        # wide: fill the frame
            scale = max(112 / iw, 63 / ih)
        else:                               # vertical: show it whole on a darkened copy of itself
            fill = 112 / iw
            p.setOpacity(.25)
            p.drawImage(QRectF(0, (63 - ih * fill) / 2, 112, ih * fill), self.image)
            p.setOpacity(1)
            scale = 63 / ih
        p.drawImage(QRectF((112 - iw * scale) / 2, (63 - ih * scale) / 2, iw * scale, ih * scale), self.image)


# --------------------------------------------------------------------------
# One download in the list
# --------------------------------------------------------------------------

def reveal(path: str):
    target = Path(path)
    if sys.platform == 'win32' and target.is_file():
        subprocess.Popen(f'explorer /select,"{target}"')
    else:
        folder = target if target.is_dir() else target.parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


class Row(QFrame):
    changed = Signal()
    again = Signal(object, bool)
    removed = Signal(object)

    def __init__(self, job: Job):
        super().__init__()
        self.setObjectName('row')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.job, self.files = job, []
        audio = job.options['mode'] == dl.MODE_AUDIO
        self.kind = 'MP3' if audio else ''
        self.thumb = Thumb(audio)
        self.title = Elided(job.url.split('://', 1)[-1], 14, QFont.Weight.DemiBold)
        self.meta = Elided(self._meta(), 12, name='muted')
        self.status = Elided('Waiting', 12, name='muted')
        self.bar = Bar()

        text = QVBoxLayout()
        text.setSpacing(3)
        text.addStretch()
        text.addWidget(self.title)
        text.addWidget(self.meta)
        text.addSpacing(3)
        text.addWidget(self.bar)
        text.addWidget(self.status)
        text.addStretch()

        self.play = icon_button('play', 'Play', self._play)
        self.show_file = icon_button('folder', 'Show in folder', lambda: reveal(self.files[0]))
        self.redo = icon_button('retry', 'Retry', self._redo)
        self.close_ = icon_button('close', 'Cancel', self._close)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 10, 10, 10)
        row.setSpacing(14)
        row.addWidget(self.thumb)
        row.addLayout(text, 1)
        actions = QHBoxLayout()
        actions.setSpacing(2)
        for b in (self.play, self.show_file, self.redo, self.close_):
            actions.addWidget(b)
        row.addLayout(actions)

        job.progress.connect(self._on_progress)
        job.info.connect(self._on_info)
        job.thumbnail.connect(self.thumb.set_image)
        job.finished.connect(self._on_finished)
        self._waiting()

    def _meta(self, *extra):
        return '  ·  '.join(x for x in (dl.platform_label(self.job.url), self.kind, *extra) if x)

    def _say(self, text, color=MUTED):
        self.status.setStyleSheet(f'color: {color}')
        self.status.set(text)

    def _buttons(self, *shown):
        for b in (self.play, self.show_file, self.redo):
            b.setVisible(b in shown)
        self.close_.setToolTip('Cancel' if self.job.active else 'Remove from list')
        self.close_.setAccessibleName(self.close_.toolTip())

    def _waiting(self):
        self._say('Waiting')
        self.bar.setVisible(True)
        self.bar.reset()
        self._buttons()

    def _on_info(self, info):
        self.title.set(info['title'])
        length = ''
        if info['count'] > 1:
            length = f'{info["count"]} videos'
        elif info.get('duration'):
            length = dl._format_eta(info['duration'])
        self.meta.set(self._meta(info['uploader'], length))

    def _on_progress(self, status, percent, speed, eta):
        if self.job.task.cancelled:
            return
        if status == 'downloading':
            self.bar.go(percent)
            self._say('  ·  '.join(x for x in (f'{percent:.0f}%', speed, eta and f'{eta} left') if x))
        else:
            self.bar.set_busy(True)
            self._say({'extracting': 'Getting details', 'merging': 'Finishing up',
                       'converting': 'Converting to MP3'}[status])

    def _on_finished(self, result):
        self.job.active = False
        self.files = result['files']
        status = result['status']
        self.bar.set_busy(False)
        self.bar.setVisible(False)
        self.redo.setToolTip('Download again' if status == 'skipped' else 'Retry')
        self.redo.setAccessibleName(self.redo.toolTip())
        if status == 'done':
            try:
                size = sum(os.path.getsize(f) for f in self.files)
                size = f'{size / 1e9:.2f} GB' if size >= 1e9 else f'{max(size / 1e6, .1):.1f} MB'
            except OSError:
                size = ''
            many = f'{len(self.files)} files' if len(self.files) > 1 else ''
            self._say('  ·  '.join(x for x in ('Saved', many, size) if x), GOOD)
            self._buttons(self.play, self.show_file)
        elif status == 'skipped':
            self.title.set(Path(self.files[0]).stem)
            self._say('Already downloaded')
            self._buttons(self.play, self.show_file, self.redo)
        elif status == 'cancelled':
            self._say('Cancelled')
            self._buttons(self.redo)
        else:
            self._say(result['message'], BAD)
            self._buttons(self.redo)
        self.changed.emit()

    def _missing(self):
        if self.files and Path(self.files[0]).exists():
            return False
        self._say('This file was moved or deleted', BAD)
        self._buttons(self.redo)
        return True

    def _play(self):
        if not self._missing():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.files[0]))

    def _redo(self):
        self.again.emit(self, bool(self.files))
        self._waiting()

    def _close(self):
        if self.job.active:
            self.job.task.cancel()
            self._say('Cancelling')
            self.bar.set_busy(True)
        else:
            self.removed.emit(self)


# --------------------------------------------------------------------------
# Input box
# --------------------------------------------------------------------------

class LinkEdit(QPlainTextEdit):
    submitted = Signal()

    def __init__(self):
        super().__init__()
        self.setFont(font(15))
        self.setPlaceholderText('Paste a link')
        self.setTabChangesFocus(True)
        self.setAccessibleName('Video links')
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.textChanged.connect(self.fit)
        self.fit()

    def fit(self):
        lines = 0
        block = self.document().firstBlock()
        while block.isValid():
            lines += max(1, block.layout().lineCount())
            block = block.next()
        lines = max(1, min(6, lines))
        self.setFixedHeight(lines * self.fontMetrics().lineSpacing() + 4)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(event)

    def insertFromMimeData(self, source):
        """Pasted links each get their own line, ready for the next paste."""
        links = dl.parse_links(source.text()) if source.hasText() else []
        if not links:
            super().insertFromMimeData(source)
            return
        self.insertPlainText('\n'.join(links) + '\n')
        self.ensureCursorVisible()


# --------------------------------------------------------------------------
# Panels shown over the window
# --------------------------------------------------------------------------

class Overlay(QWidget):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setGeometry(parent.rect())
        parent.installEventFilter(self)
        self.card = QFrame()
        self.card.setObjectName('card')
        self.card.setFixedWidth(440)
        self.body = QVBoxLayout(self.card)
        self.body.setContentsMargins(26, 22, 26, 24)
        self.body.setSpacing(18)
        head = QHBoxLayout()
        head.addWidget(label(title, 17, QFont.Weight.DemiBold))
        head.addStretch()
        head.addWidget(icon_button('close', 'Close', self.dismiss))
        self.body.addLayout(head)
        outer = QVBoxLayout(self)
        outer.addWidget(self.card, 0, Qt.AlignmentFlag.AlignCenter)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.dismiss)

    def dismiss(self):
        self.parent().removeEventFilter(self)
        self.hide()
        self.deleteLater()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            self.resize(event.size())
        return False

    def mousePressEvent(self, event):
        if not self.card.geometry().contains(event.position().toPoint()):
            self.dismiss()

    def paintEvent(self, event):
        QPainter(self).fillRect(self.rect(), QColor(8, 8, 9, 190))


class SettingsPanel(Overlay):
    BROWSERS = {'none': 'Off', 'firefox': 'Firefox', 'chrome': 'Chrome', 'edge': 'Edge', 'brave': 'Brave'}

    def __init__(self, parent, settings: Settings):
        super().__init__(parent, 'Settings')
        separate = Switch(settings['separate_folders'], 'Folder for each video')
        separate.toggled.connect(lambda on: settings.__setitem__('separate_folders', on))
        self._row('Folder for each video', 'Off puts every file straight into your save folder.', separate)
        browser = Dropdown(dl.BROWSER_CHOICES, settings['browser'], self.BROWSERS)
        browser.picked.connect(lambda b: settings.__setitem__('browser', b))
        self._row('Use browser login', 'For private or login-only posts. Firefox works best.', browser)
        self.body.addWidget(label(f'VidGrab {VERSION}  ·  yt-dlp {engine.installed_version()}',
                                  12, name='muted'))

    def _row(self, title, text, control):
        row = QHBoxLayout()
        row.setSpacing(20)
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(label(title, 14, QFont.Weight.Medium))
        note = label(text, 12, name='muted')
        note.setWordWrap(True)
        words.addWidget(note)
        row.addLayout(words, 1)
        row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self.body.addLayout(row)


class QuitPanel(Overlay):
    def __init__(self, parent, on_quit):
        super().__init__(parent, 'Downloads are still running')
        note = label('Closing VidGrab now stops them.', 13, name='muted')
        self.body.addWidget(note)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        row.addWidget(button('Stop and close', 'soft', on_quit))
        row.addWidget(button('Keep downloading', 'primary', self.dismiss, weight=QFont.Weight.DemiBold))
        self.body.addLayout(row)


# --------------------------------------------------------------------------
# Window
# --------------------------------------------------------------------------

class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName('window')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle('VidGrab')
        self.resize(760, 700)
        self.setMinimumSize(600, 480)
        self.setAcceptDrops(True)
        self.settings = Settings()
        self.workers = Workers()
        self.rows = []
        self._quitting = False
        self._build()
        self._refresh()
        threading.Thread(target=dl.clean_leftovers, args=(self.settings['folder'],), daemon=True).start()

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 24, 0, 0)
        outer.setSpacing(4)
        page = QVBoxLayout()
        page.setContentsMargins(32, 0, 32, 0)
        page.setSpacing(0)
        outer.addLayout(page)

        head = QHBoxLayout()
        head.setSpacing(4)
        head.addWidget(label('VidGrab', 18, QFont.Weight.DemiBold))
        head.addStretch()
        head.addWidget(icon_button('settings', 'Settings', lambda: SettingsPanel(self, self.settings).show(), 36))
        page.addLayout(head)
        page.addSpacing(20)

        self.box = QFrame()
        self.box.setObjectName('box')
        self.edit = LinkEdit()
        self.edit.submitted.connect(self.start)
        self.edit.textChanged.connect(self._on_text)
        self.edit.installEventFilter(self)
        self.paste = button('Paste', 'soft', self._paste, 40)
        self.go = button('Download', 'primary', self.start, 40, QFont.Weight.DemiBold)
        inner = QHBoxLayout(self.box)
        inner.setContentsMargins(20, 12, 12, 12)
        inner.setSpacing(8)
        inner.addWidget(self.edit, 1, Qt.AlignmentFlag.AlignVCenter)
        inner.addWidget(self.paste, 0, Qt.AlignmentFlag.AlignBottom)
        inner.addWidget(self.go, 0, Qt.AlignmentFlag.AlignBottom)
        page.addWidget(self.box)
        self.hint = label('', 12, name='hint')
        self.hint.setVisible(False)
        page.addSpacing(8)
        page.addWidget(self.hint)
        page.addSpacing(6)

        options = QHBoxLayout()
        options.setSpacing(8)
        audio = self.settings['mode'] == dl.MODE_AUDIO
        self.format = Segmented(['Video', 'MP3'], int(audio))
        self.format.changed.connect(self._on_format)
        self.quality = Dropdown(['Best'], 'Best')
        self.quality.setToolTip('Quality')
        self.quality.picked.connect(lambda q: self.settings.__setitem__(self._quality_key(), q))
        self._fill_quality()
        self.folder = button('', 'quiet', self._choose_folder)
        self.folder.setIcon(QIcon(icon_pixmap('folder')))
        self.folder.setIconSize(QSize(18, 18))
        options.addWidget(self.format)
        options.addWidget(self.quality)
        options.addStretch()
        options.addWidget(self.folder)
        page.addLayout(options)
        page.addSpacing(26)

        self.bar = QWidget()
        self.bar.setFixedHeight(32)
        bar = QHBoxLayout(self.bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)
        self.count = label('', 13, QFont.Weight.Medium, 'muted')
        self.cancel_all = button('Cancel all', 'quiet', self._cancel_all, 30)
        self.clear = button('Clear finished', 'quiet', self._clear, 30)
        self.open_folder = button('Open folder', 'quiet', self._open_folder, 30)
        bar.addWidget(self.count)
        bar.addStretch()
        for b in (self.cancel_all, self.clear, self.open_folder):
            bar.addWidget(b)
        page.addWidget(self.bar)

        self.list = QWidget()
        self.list.setObjectName('list')
        self.list_layout = QVBoxLayout(self.list)
        self.list_layout.setContentsMargins(0, 0, 10, 24)
        self.list_layout.setSpacing(2)
        self.list_layout.addStretch()
        area = QScrollArea()
        area.setObjectName('listArea')
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        area.setWidget(self.list)

        empty = QWidget()
        e = QVBoxLayout(empty)
        e.setSpacing(6)
        e.addStretch(3)
        mark = QLabel()
        mark.setPixmap(icon_pixmap('link', '#5B5C62', 30))
        e.addWidget(mark, 0, Qt.AlignmentFlag.AlignCenter)
        e.addSpacing(8)
        e.addWidget(label('Your downloads show up here', 15, QFont.Weight.Medium), 0,
                    Qt.AlignmentFlag.AlignCenter)
        e.addWidget(label('YouTube, Instagram, X and LinkedIn. Several links at once is fine.', 13,
                          name='muted'), 0, Qt.AlignmentFlag.AlignCenter)
        e.addStretch(5)

        holder = QWidget()
        self.stack = QStackedLayout(holder)
        self.stack.addWidget(empty)
        self.stack.addWidget(area)
        # Rows have 10px of padding, so pull them out to line thumbnails up with the rest
        below = QHBoxLayout()
        below.setContentsMargins(22, 0, 12, 0)
        below.addWidget(holder)
        outer.addLayout(below, 1)
        self._show_folder()

    # -- options ---------------------------------------------------------------

    def _quality_key(self):
        return 'audio_quality' if self.settings['mode'] == dl.MODE_AUDIO else 'video_quality'

    def _fill_quality(self):
        audio = self.settings['mode'] == dl.MODE_AUDIO
        self.quality.set_options(dl.AUDIO_QUALITIES if audio else dl.VIDEO_QUALITIES,
                                 self.settings[self._quality_key()],
                                 {'Best': 'Best quality', '2160p': '4K', '1440p': '2K'})

    def _on_format(self, index):
        self.settings['mode'] = dl.MODE_AUDIO if index else dl.MODE_VIDEO
        self._fill_quality()

    def _choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Choose where to save', self.settings['folder'])
        if folder:
            self.settings['folder'] = str(Path(folder))
            self._show_folder()

    def _show_folder(self):
        folder = self.settings['folder']
        name = Path(folder).name or folder
        self.folder.setText(' ' + QFontMetrics(self.folder.font()).elidedText(
            name, Qt.TextElideMode.ElideMiddle, 200))
        self.folder.setToolTip(f'Saving to {folder}\nClick to change')

    # -- input -----------------------------------------------------------------

    def _on_text(self):
        links = len(dl.parse_links(self.edit.toPlainText()))
        self.go.setText(f'Download {links}' if links > 1 else 'Download')
        self.hint.setVisible(False)

    def _paste(self):
        text = QApplication.clipboard().text()
        if not dl.parse_links(text):
            self._warn('There is no link on your clipboard.')
            return
        self.edit.moveCursor(self.edit.textCursor().MoveOperation.End)
        self.edit.insertFromMimeData(QApplication.clipboard().mimeData())
        self.edit.setFocus()

    def _warn(self, text):
        self.hint.setText(text)
        self.hint.setVisible(True)

    def start(self):
        text = self.edit.toPlainText()
        links = dl.parse_links(text)
        if not links:
            self._warn('That does not look like a link.' if text.strip() else 'Paste a link first.')
            self.edit.setFocus()
            return
        folder = self.settings['folder']
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError:
            self._warn('This save folder cannot be used. Choose another one.')
            return
        busy = {(dl.canonical_url(r.job.url), r.job.options['mode']) for r in self.rows if r.job.active}
        mode = self.settings['mode']
        new = [u for u in links if (dl.canonical_url(u), mode) not in busy]
        self.edit.clear()
        if not new:
            self._warn('Already in the list.')
        for position, url in enumerate(new):
            job = Job(url, {
                'base_dir': folder, 'mode': mode, 'quality': self.quality.current,
                'cookies_browser': self.settings['browser'],
                'separate_folders': self.settings['separate_folders'], 'force': False})
            row = Row(job)
            row.changed.connect(self._refresh)
            row.again.connect(self._again)
            row.removed.connect(self._remove)
            self.rows.insert(position, row)
            self.list_layout.insertWidget(position, row)
            self.workers.jobs.put(job)
        self._refresh()

    # -- list ------------------------------------------------------------------

    def _again(self, row, force):
        # Read the login choice again: changing it is the usual reason to retry
        row.job.renew(force=force, cookies_browser=self.settings['browser'])
        self.workers.jobs.put(row.job)
        self._refresh()

    def _remove(self, row):
        self.rows.remove(row)
        self.list_layout.removeWidget(row)
        row.hide()
        row.deleteLater()
        self._refresh()

    def _cancel_all(self):
        for row in self.rows:
            if row.job.active:
                row._close()

    def _clear(self):
        for row in [r for r in self.rows if not r.job.active]:
            self._remove(row)

    def _open_folder(self):
        folder = Path(self.settings['folder'])
        folder.mkdir(parents=True, exist_ok=True)
        reveal(str(folder))

    def _refresh(self):
        active = sum(r.job.active for r in self.rows)
        total = len(self.rows)
        self.stack.setCurrentIndex(1 if total else 0)
        self.bar.setVisible(bool(total))
        self.count.setText(f'{active} of {total} in progress' if active
                           else f'{total} download{"s" * (total != 1)}')
        self.cancel_all.setVisible(active > 1)
        self.clear.setVisible(active < total)
        self.setWindowTitle(f'VidGrab ({active})' if active else 'VidGrab')

    # -- window ----------------------------------------------------------------

    def eventFilter(self, obj, event):
        if obj is self.edit and event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.box.setProperty('active', event.type() == QEvent.Type.FocusIn)
            self.box.style().unpolish(self.box)
            self.box.style().polish(self.box)
        return False

    def dragEnterEvent(self, event):
        if dl.parse_links(event.mimeData().text()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.edit.insertFromMimeData(event.mimeData())

    def showEvent(self, event):
        super().showEvent(event)
        self.edit.setFocus()
        if sys.platform == 'win32':         # title bar in the same colour as the window
            import ctypes
            colour = ctypes.c_int(0x141312)     # BGR of BG
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(int(self.winId())), 35, ctypes.byref(colour), 4)

    def closeEvent(self, event):
        if any(r.job.active for r in self.rows) and not self._quitting:
            event.ignore()
            if not self.findChild(QuitPanel):
                QuitPanel(self, self._quit).show()
            return
        event.accept()

    def _quit(self):
        self._quitting = True
        self.hide()
        self._cancel_all()
        waited = [0]

        def leave():
            waited[0] += 1
            if waited[0] > 50 or not any(r.job.active for r in self.rows):
                timer.stop()
                QApplication.quit()

        timer = QTimer(self, interval=100, timeout=leave)
        timer.start()


def create_app() -> QApplication:
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('VidGrab.App')
    app = QApplication(sys.argv[:1])
    app.setApplicationName('VidGrab')
    app.setStyle('Fusion')
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    families = QFontDatabase.families()
    family = next((f for f in ('Segoe UI Variable Text', 'Segoe UI', 'Inter') if f in families), None)
    if family:
        app.setFont(QFont(family))
    app.setStyleSheet(QSS)
    app.setWindowIcon(QIcon(str(dl.APP_DIR / 'vidgrab.ico')))
    return app


def run() -> int:
    app = create_app()
    window = Window()
    window.show()
    code = app.exec()
    logging.shutdown()
    os._exit(code)      # do not wait for downloads that are being abandoned
