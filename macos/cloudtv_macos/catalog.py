"""A keyboard-navigable poster shelf. Only the viewport and the next row request art."""

from collections import OrderedDict
from html import escape
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkDiskCache, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QAbstractItemView, QListView, QListWidget, QListWidgetItem, QMenu, QStyle,
    QStyledItemDelegate, QWidget,
)

from .history import identity, poster_url


def time_text(seconds: float) -> str:
    minutes, sec = divmod(max(0, int(seconds)), 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02d}:{sec:02d}" if hours else f"{minute}:{sec:02d}"


def episode_text(row: dict) -> str:
    if row.get("episode", -1) < 0:
        return ""
    season = f"第 {row['season']} 季" if row["season"] else "特别篇"
    return f"{season} 第 {row['episode']} 集"


class Posters(QObject):
    updated = Signal(str)

    def __init__(self, directory: Path, parent: QObject):
        super().__init__(parent)
        self.network = QNetworkAccessManager(self)
        self.network.setTransferTimeout(10000)
        disk = QNetworkDiskCache(self.network)
        disk.setCacheDirectory(str(directory / "posters"))
        disk.setMaximumCacheSize(128 * 1024 * 1024)
        self.network.setCache(disk)
        self.pixmaps = OrderedDict()
        self.requests = {}
        self.wanted = []

    def request(self, urls: list[str], retry=False):
        self.wanted = list(dict.fromkeys(filter(None, map(poster_url, urls))))
        for url, reply in list(self.requests.items()):
            if url not in self.wanted:
                reply.abort()
        if retry:
            self.pixmaps = OrderedDict((u, p) for u, p in self.pixmaps.items() if p)
        self._load()

    def _load(self):
        for url in self.wanted:
            if url in self.pixmaps:
                self.pixmaps.move_to_end(url)
            elif url not in self.requests and len(self.requests) < 6:
                request = QNetworkRequest(QUrl(url))
                request.setAttribute(QNetworkRequest.CacheLoadControlAttribute, QNetworkRequest.PreferCache)
                request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.SameOriginRedirectPolicy)
                reply = self.network.get(request)
                self.requests[url] = reply
                reply.finished.connect(lambda u=url: self._received(u))

    def _received(self, url):
        reply = self.requests.pop(url)
        reply.deleteLater()
        if url in self.wanted and reply.error() != QNetworkReply.OperationCanceledError:
            pixmap = QPixmap()
            if reply.error() == QNetworkReply.NoError:
                pixmap.loadFromData(reply.readAll())
            self.pixmaps[url] = None if pixmap.isNull() else pixmap
            if len(self.pixmaps) > max(96, len(self.wanted)):
                self.pixmaps.popitem(last=False)
            self.updated.emit(url)
        self._load()

    def draw(self, painter: QPainter, rect: QRect, row: dict, highlight=False):
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(rect), 10, 10)
        painter.setClipPath(frame)
        url = poster_url(row.get("poster") or "")
        image = self.pixmaps.get(url)
        if image:
            crop = QSize(rect.size()).scaled(image.size(), Qt.KeepAspectRatio)
            source = QRect(QPoint(), crop)
            source.moveCenter(image.rect().center())
            painter.drawPixmap(rect, image, source)
        else:
            gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
            gradient.setColorAt(0, QColor("#2a3646"))
            gradient.setColorAt(1, QColor("#18202d"))
            painter.fillRect(rect, gradient)
            painter.setPen(QColor("#d2dce9"))
            font = painter.font()
            font.setPixelSize(17)
            font.setBold(True)
            painter.setFont(font)
            small = rect.width() < 100
            caption = row["name"][:1] if small else row["name"][:24]
            painter.drawText(rect.adjusted(14, 16, -14, -26), Qt.AlignCenter | Qt.TextWrapAnywhere, caption)
            if not small and url in self.pixmaps:
                font.setPixelSize(12)
                font.setBold(False)
                painter.setFont(font)
                painter.drawText(rect.adjusted(0, 0, 0, -16), Qt.AlignHCenter | Qt.AlignBottom, "海报加载失败")
        if row.get("duration"):
            progress = min(1, row["position"] / row["duration"])
            bar = rect.adjusted(10, rect.height() - 12, -10, -8)
            painter.fillRect(bar, QColor(0, 0, 0, 180))
            bar.setWidth(int(bar.width() * progress))
            painter.fillRect(bar, QColor("#efbe6c"))
        if highlight:
            painter.setPen(QPen(QColor("#f6d38e"), 4))
            painter.drawPath(frame)
        painter.restore()


