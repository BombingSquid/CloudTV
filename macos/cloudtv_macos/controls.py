"""Qt controls shared by the catalogue, detail and current playback views."""

from html import escape

from PySide6.QtCore import Qt, QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QSlider,
    QTextEdit, QVBoxLayout, QWidget,
)

from .catalog import Cover, Posters, time_text


def label(text="", name="") -> QLabel:
    view = QLabel(objectName=name)
    view.setTextFormat(Qt.PlainText)
    view.setText(text)
    return view


def button(text, callback, kind="") -> QPushButton:
    view = QPushButton(text, objectName=kind)
    view.setCursor(Qt.PointingHandCursor)
    view.setFocusPolicy(Qt.StrongFocus)
    view.clicked.connect(lambda: callback())
    return view


def combo(name: str) -> QComboBox:
    picker = QComboBox()
    picker.setAccessibleName(name)
    picker.setMinimumContentsLength(7)
    picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    return picker


class _SourceList(QListWidget):
    confirmed = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not event.isAutoRepeat() and self.currentItem():
                self.confirmed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class Detail(QScrollArea):
    back = Signal()
    fetch = Signal()
    play = Signal(bool)

    def __init__(self, posters: Posters):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        panel = QWidget()
        self.setWidget(panel)
        body = QVBoxLayout(panel)
        body.setContentsMargins(30, 20, 30, 22)
        body.setSpacing(14)
        self.meta = {}
        self.back_button = button("返回列表", self.back.emit, "secondary")
        self.cover = Cover(posters)
        self.title = label(name="title")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.subtitle = label(name="muted")
        self.description = QTextEdit(readOnly=True, objectName="description")
        self.description.setFixedHeight(84)
        self.description.setFrameShape(QFrame.NoFrame)
        self.description.document().setDocumentMargin(0)
        self.season = combo("选择季")
        self.episode = combo("选择集")
        self.season.currentIndexChanged.connect(self._season_changed)
        self.episode.currentIndexChanged.connect(lambda: self.fetch.emit())
        self.pickers = QWidget()
        pickers = QHBoxLayout(self.pickers)
        pickers.setContentsMargins(0, 0, 0, 0)
        pickers.addWidget(self.season)
        pickers.addWidget(self.episode, 1)

        about = QHBoxLayout()
        about.setSpacing(24)
        about.addWidget(self.cover, 0, Qt.AlignTop)
        info = QVBoxLayout()
        info.setSpacing(10)
        title_row = QHBoxLayout()
        title_row.addWidget(self.back_button)
        title_row.addWidget(self.title, 1)
        title_row.addWidget(self.subtitle)
        info.addLayout(title_row)
        info.addWidget(self.description)
        info.addWidget(self.pickers)
        info.addStretch()
        about.addLayout(info, 1)
        body.addLayout(about)

        heading = QHBoxLayout()
        self.status = label("夸克网盘", "heading")
        self.refresh = button("重新查源", self.fetch.emit, "secondary")
        heading.addWidget(self.status)
        heading.addStretch()
        heading.addWidget(self.refresh)
        body.addLayout(heading)
        self.sources = _SourceList(objectName="sources")
        self.sources.setAccessibleName("夸克片源")
        self.sources.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sources.setMinimumHeight(80)
        self.sources.setTextElideMode(Qt.ElideMiddle)
        # A single click only selects a version, even on systems that activate
        # list items immediately. Starting a transfer needs an explicit action.
        self.sources.itemDoubleClicked.connect(lambda: self.play.emit(False))
        self.sources.confirmed.connect(lambda: self.play.emit(False))
        body.addWidget(self.sources, 1)
        actions = QHBoxLayout()
        tip = label("播放时保存到夸克网盘的 TVCloud 目录，不自动清理。", "muted")
        actions.addWidget(tip, 1)
        self.restart = button("从头播放", lambda: self.play.emit(True), "secondary")
        self.watch = button("转存并播放", lambda: self.play.emit(False), "primary")
        actions.addWidget(self.restart)
        actions.addWidget(self.watch)
        body.addLayout(actions)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.height() < 550
        self.cover.setFixedSize(*((72, 108) if compact else (136, 204)))
        self.description.setVisible(not compact)
        body = self.widget().layout()
        margin = 10 if compact else 20
        body.setContentsMargins(30, margin, 30, margin)
        body.setSpacing(8 if compact else 14)

    def set_meta(self, meta: dict, season: int, episode: int):
        self.meta = meta
        self.cover.row = meta
        self.cover.update()
        self.cover.posters.request([meta.get("poster", "")], retry=True)
        self.title.setText(meta["name"])
        self.title.setToolTip(escape(meta["name"] + "\n" + meta.get("description", "")))
        series = meta["type"] == "series"
        self.subtitle.setText("   ·   ".join(filter(None, [meta.get("year"), "剧集" if series else "电影"])))
        self.description.setPlainText(meta.get("description") or "暂时没有简介。")
        self.pickers.setVisible(series)
        seasons = sorted({v["season"] for v in meta.get("videos", [])}, key=lambda s: (s == 0, s))
        with QSignalBlocker(self.season):
            self.season.clear()
            for number in seasons:
                self.season.addItem(f"第 {number} 季" if number else "特别篇", number)
            self.season.setCurrentIndex(max(0, self.season.findData(season)))
        self._season_changed(episode=episode)
        self.verticalScrollBar().setValue(0)

    def _season_changed(self, _index=0, *, episode=-1):
        with QSignalBlocker(self.episode):
            self.episode.clear()
            for video in self.meta.get("videos", []):
                if video["season"] == self.season.currentData():
                    number = video["episode"]
                    title = video.get("title") or ""
                    self.episode.addItem(f"第 {number} 集   {title}".strip(), number)
            self.episode.setCurrentIndex(max(0, self.episode.findData(episode)))
        self.fetch.emit()

    def selection(self):
        if self.meta["type"] == "movie":
            return -1, -1
        return self.season.currentData(), self.episode.currentData()

    def clear_sources(self, message: str, *, enable_refresh=True):
        self.sources.clear()
        self.status.setText(message)
        self.refresh.setEnabled(enable_refresh)
        self.watch.setEnabled(False)
        self.restart.hide()
        self.watch.setText("转存并播放")

    def set_sources(self, sources: list[dict], recent: dict | None):
        self.clear_sources("没有找到夸克片源" if not sources else f"夸克片源   ·   {len(sources)} 个版本")
        if not sources:
            return
        selected = 0
        for index, source in enumerate(sources):
            size = source.get("size") or 0
            size_label = f"{size / 2 ** 30:.2f} GiB" if size >= 2 ** 30 else f"{size / 2 ** 20:.1f} MiB"
            tags = [source.get("resolution"), size_label if size else ""]
            tags.extend(tag.strip() for tag in (source.get("label") or "").split("·"))
            summary = "   ·   ".join(dict.fromkeys(filter(None, tags)))
            name = " ".join(source["name"].split())
            item = QListWidgetItem(f"{summary}\n{name}" if summary else name)
            item.setToolTip(escape(name))
            item.setData(Qt.UserRole, source)
            self.sources.addItem(item)
            if recent and recent["source"] == source["id"]:
                selected = index
        self.sources.setCurrentRow(selected)

    def set_resume(self, recent, active):
        resume = recent and not recent["finished"] and recent["position"] > 0
        self.watch.setEnabled(not active)
        self.restart.setVisible(bool(resume))
        if active:
            self.watch.setText("当前片源")
        elif resume:
            self.watch.setText("继续播放  " + time_text(recent["position"]))
        else:
            self.watch.setText("转存并播放")


