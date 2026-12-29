"""CloudTV desktop window. All network work runs off the Qt GUI thread."""

from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path
import threading
import time

from PySide6.QtCore import QCoreApplication, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLineEdit, QMainWindow,
    QMessageBox, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from . import ROOT
from .catalog import Catalog, Posters, episode_text
from .controls import Detail, PlaybackBar, button, label
from .history import History, identity
from .service import LoginRequired, ServiceError
from .style import STYLE


class MainWindow(QMainWindow):
    _reply = Signal(object, object)

    def __init__(self, service, player, data_dir: Path):
        super().__init__()
        self.service, self.player = service, player
        self.history = History(data_dir)
        self._executor = ThreadPoolExecutor(4, thread_name_prefix="catalog")
        self._pending = None
        self._closing = False
        self._reply.connect(self._received, Qt.QueuedConnection)
        self._mode, self._query = "movie", ""
        self._playing = None
        self._started = False
        self._remember = True
        self._last_save = 0
        self._recent_error = False
        self._action = None
        self._notice_timer = QTimer(self, singleShot=True, interval=5000)
        self.setWindowTitle("CloudTV")
        self.resize(1170, 780)
        self.setMinimumSize(800, 540)
        root = QWidget(objectName="shell")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._header())
        layout.addWidget(self._banner())
        self.posters = Posters(data_dir, self)
        self.pages = QStackedWidget()
        self.browse = self._browse_page()
        self.detail = Detail(self.posters)
        self.pages.addWidget(self.browse)
        self.pages.addWidget(self.detail)
        layout.addWidget(self.pages, 1)
        self.bar = PlaybackBar(player)
        layout.addWidget(self.bar)
        root.setStyleSheet(STYLE)
        self.catalog.chosen.connect(self._choose)
        self.catalog.remove.connect(self._remove)
        self.detail.back.connect(self._back)
        self.detail.fetch.connect(self._fetch_sources)
        self.detail.play.connect(self._play_source)
        self.detail.sources.currentRowChanged.connect(self._source_changed)
        self.bar.subtitle.connect(self._subtitle)
        self.bar.details.connect(self._pick_episode)
        player.started.connect(self._on_started)
        player.progress.connect(self._progress)
        player.paused.connect(self._pause_changed)
        player.finished.connect(self._finished)
        player.stopped.connect(self._stop)
        player.error.connect(self._player_error)
        player.notice.connect(self._notice)
        self._shortcuts()
        QCoreApplication.instance().aboutToQuit.connect(self._shutdown)
        self._update_login()
        self._load()

    def _header(self):
        header = QFrame(objectName="header")
        row = QHBoxLayout(header)
        row.setContentsMargins(26, 15, 26, 15)
        row.setSpacing(9)
        logo = label("CloudTV")
        image = QPixmap(str(ROOT / "assets" / "wordmark.png"))
        if not image.isNull():
            logo.setFixedSize(118, 25)
            logo.setScaledContents(True)
            logo.setPixmap(image)
            logo.setAccessibleName("CloudTV")
        row.addWidget(logo)
        row.addSpacing(10)
        self.nav = {}
        for key, title in [("movie", "电影"), ("series", "剧集"), ("history", "最近观看")]:
            tab = button(title, lambda mode=key: self._load(mode), "nav")
            tab.setCheckable(True)
            self.nav[key] = tab
            row.addWidget(tab)
        row.addStretch()
        self.search = QLineEdit(placeholderText="搜索电影或剧集")
        self.search.setAccessibleName("搜索电影或剧集")
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(80)
        self.search.setMinimumWidth(158)
        self.search.setMaximumWidth(320)
        self.search.returnPressed.connect(self._search)
        row.addWidget(self.search, 2)
        row.addWidget(button("打开本地", self._open_local, "secondary"))
        self.account = button("", self._account, "secondary")
        row.addWidget(self.account)
        return header

    def _banner(self):
        self.banner = QFrame(objectName="banner")
        row = QHBoxLayout(self.banner)
        row.setContentsMargins(30, 6, 30, 6)
        self.message = label()
        self.message.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.message.setWordWrap(True)
        row.addWidget(self.message, 1)
        self.action = button("", self._run_action, "link")
        row.addWidget(self.action)
        self.dismiss = button("关闭", self._clear_message, "link")
        row.addWidget(self.dismiss)
        self._notice_timer.timeout.connect(self._clear_message)
        self.banner.hide()
        return self.banner

    def _browse_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(22, 20, 22, 0)
        heading = QHBoxLayout()
        heading.setContentsMargins(8, 0, 8, 5)
        self.heading = label(name="title")
        heading.addWidget(self.heading)
        self.count = label(name="muted")
        heading.addWidget(self.count)
        heading.addStretch()
        self.clear = button("清空记录", self._clear_history, "secondary")
        heading.addWidget(self.clear)
        self.refresh = button("刷新", self._load, "secondary")
        heading.addWidget(self.refresh)
        layout.addLayout(heading)
        self.catalog = Catalog(self.posters)
        layout.addWidget(self.catalog)
        self.empty = label(name="muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty, 1)
        return page

    def _shortcuts(self):
        def focus_search():
            self.search.setFocus()
            self.search.selectAll()

        for keys, callback in [
            ("Ctrl+K", focus_search), ("Ctrl+F", focus_search), ("Ctrl+O", self._open_local),
            ("Ctrl+Shift+O", self._subtitle), ("Esc", self._escape), ("Ctrl+W", self.close),
            ("Ctrl+1", self.nav["movie"].click), ("Ctrl+2", self.nav["series"].click),
            ("Ctrl+3", self.nav["history"].click),
        ]:
            action = QAction(self)
            action.setShortcut(QKeySequence(keys))
            action.triggered.connect(lambda checked=False, run=callback: run())
            self.addAction(action)

    def _escape(self):
        if self._pending:
            self._cancel_request()
        elif self.search.hasFocus():
            self.search.clearFocus()
        elif self.pages.currentWidget() is self.detail:
            self._back()
        else:
            self._clear_message()

    def _message(self, text, title="", callback=None, *, busy=False):
        self._notice_timer.stop()
        self.message.setText(text)
        self.action.setText(title)
        self.action.setVisible(bool(callback))
        self._action = callback
        self.dismiss.setVisible(not busy)
        self.banner.show()

    def _run_action(self):
        if self._action:
            self._action()

    def _clear_message(self):
        self._notice_timer.stop()
        self._action = None
        self.banner.hide()

    def _notice(self, text):
        if not self._pending:
            self._message(text)
            self._notice_timer.start()

    def _cancel_request(self):
        if self._pending:
            self._pending[0].set()
            if self.detail.isVisible() and not self.detail.sources.count():
                self.detail.status.setText("已取消查源")
            if self.browse.isVisible() and not self.catalog.count():
                self.empty.setText("已取消加载")
            self._end_request()
        self._clear_message()

    def _end_request(self):
        self._pending = None
        self.detail.setEnabled(True)
        self.detail.refresh.setEnabled(True)

    def _request(self, text, work, done, retry):
        self._cancel_request()
        cancelled = threading.Event()
        self._pending = cancelled, done, retry
        self._message(text, "取消", self._cancel_request, busy=True)

        def run():
            if cancelled.is_set():
                return
            try:
                value = work(cancelled)
            except (LoginRequired, ServiceError, CancelledError) as error:
                value = error
            except Exception:
                value = ServiceError("操作失败，请检查网络后重试")
            if not cancelled.is_set():
                self._reply.emit(cancelled, value)

        self._executor.submit(run)

    @Slot(object, object)
    def _received(self, cancelled, result):
        if self._closing or not self._pending or self._pending[0] is not cancelled:
            return
        _, done, retry = self._pending
        if isinstance(result, CancelledError):
            self._cancel_request()
            return
        self._end_request()
        self._clear_message()
        if isinstance(result, Exception):
            if self.detail.isVisible() and not self.detail.sources.count():
                self.detail.status.setText("未能加载片源")
            if self.browse.isVisible() and not self.catalog.count():
                self.empty.setText("未能加载影片")
            if isinstance(result, LoginRequired):
                self._update_login()
                self._message(str(result), "连接并重试", lambda: self._connect(retry))
            else:
                self._message(str(result), "重试", retry)
            return
        done(result)

    def _update_login(self):
        self.account.setText("断开夸克" if self.service.connected() else "连接夸克")

    def _connect(self, then=None):
        from .login import login

        try:
            connected = login(self, self.service)
        except ServiceError as error:
            self._message(str(error), "重新连接", lambda: self._connect(then))
            return
        self._update_login()
        if connected and then and not self._closing:
            then()

    def _account(self):
        if not self.service.connected():
            self._connect()
            return
        answer = QMessageBox.question(self, "断开夸克", "断开后会停止当前网盘播放，是否继续？",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        self._cancel_request()
        if self._playing and self._playing["type"] != "local":
            self.player.stop()
        self.service.logout()
        self._update_login()
        if self.pages.currentWidget() is self.detail:
            self.detail.clear_sources("已断开夸克")

    def _search(self):
        query = self.search.text().strip()
        if query:
            self._query = query
            self._load("search")

    def _load(self, mode=None):
        self._cancel_request()
        self._mode = mode or self._mode
        for key, tab in self.nav.items():
            tab.setChecked(self._mode == key)
        self.pages.setCurrentWidget(self.browse)
        self.heading.setText({"movie": "热门电影", "series": "热门剧集", "history": "最近观看",
                              "search": "搜索结果"}[self._mode])
        self.search.setText(self._query if self._mode == "search" else "")
        self.clear.setVisible(self._mode == "history")
        self.refresh.setVisible(self._mode != "history")
        self.catalog.clear()
        self.posters.request([])
        self.count.clear()
        find = QKeySequence("Ctrl+K").toString(QKeySequence.NativeText)
        local = QKeySequence("Ctrl+O").toString(QKeySequence.NativeText)
        self.empty.setText(f"{find}  搜索影片      ·      {local}  打开本地视频")
        self.empty.show()
        self.catalog.hide()
        if self._mode == "history":
            self._show_items(self.history.items)
            return
        service, query, kind = self.service, self._query, self._mode
        self._request("正在搜索…" if kind == "search" else "正在加载影片…",
                      lambda _: service.search(query) if kind == "search" else service.discover(kind),
                      self._show_items, self._load)

    def _show_items(self, rows):
        self.empty.setText("还没有观看记录" if self._mode == "history" else "没有找到影片，试试其他关键词")
        self.empty.setVisible(not rows)
        self.catalog.setVisible(bool(rows))
        self.clear.setEnabled(bool(rows))
        self.catalog.set_items(rows)
        self.count.setText(f"  {len(rows)} 部" if self._mode != "history" else f"  {len(rows)} 条")
        submitted = self._mode == "search" and self.search.text().strip() == self._query
        if rows and (not self.search.hasFocus() or submitted):
            self.catalog.setFocus()

    def _back(self):
        self._cancel_request()
        self.pages.setCurrentWidget(self.browse)
        if self._mode == "history":
            self._show_items(self.history.items)
        self.catalog.setFocus()

    def _choose(self, row: dict):
        if row["type"] == "local":
            self._play_file(row["id"])
            return
        kind, key = row["type"], row["id"]
        previous = next((r for r in self.history.items if r["type"] == kind and r["id"] == key), {})
        chosen = row if "season" in row else previous

        def open_detail(meta):
            self.pages.setCurrentWidget(self.detail)
            self.detail.set_meta(meta, chosen.get("season", -1), chosen.get("episode", -1))
            self.detail.back_button.setFocus()

        service = self.service
        self._request("正在加载详情…", lambda _: service.details(kind, key), open_detail, lambda: self._choose(row))

    def _selected(self):
        season, episode = self.detail.selection()
        meta = self.detail.meta
        return {key: meta[key] for key in ("type", "id", "name", "poster", "year")} | {
            "season": season, "episode": episode,
        }

    def _pick_episode(self):
        if not self._playing or not self.detail.isEnabled():
            return
        if (self.pages.currentWidget() is self.detail
                and self.detail.meta["id"] == self._playing["id"]
                and self.detail.meta["type"] == self._playing["type"]):
            self.detail.episode.setFocus()
            self.detail.episode.showPopup()
        else:
            self._choose(self._playing)

    def _fetch_sources(self):
        self._cancel_request()
        season, episode = self.detail.selection()
        if season is None or episode is None:
            self.detail.clear_sources("暂未找到可选集数", enable_refresh=False)
            return
        service, meta = self.service, self.detail.meta
        self.detail.clear_sources("正在查找夸克片源…", enable_refresh=False)
        self._request("正在查找片源…", lambda cancel: service.sources(meta, season, episode, cancel),
                      lambda rows: self.detail.set_sources(rows, self.history.get(self._selected())),
                      self._fetch_sources)

    def _source_changed(self):
        # A retry can transfer a file and only applies to the previous selection.
        if self._action and not self._pending:
            self._clear_message()
        self._update_source_actions()

    def _update_source_actions(self):
        selected = self.detail.sources.currentItem()
        if selected and self.pages.currentWidget() is self.detail:
            row = self._selected()
            active = (self._playing is not None and identity(self._playing) == identity(row)
                      and self._playing["source"] == selected.data(Qt.UserRole)["id"])
            self.detail.set_resume(self.history.get(row), active)

    def _play_source(self, restart=False):
        if self._pending or not self.detail.sources.currentItem():
            return
        if not self.detail.watch.isEnabled():
            if restart and self._started:
                self.player.seek(0)
            return
        if not self.player.available:
            self._notice("请先安装 mpv 播放器，然后重新打开 CloudTV。")
            return
        if not self.service.connected():
            self._connect(lambda: self._play_source(restart))
            return
        source = self.detail.sources.currentItem().data(Qt.UserRole)
        item = self._selected() | {"source": source["id"]}
        service = self.service
        self._request("正在转存并获取播放地址，取消播放后文件可能仍会保存。",
                      lambda cancel: service.play(source["ticket"], cancel),
                      lambda url: self._start(item, url, restart), lambda: self._play_source(restart))
        self.detail.setEnabled(False)

    def _open_local(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择本地视频", "", "视频 (*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.ts *.m2ts *.flv *.wmv *.mpg *.mpeg)"
        )
        if path:
            self._play_file(path)

    def _play_file(self, path):
        self._cancel_request()
        if not Path(path).is_file():
            self._message("本地视频已移除或无法访问。", "重新选择", self._open_local)
            return
        self._start({"type": "local", "id": path, "name": Path(path).stem}, path, False)

    def _start(self, row, url, restart):
        self._stop()
        previous = self.history.get(row)
        start = previous["position"] if previous and not previous["finished"] and not restart else 0
        self._playing = row | {"position": start, "duration": 0.0, "finished": False}
        self._started = False
        self._remember = True
        self._update_source_actions()
        self.bar.begin(self._playing_title(), row["type"] == "series")
        self.bar.ready(False)
        self.player.play(url, self._playing_title(), start)

    def _playing_title(self):
        return f"{self._playing['name']}  {episode_text(self._playing)}".strip()

    def _on_started(self):
        if self._playing:
            self._started = True
            self.bar.ready(True)
            self._save_position()

    def _subtitle(self):
        if not self._started:
            return
        item = self._playing
        path, _ = QFileDialog.getOpenFileName(self, "选择本地字幕", "", "字幕 (*.srt *.ass *.ssa *.vtt)")
        if path and item is self._playing:
            self.player.add_subtitle(path)

    def _progress(self, position, duration):
        if self._playing:
            self._playing.update(position=position, duration=duration)
            self.bar.progress(position, duration)
            if time.monotonic() - self._last_save >= 5:
                self._save_position()

    def _pause_changed(self, paused):
        self.bar.toggle.setText("继续" if paused else "暂停")
        if paused:
            self._save_position()

    def _save_position(self):
        if not self._started or not self._playing or not self._remember:
            return
        self._last_save = time.monotonic()
        try:
            self.history.record(self._playing)
        except (OSError, ValueError):
            if not self._recent_error:
                self._notice("观看记录未能保存，请检查存储空间。")
                self._recent_error = True
        if self._mode == "history" and self.pages.currentWidget() is self.browse:
            if self.history.items and not self.catalog.update_progress(self.history.items[0]):
                self._show_items(self.history.items)
        self._update_source_actions()

    def _finished(self):
        if self._playing:
            self._playing.update(finished=True, position=self._playing["duration"])
        self._stop()

    def _stop(self):
        self._save_position()
        self._playing = None
        self._started = False
        self.bar.hide()
        self._update_source_actions()

    def _player_error(self, message):
        self._stop()
        self._notice(message)

    def _remove(self, row):
        self._cancel_request()
        try:
            self.history.remove(row)
        except OSError:
            self._message("未能更新观看记录，请检查目录权限。")
            return
        if self._playing and (row is None or identity(row) == identity(self._playing)):
            self._remember = False
        self._show_items(self.history.items)

    def _clear_history(self):
        answer = QMessageBox.question(self, "清空观看记录", "将清空此设备上的观看记录，是否继续？",
                                      QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self._remove(None)

    @Slot()
    def _shutdown(self):
        if self._closing:
            return
        self._closing = True
        self._cancel_request()
        self._save_position()
        self.catalog.timer.stop()
        self.posters.request([])
        self._executor.shutdown(wait=False, cancel_futures=True)

    def closeEvent(self, event):
        self._shutdown()
        super().closeEvent(event)