class Cover(QWidget):
    def __init__(self, posters: Posters):
        super().__init__()
        self.setFixedSize(144, 216)
        self.posters, self.row = posters, None
        posters.updated.connect(self.update)

    def paintEvent(self, _event):
        if self.row:
            with QPainter(self) as painter:
                self.posters.draw(painter, self.rect(), self.row)


class _Tile(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        row = index.data(Qt.UserRole)
        rect = option.rect.adjusted(8, 4, -8, -61)
        if not row or not rect.isValid():
            return
        active = option.state & (QStyle.State_HasFocus | QStyle.State_MouseOver)
        self.parent().posters.draw(painter, rect, row, active)
        title = row["name"]
        detail = episode_text(row) or {"local": "本地视频", "movie": "电影", "series": "剧集"}[row["type"]]
        if "position" in row:
            detail += "   ·   " + ("已看完" if row["finished"] else time_text(row["position"]))
        elif row.get("year"):
            detail = f"{row['year']}   ·   {detail}"
        painter.save()
        font = option.font
        for text, dy, size, color in [(title, 6, 15, "#fafafd"), (detail, 28, 13, "#b2b4bc")]:
            font.setPixelSize(size)
            font.setBold(text == title)
            painter.setFont(font)
            painter.setPen(QColor(color))
            line = painter.fontMetrics().elidedText(text, Qt.ElideRight, rect.width())
            painter.drawText(QRect(rect.left(), rect.bottom() + dy, rect.width(), 22), Qt.AlignVCenter, line)
        painter.restore()


class Catalog(QListWidget):
    chosen = Signal(dict)
    remove = Signal(dict)

    def __init__(self, posters: Posters):
        super().__init__()
        self.setObjectName("catalog")
        self.setAccessibleName("影片列表")
        self.posters = posters
        self.columns = 1
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setItemDelegate(_Tile(self))
        self.itemClicked.connect(lambda item: self.chosen.emit(item.data(Qt.UserRole)))
        self.timer = QTimer(self, interval=25, singleShot=True)
        self.timer.timeout.connect(self.request_posters)
        self.verticalScrollBar().valueChanged.connect(lambda: self.timer.start())
        posters.updated.connect(self.viewport().update)

    def set_items(self, rows: list[dict]):
        self.clear()
        for row in rows:
            item = QListWidgetItem(row["name"])
            item.setToolTip(escape(row["name"]))
            item.setData(Qt.UserRole, row)
            self.addItem(item)
        if rows:
            self.setCurrentRow(0)
        self.scrollToTop()
        self.request_posters(retry=True)

    def update_progress(self, row):
        # A periodic history flush must not move focus or scroll to the top.
        for index in range(self.count()):
            item = self.item(index)
            if identity(item.data(Qt.UserRole)) == identity(row):
                item.setData(Qt.UserRole, row)
                return True
        return False

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.viewport().width()
        self.columns = max(1, width // 173)
        cell = width // self.columns
        self.setGridSize(QSize(cell, max(100, (cell - 16) * 3 // 2 + 65)))
        self.timer.start()

    def request_posters(self, retry=False):
        if not self.isVisible():
            return
        height = max(1, self.gridSize().height())
        top = self.verticalScrollBar().value()
        start = top // height * self.columns
        end = ((top + self.viewport().height() - 1) // height + 2) * self.columns
        urls = [self.item(i).data(Qt.UserRole).get("poster", "") for i in range(start, min(end, self.count()))]
        self.posters.request(urls, retry)

    def contextMenuEvent(self, event):
        item = self.itemAt(event.pos())
        if item and "position" in item.data(Qt.UserRole):
            row = item.data(Qt.UserRole)
            menu = QMenu()
            delete = menu.addAction("从最近观看中移除")
            if menu.exec(event.globalPos()) is delete:
                self.remove.emit(row)

    def keyPressEvent(self, event):
        item = self.currentItem()
        if item:
            row = item.data(Qt.UserRole)
            if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                self.chosen.emit(row)
                return
            if event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and "position" in row:
                self.remove.emit(row)
                return
        super().keyPressEvent(event)