class PlaybackBar(QFrame):
    subtitle = Signal()
    details = Signal()

    def __init__(self, player):
        super().__init__(objectName="playback")
        self.title = label(name="playingTitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.time = label(name="muted")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setAccessibleName("播放进度")
        self.slider.setSingleStep(5)
        self.slider.setPageStep(30)
        self.slider.sliderReleased.connect(lambda: player.seek(self.slider.value()))
        self.slider.valueChanged.connect(lambda x: None if self.slider.isSliderDown() else player.seek(x))
        self.toggle = button("暂停", player.pause)
        self.episodes = button("选集", self.details.emit)
        self.delay = QDoubleSpinBox()
        self.delay.setAccessibleName("字幕时间偏移")
        self.delay.setRange(-3600, 3600)
        self.delay.setDecimals(2)
        self.delay.setSingleStep(0.1)
        self.delay.setSuffix(" 秒")
        self.delay.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.delay.setAlignment(Qt.AlignCenter)
        self.delay.setKeyboardTracking(False)
        self.delay.setToolTip("字幕太早就调大，太晚就调小")
        self.delay.valueChanged.connect(player.subtitle_delay)
        self.subtitle_button = button("本地字幕", self.subtitle.emit)
        player.subtitleLoaded.connect(self._subtitle_loaded)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 10, 26, 12)
        position = QHBoxLayout()
        position.addWidget(self.title, 2)
        position.addWidget(self.slider, 3)
        position.addWidget(self.time)
        layout.addLayout(position)
        controls = QHBoxLayout()
        controls.addWidget(self.toggle)
        controls.addWidget(button("全屏", player.fullscreen))
        controls.addWidget(self.episodes)
        self.stop = button("停止", player.stop)
        controls.addWidget(self.stop)
        controls.addStretch()
        controls.addWidget(self.subtitle_button)
        controls.addWidget(button("开关字幕", player.toggle_subtitle))
        controls.addWidget(label("字幕偏移", "muted"))
        earlier = button("−", self.delay.stepDown)
        earlier.setAccessibleName("字幕提前 0.1 秒")
        controls.addWidget(earlier)
        controls.addWidget(self.delay)
        later = button("+", self.delay.stepUp)
        later.setAccessibleName("字幕延后 0.1 秒")
        controls.addWidget(later)
        layout.addLayout(controls)
        self.hide()

    def _subtitle_loaded(self, name):
        self.subtitle_button.setText("更换字幕")
        self.subtitle_button.setToolTip(escape(name))

    def begin(self, title: str, series: bool):
        self.title.setText(title)
        self.title.setToolTip(escape(title))
        self.toggle.setText("暂停")
        self.subtitle_button.setText("本地字幕")
        self.subtitle_button.setToolTip("选择 SRT、ASS、SSA 或 VTT 字幕")
        self.episodes.setVisible(series)
        with QSignalBlocker(self.delay):
            self.delay.setValue(0)
        self.progress(0, 0)
        self.show()

    def ready(self, enabled):
        # Stop must also work while mpv is still opening a slow stream.
        for control in self.findChildren(QPushButton):
            if control is not self.stop:
                control.setEnabled(enabled)
        self.delay.setEnabled(enabled)

    def progress(self, position, duration):
        self.time.setText(f"{time_text(position)} / {time_text(duration)}")
        if not self.slider.isSliderDown():
            with QSignalBlocker(self.slider):
                self.slider.setRange(0, int(duration))
                self.slider.setValue(int(position))
                self.slider.setEnabled(duration > 0)
