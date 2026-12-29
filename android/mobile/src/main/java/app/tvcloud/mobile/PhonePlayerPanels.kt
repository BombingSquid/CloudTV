package app.tvcloud.mobile

import kotlin.math.roundToInt
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.nuvio.tv.ui.screens.settings.SettingsPickerOption
import com.nuvio.tv.ui.screens.settings.SettingsSingleChoiceDialog
import com.nuvio.tv.data.local.NightMode
import com.nuvio.tv.domain.model.Video
import com.nuvio.tv.domain.model.Stream
import com.nuvio.tv.ui.screens.player.*
import com.nuvio.tv.ui.screens.player.autosync.AutoSyncSyncedSubtitle

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun PhonePlayerSheet(
    title: String, dismiss: () -> Unit, listState: LazyListState = rememberLazyListState(),
    header: @Composable () -> Unit = {}, content: LazyListScope.() -> Unit
) {
    ModalBottomSheet(onDismissRequest = dismiss, containerColor = SurfaceInk, contentColor = MainText,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(title, Modifier.weight(1f), style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
            IconButton(dismiss) { Icon(Icons.Default.Close, "关闭") }
        }
        header()
        LazyColumn(Modifier.fillMaxWidth(), state = listState, contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp), content = content)
    }
}

@Composable
internal fun PanelRow(
    label: String, detail: String? = null, selected: Boolean = false, enabled: Boolean = true,
    caption: String? = null, click: () -> Unit
) {
    Row(Modifier.fillMaxWidth().clickable(enabled = enabled, onClick = click).heightIn(min = 50.dp).padding(8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(label, color = if (!enabled) Subtle else MainText)
            if (!detail.isNullOrBlank()) Text(detail, color = Muted, style = MaterialTheme.typography.bodySmall)
            if (!caption.isNullOrBlank()) Text(caption, color = Subtle, style = MaterialTheme.typography.bodySmall,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        if (selected) Icon(Icons.Default.Check, "已选", tint = MainText)
    }
}

@Composable
internal fun <T> PlayerChoiceRow(title: String, options: List<SettingsPickerOption<T>>, current: T, choose: (T) -> Unit) {
    var open by rememberSaveable { mutableStateOf(false) }
    PanelRow(title, options.firstOrNull { it.value == current }?.title) { open = true }
    if (open) SettingsSingleChoiceDialog(title, options, current, { value ->
        open = false
        if (value != current) choose(value)
    }, { open = false })
}

private val offOn = listOf(SettingsPickerOption(false, "关闭"), SettingsPickerOption(true, "开启"))

@Composable
internal fun PlayerOnOffRow(title: String, current: Boolean, choose: (Boolean) -> Unit) =
    PlayerChoiceRow(title, offOn, current, choose)

@Composable
private fun PanelNote(text: String) { Text(text, Modifier.padding(8.dp), color = Muted, style = MaterialTheme.typography.bodySmall) }

@Composable
private fun PanelStep(label: String, value: String, minus: () -> Unit, plus: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(start = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        IconButton(minus) { Icon(Icons.Default.Remove, "减少$label") }
        Text(value, color = MainText)
        IconButton(plus) { Icon(Icons.Default.Add, "增加$label") }
    }
}

@Composable
internal fun PhonePlayerPanels(
    s: PlayerUiState,
    vm: PlayerViewModel,
    pickLocalSubtitle: () -> Unit,
    closeSources: () -> Unit,
) {
    val send = vm::onEvent
    val dismiss = { send(PlayerEvent.OnDismissTransientOverlay) }
    when {
        s.showSourcesPanel -> StreamSheet(s, vm, false, closeSources)
        s.showEpisodesPanel && s.showEpisodeStreams -> StreamSheet(s, vm, true) { send(PlayerEvent.OnBackFromEpisodeStreams) }
        s.showEpisodesPanel -> EpisodeSheet(s, send)
        s.showStreamInfoOverlay -> PhonePlayerSheet("片源信息", { send(PlayerEvent.OnDismissStreamInfo) }) {
            s.streamInfoData?.let { item { Column(Modifier.padding(8.dp)) { StreamInfoContent(it) } } }
            if (s.playerStatsHudButtonAvailable) item { PlayerOnOffRow("播放性能数据", s.playerStatsHudEnabled) { send(PlayerEvent.OnTogglePlayerStatsHud) } }
        }
        s.showAudioOverlay -> AudioSheet(s, send, dismiss)
        s.showSubtitleOverlay -> SubtitleSheet(s, send, pickLocalSubtitle, dismiss)
        s.showSubtitleStylePanel -> SubtitleStyleSheet(s, send)
        s.showSubtitleTimingDialog -> PhoneCuePicker(s, vm.playbackTimeline.value.currentPosition, send)
        s.showSpeedDialog -> PhonePlayerSheet("播放速度", dismiss) {
            items(PLAYBACK_SPEEDS) { speed -> PanelRow("${speed}×", selected = speed == s.playbackSpeed) { send(PlayerEvent.OnSetPlaybackSpeed(speed)) } }
        }
        s.showChaptersPanel -> {
            val position by vm.playbackTimeline.collectAsState()
            PhonePlayerSheet("章节", { send(PlayerEvent.OnDismissChaptersPanel) }) {
                itemsIndexed(s.chapters) { i, chapter -> PanelRow(chapter.title ?: "第 ${i + 1} 章", phoneTime(chapter.startMs),
                    selected = PlayerChapters.indexAt(s.chapters, position.currentPosition) == i) { send(PlayerEvent.OnSelectChapter(i)) } }
            }
        }
    }
}

@Composable
internal fun PhoneCuePicker(s: PlayerUiState, position: Long, send: (PlayerEvent) -> Unit) {
    val captured = s.subtitleAutoSyncCapturedVideoMs
    val anchor = remember(captured, s.subtitleDelayMs) {
        ((captured ?: position) - s.subtitleDelayMs).coerceAtLeast(0)
    }
    var all by remember(captured) { mutableStateOf(false) }
    val cues = remember(s.subtitleAutoSyncCues, anchor, all) {
        if (all) s.subtitleAutoSyncCues.sortedBy { it.startTimeMs }
        else selectAutoSyncVisibleCues(s.subtitleAutoSyncCues, anchor)
    }
    val nearest = remember(cues, anchor) { cues.indices.minByOrNull { kotlin.math.abs(cues[it].startTimeMs - anchor) } }
    val list = rememberLazyListState()
    LaunchedEffect(captured, nearest, all) { nearest?.let { list.scrollToItem(it) } }
    PhonePlayerSheet("按台词校准字幕", { send(PlayerEvent.OnDismissSubtitleTimingDialog) }, list, header = {
        Column(Modifier.padding(horizontal = 16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Button({ all = false; send(PlayerEvent.OnCaptureSubtitleAutoSyncTime) }) {
                    Text(if (captured == null) "记下时间" else "重新记时")
                }
                if (captured != null) Text("  ${phoneTime(captured)}", color = MainText)
                Spacer(Modifier.weight(1f))
                TextButton({ all = !all }) { Text(if (all) "附近台词" else "全部台词") }
                IconButton({ send(PlayerEvent.OnReloadSubtitleAutoSyncCues) }, enabled = !s.subtitleAutoSyncLoading) {
                    Icon(Icons.Default.Refresh, "重新加载台词")
                }
            }
            Text(s.subtitleAutoSyncError ?: s.subtitleAutoSyncStatus ?:
                if (captured == null) "听到一句台词开头时记下时间" else "选择刚才听到的台词",
                color = Muted, style = MaterialTheme.typography.bodySmall)
        }
    }) {
        itemsIndexed(cues, key = ::subtitleCueListItemKey) { index, cue ->
            PanelRow(cue.text, phoneTime(cue.startTimeMs), selected = index == nearest, enabled = captured != null) {
                send(PlayerEvent.OnApplySubtitleAutoSyncCue(cue.startTimeMs))
            }
        }
    }
}

@Composable
private fun AudioSheet(s: PlayerUiState, send: (PlayerEvent) -> Unit, dismiss: () -> Unit) {
    val tracks = s.serverAudioTracks.ifEmpty { s.audioTracks }
    PhonePlayerSheet("音轨与声音", dismiss) {
        if (tracks.isEmpty()) item { PanelNote("当前片源没有可切换的音轨") }
        items(tracks) { track -> PanelRow(track.name, track.language, track.isSelected || (s.serverAudioTracks.isEmpty() && track.index == s.selectedAudioTrackIndex)) {
            send(PlayerEvent.OnSelectAudioTrack(track.index))
        } }
        item { PanelStep("音频延迟", "${s.audioDelayMs} ms", { send(PlayerEvent.OnSetAudioDelayMs((s.audioDelayMs - AUDIO_DELAY_STEP_MS).coerceAtLeast(AUDIO_DELAY_MIN_MS))) },
            { send(PlayerEvent.OnSetAudioDelayMs((s.audioDelayMs + AUDIO_DELAY_STEP_MS).coerceAtMost(AUDIO_DELAY_MAX_MS))) }) }
        if (s.audioDelayMs != 0) item { PanelRow("重置音频延迟") { send(PlayerEvent.OnSetAudioDelayMs(0)) } }
        if (s.isAudioAmplificationAvailable) {
            item { PanelStep("音量增益", "${s.audioAmplificationDb} dB", { send(PlayerEvent.OnSetAudioAmplificationDb((s.audioAmplificationDb - 1).coerceAtLeast(AUDIO_AMPLIFICATION_MIN_DB))) },
                { send(PlayerEvent.OnSetAudioAmplificationDb((s.audioAmplificationDb + 1).coerceAtMost(AUDIO_AMPLIFICATION_MAX_DB))) }) }
            item { PlayerOnOffRow("记住音量增益", s.persistAudioAmplification) { send(PlayerEvent.OnSetPersistAudioAmplification(it)) } }
        }
        if (s.isCenterMixAvailable) item { PanelStep("中置声道", "${s.centerMixLevelDb} dB", { send(PlayerEvent.OnSetCenterMixLevelDb((s.centerMixLevelDb - 1).coerceAtLeast(CENTER_MIX_LEVEL_MIN_DB))) },
            { send(PlayerEvent.OnSetCenterMixLevelDb((s.centerMixLevelDb + 1).coerceAtMost(CENTER_MIX_LEVEL_MAX_DB))) }) }
        if (s.isNightModeAvailable) item {
            PanelNote("夜间模式")
            val modes = NightMode.entries
            FilterStrip(listOf("关闭", "轻度", "中度", "强"), modes.indexOf(s.nightMode)) { send(PlayerEvent.OnSetNightMode(modes[it])) }
        }
    }
}

@Composable
internal fun PhoneSubtitleDelay(s: PlayerUiState, send: (PlayerEvent) -> Unit) {
    val offset = s.subtitleDelayMs
    var drag by remember { mutableStateOf<Float?>(null) }
    Column(Modifier.widthIn(max = 520.dp).fillMaxWidth(0.94f)
        .background(SurfaceInk.copy(alpha = 0.96f), RoundedCornerShape(18.dp)).verticalScroll(rememberScrollState()).padding(horizontal = 12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("字幕微调", color = MainText, modifier = Modifier.weight(1f), fontWeight = FontWeight.SemiBold)
            TextButton({ send(PlayerEvent.OnResetSubtitleDelay()) }, enabled = offset != 0) {
                Text("重置", color = if (offset == 0) Subtle else MainText)
            }
            if (s.selectedAddonSubtitle != null && !s.isLive && s.subtitleTimingUndoUrl == null) {
                TextButton({ send(PlayerEvent.OnShowSubtitleTimingDialog) }) { Text("按台词校准", color = MainText) }
            }
            TextButton({ send(PlayerEvent.OnHideSubtitleDelayOverlay) }) { Text("完成", color = MainText) }
        }
        Text("字幕太早选延后，太晚选提前", color = Muted, style = MaterialTheme.typography.bodySmall)
        Slider(
            modifier = Modifier.semantics {
                contentDescription = "字幕微调"
                stateDescription = subtitleOffsetLabel(drag?.toLong() ?: offset.toLong())
            },
            value = drag ?: offset.toFloat(),
            onValueChange = { drag = it },
            onValueChangeFinished = {
                drag?.let { send(PlayerEvent.OnAdjustSubtitleDelay(it.toInt() - offset)) }
                drag = null
            },
            valueRange = SUBTITLE_DELAY_MIN_MS.toFloat()..SUBTITLE_DELAY_MAX_MS.toFloat(),
            colors = SliderDefaults.colors(thumbColor = MainText, activeTrackColor = MainText, inactiveTrackColor = Subtle)
        )
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically) {
            TextButton({ send(PlayerEvent.OnAdjustSubtitleDelay(-50)) }, enabled = offset > SUBTITLE_DELAY_MIN_MS) {
                Text("提前 0.05 秒", color = if (offset > SUBTITLE_DELAY_MIN_MS) MainText else Subtle)
            }
            Text(subtitleOffsetLabel(drag?.toLong() ?: offset.toLong()), color = MainText, fontWeight = FontWeight.Bold)
            TextButton({ send(PlayerEvent.OnAdjustSubtitleDelay(50)) }, enabled = offset < SUBTITLE_DELAY_MAX_MS) {
                Text("延后 0.05 秒", color = if (offset < SUBTITLE_DELAY_MAX_MS) MainText else Subtle)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SubtitleSheet(s: PlayerUiState, send: (PlayerEvent) -> Unit, pickLocalSubtitle: () -> Unit, dismiss: () -> Unit) {
    val tracks = s.serverSubtitleTracks.ifEmpty { s.subtitleTracks }
    val selected = if (s.serverSubtitleTracks.isEmpty()) s.selectedSubtitleTrackIndex else tracks.firstOrNull { it.isSelected }?.index ?: -1
    val pending = s.pendingSubtitleChoice ?: s.loadingSidecarSubtitle
    val active = s.selectedAddonSubtitle?.takeUnless { it == pending }
    val languages = rememberSubtitleLanguages(tracks, selected, s.subtitleChoices, active, pending,
        s.failedSubtitleChoice, s.editableSubtitleStyle, s.installedSubtitleAddonOrder)
    val current = languages.firstNotNullOfOrNull { it.selected }
    var browsing by rememberSaveable { mutableStateOf<String?>(null) }
    val language = languages.browsing(browsing)
    val synced by AutoSyncSyncedSubtitle.url.collectAsState()
    val alignment = subtitleAlignmentControl(
        active?.url?.takeIf { !s.isLive && pending == null }, s.subtitleTimingPendingUrl, s.subtitleTimingUndoUrl,
        s.originalSubtitleTimingUrl, synced, s.subtitleTimingMessage
    )
    val short = androidx.compose.ui.platform.LocalConfiguration.current.screenHeightDp < 480
    ModalBottomSheet(onDismissRequest = dismiss, containerColor = SurfaceInk, contentColor = MainText,
        dragHandle = null, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxHeight(if (short) 1f else .8f).padding(horizontal = 12.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("字幕", Modifier.weight(1f).padding(start = 4.dp),
                    style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                TextButton(pickLocalSubtitle) { Text("选择本地字幕", color = MainText) }
                if (current != null || pending != null) {
                    TextButton({ send(PlayerEvent.OnDisableSubtitles) }) { Text("关闭字幕", color = MainText) }
                }
                IconButton(dismiss) { Icon(Icons.Default.Close, "关闭面板") }
            }
            Text(current?.let { "当前 · ${it.summary}" } ?: "字幕已关闭", Modifier.padding(start = 4.dp),
                style = MaterialTheme.typography.bodySmall, color = if (current == null) Muted else OkColor,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween) {
                SubtitleAction(when {
                    s.isLoadingAddonSubtitles -> "搜索中…"
                    s.addonSubtitlesError != null -> "重试搜索"
                    else -> "在线搜索"
                }, enabled = !s.isLoadingAddonSubtitles) { send(PlayerEvent.OnSearchOnlineSubtitles) }
                if (alignment != null) {
                    SubtitleAction(alignment.label, enabled = alignment.event != null) { alignment.event?.let(send) }
                    if (alignment.offerDialogue) SubtitleAction("按台词校准") { send(PlayerEvent.OnShowSubtitleTimingDialog) }
                }
                if (current != null) SubtitleAction("手动微调") { send(PlayerEvent.OnShowSubtitleDelayOverlay) }
                SubtitleAction("样式与位置") { send(PlayerEvent.OnOpenSubtitleStylePanel) }
            }
            val notice = when {
                pending != null -> "正在加载 · ${pending.panelTitle()}"
                s.failedSubtitleChoice != null -> "加载失败，点按版本重试"
                s.isLoadingAddonSubtitles -> null
                s.subtitleTimingMessage != null && alignment != null -> alignment.status
                s.addonSubtitlesError != null -> s.addonSubtitlesError
                alignment != null && alignment.event !is PlayerEvent.OnAlignCurrentSubtitle -> alignment.status
                else -> s.subtitleTimingMessage
            }
            if (!notice.isNullOrBlank() || s.subtitleDelayMs != 0) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(notice.orEmpty(), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall,
                        color = if (s.failedSubtitleChoice != null || s.addonSubtitlesError != null) WarnColor else Muted,
                        maxLines = 2, overflow = TextOverflow.Ellipsis)
                    if (s.subtitleDelayMs != 0) TextButton({ send(PlayerEvent.OnResetSubtitleDelay(false)) }) {
                        Text("${subtitleOffsetLabel(s.subtitleDelayMs.toLong())} · 重置", color = MainText)
                    }
                }
            }
            HorizontalDivider(color = Border)
            if (language == null) {
                PanelNote(if (s.subtitleStyle.showOnlyPreferredLanguages) "暂无首选语言字幕" else "暂无字幕，可选择本地字幕或在线搜索")
                return@Column
            }
            val list = rememberLazyListState(languages.indexOf(language))
            Row(Modifier.fillMaxSize(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(Modifier.fillMaxWidth(.31f)) {
                    SubtitleHeading(if (s.subtitleStyle.showOnlyPreferredLanguages) "首选语言" else "语言", languages.size)
                    LazyColumn(state = list) {
                        items(languages, key = { it.key }) { group ->
                            val chosen = language == group
                            Row(Modifier.fillMaxWidth().background(if (chosen) MainText else Color.Transparent, RoundedCornerShape(12.dp))
                                .semantics { this.selected = chosen }.clickable { browsing = group.key }
                                .heightIn(min = 48.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                                Text(group.name, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium,
                                    color = if (chosen) Ink else MainText, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                Text(group.versions.size.toString(), style = MaterialTheme.typography.labelMedium,
                                    color = if (chosen) Ink else Muted)
                            }
                        }
                    }
                }
                Column(Modifier.weight(1f)) {
                    SubtitleHeading("${language.name}版本", language.versions.size)
                    key(language.key) {
                        val versions = rememberLazyListState(language.versions.indexOfFirst { it.selected }.coerceAtLeast(0))
                        LazyColumn(state = versions) {
                            items(language.versions, key = { it.id }) { row ->
                                val status = row.status(pending, s.failedSubtitleChoice)
                                Row(Modifier.fillMaxWidth().background(if (row.selected) OkBg else Color.Transparent, RoundedCornerShape(12.dp))
                                    .semantics { this.selected = row.selected }
                                    .clickable(enabled = row.addon == null || row.addon != pending) {
                                        row.track?.let { send(PlayerEvent.OnSelectSubtitleTrack(it.index)) }
                                        row.addon?.let { send(PlayerEvent.OnSelectAddonSubtitle(it)) }
                                    }.heightIn(min = 56.dp).padding(9.dp), verticalAlignment = Alignment.CenterVertically) {
                                    Column(Modifier.weight(1f)) {
                                        Text(row.title, maxLines = 2, overflow = TextOverflow.Ellipsis,
                                            style = MaterialTheme.typography.bodyMedium, color = MainText)
                                        Text(listOfNotNull(status, row.source, row.detail.ifEmpty { null }).joinToString(" · "),
                                            maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall,
                                            color = if (row.addon != null && row.addon == s.failedSubtitleChoice) WarnColor else Muted)
                                    }
                                    if (row.selected) Icon(Icons.Default.Check, "正在使用", tint = OkColor)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SubtitleHeading(label: String, count: Int) {
    Text("$label · $count", Modifier.padding(8.dp), color = Subtle, style = MaterialTheme.typography.labelMedium)
}

@Composable
private fun RowScope.SubtitleAction(label: String, enabled: Boolean = true, click: () -> Unit) {
    TextButton(click, Modifier.weight(1f), enabled = enabled, contentPadding = PaddingValues(horizontal = 2.dp)) {
        Text(label, color = if (enabled) MainText else Subtle, style = MaterialTheme.typography.labelMedium)
    }
}

@Composable
private fun SubtitleStyleSheet(s: PlayerUiState, send: (PlayerEvent) -> Unit) {
    val style = s.editableSubtitleStyle
    val track = s.subtitleTracks.firstOrNull { it.index == s.selectedSubtitleTrackIndex }
    val ass = s.selectedAddonSubtitle?.url?.substringBefore('?')?.let { it.endsWith(".ass", true) || it.endsWith(".ssa", true) }
        ?: listOfNotNull(track?.codec, track?.name).any { it.contains("ass", true) || it.contains("ssa", true) }
    val locked = ass && (s.useLibass || s.internalPlayerEngine == com.nuvio.tv.data.local.InternalPlayerEngine.MVP_PLAYER)
    PhonePlayerSheet("字幕样式与位置", { send(PlayerEvent.OnDismissSubtitleStylePanel) }) {
        if (locked) { item { PanelNote("当前 ASS 字幕使用文件内置样式") }; return@PhonePlayerSheet }
        item { PanelStep("字号", "${style.size}%", { send(PlayerEvent.OnSetSubtitleSize(style.size - 10)) }, { send(PlayerEvent.OnSetSubtitleSize(style.size + 10)) }) }
        item { PanelStep("垂直位置", "${style.verticalOffset}%", { send(PlayerEvent.OnSetSubtitleVerticalOffset(style.verticalOffset - 5)) },
            { send(PlayerEvent.OnSetSubtitleVerticalOffset(style.verticalOffset + 5)) }) }
        item { PlayerOnOffRow("粗体", style.bold) { send(PlayerEvent.OnSetSubtitleBold(it)) } }
        val textColor = Color(style.textColor)
        val opacity = (textColor.alpha * 100).roundToInt()
        fun setOpacity(value: Int) {
            send(PlayerEvent.OnSetSubtitleTextColor(textColor.copy(alpha = value.coerceIn(0, 100) / 100f).toArgb()))
        }
        item { PanelStep("文字透明度", "$opacity%", { setOpacity(opacity - 10) }, { setOpacity(opacity + 10) }) }
        item { ColorOptions("文字颜色", SubtitleTextColorPresets, textColor.copy(alpha = 1f).toArgb()) {
            send(PlayerEvent.OnSetSubtitleTextColor(Color(it).copy(alpha = textColor.alpha).toArgb()))
        } }
        if (s.isEditingHdrSubtitleStyle) item { PanelStep("HDR 字幕亮度", "${style.hdrBrightness}%", { send(PlayerEvent.OnSetSubtitleHdrBrightness(style.hdrBrightness - 10)) },
            { send(PlayerEvent.OnSetSubtitleHdrBrightness(style.hdrBrightness + 10)) }) }
        item { PlayerOnOffRow("描边", style.outlineEnabled) { send(PlayerEvent.OnSetSubtitleOutlineEnabled(it)) } }
        if (style.outlineEnabled) item { ColorOptions("描边颜色", SubtitleOutlineColorPresets, style.outlineColor) { send(PlayerEvent.OnSetSubtitleOutlineColor(it)) } }
        item { PanelRow("恢复默认样式") { send(PlayerEvent.OnResetSubtitleDefaults) } }
    }
}

@Composable
private fun ColorOptions(title: String, colors: List<Color>, selected: Int, set: (Int) -> Unit) {
    PanelNote(title)
    Row(Modifier.horizontalScroll(rememberScrollState())) {
        colors.forEachIndexed { i, color ->
            val names = if (colors == SubtitleTextColorPresets) listOf("白色", "银灰色", "金色", "青色", "红色", "绿色") else listOf("黑色", "白色", "青色", "红色")
            IconButton({ set(color.toArgb()) }, Modifier.semantics { contentDescription = "$title · ${names[i]}" }) {
                Box(Modifier.size(30.dp).background(color, CircleShape), contentAlignment = Alignment.Center) {
                    if (selected == color.toArgb()) Icon(Icons.Default.Check, "已选", tint = if (color == Color.Black) Color.White else Color.Black)
                }
            }
        }
    }
}

@Composable
private fun FilterStrip(labels: List<String>, index: Int, select: (Int) -> Unit) {
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        labels.forEachIndexed { i, label -> FilterChip(i == index, { select(i) }, { Text(label, color = if (i == index) Ink else MainText) },
            colors = FilterChipDefaults.filterChipColors(selectedContainerColor = MainText)) }
    }
}

@Composable
private fun EpisodeSheet(s: PlayerUiState, send: (PlayerEvent) -> Unit) {
    var details by remember { mutableStateOf<Video?>(null) }
    val video = details
    if (video != null) {
        val key = video.season to video.episode
        val watched = s.watchedEpisodeKeys.contains(key) || s.episodeWatchProgressMap[key]?.isCompleted() == true
        PhonePlayerSheet(video.title, { details = null }) {
            if (!s.blurUnwatchedEpisodes || watched) video.overview?.let { item { PanelNote(it) } }
            item { PanelRow("播放本集") { details = null; send(PlayerEvent.OnEpisodeSelected(video)) } }
            item { PanelRow("手动选择片源") { details = null; send(PlayerEvent.OnEpisodeSelected(video, manualSelection = true)) } }
        }
        return
    }
    PhonePlayerSheet("选集", { send(PlayerEvent.OnDismissEpisodesPanel) }, header = {
        s.cloudSelectionNotice?.let { Text(it, Modifier.padding(horizontal = 20.dp, vertical = 6.dp), color = MainText) }
    }) {
        if (s.episodesAvailableSeasons.isNotEmpty()) item {
            FilterStrip(s.episodesAvailableSeasons.map(::seasonLabel), s.episodesAvailableSeasons.indexOf(s.episodesSelectedSeason)) {
                send(PlayerEvent.OnEpisodeSeasonSelected(s.episodesAvailableSeasons[it]))
            }
        }
        if (s.episodes.isEmpty()) item { PanelNote(s.episodesError ?: if (s.isLoadingEpisodes) "正在载入剧集…" else "暂无可选剧集") }
        items(s.episodes) { ep ->
            val key = ep.season to ep.episode
            val watched = s.watchedEpisodeKeys.contains(key) || s.episodeWatchProgressMap[key]?.isCompleted() == true
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f)) {
                    PanelRow("第 ${ep.episode ?: "?"} 集 · ${ep.title}", if (watched) "已看" else null, ep.season == s.currentSeason && ep.episode == s.currentEpisode) {
                        send(PlayerEvent.OnEpisodeSelected(ep))
                    }
                }
                IconButton({ details = ep }) { Icon(Icons.Default.MoreHoriz, "剧集详情") }
            }
        }
    }
}

@Composable
private fun StreamSheet(s: PlayerUiState, vm: PlayerViewModel, episode: Boolean, dismiss: () -> Unit) {
    val send = vm::onEvent
    val rows = if (episode) s.episodeFilteredStreams else s.sourceFilteredStreams
    val chips = if (episode) s.episodeSourceChips else s.sourceChips
    val addons = ((if (episode) s.episodeAvailableAddons else s.sourceAvailableAddons) + chips.map { it.name }).distinct()
    val filter = if (episode) s.episodeSelectedAddonFilter else s.sourceSelectedAddonFilter
    val error = if (episode) s.episodeStreamsError else s.sourceStreamsError
    val loading = if (episode) s.isLoadingEpisodeStreams else s.isLoadingSourceStreams
    val context = LocalContext.current
    var details by remember { mutableStateOf<Stream?>(null) }
    val active = remember(rows, s.currentStreamUrl, s.currentStreamInfoHash, s.currentStreamFileIdx, episode) {
        if (episode) -1 else findCurrentStreamIndex(rows, s.currentStreamInfoHash, s.currentStreamFileIdx, s.currentStreamAddonName,
            s.currentStreamUrl, s.currentStreamName, s.currentStreamDescription, vm.playerStreamFilename())
    }
    val keys = remember(rows) {
        val seen = mutableMapOf<String, Int>()
        rows.map { stream ->
            val id = stream.stableKey()
            val count = seen[id] ?: 0
            seen[id] = count + 1
            stream.stableKey(count)
        }
    }
    val detail = details
    if (detail != null) {
        val size = detail.behaviorHints?.videoSize?.let { android.text.format.Formatter.formatFileSize(context, it) }
        val meta = parseTvStreamCardMeta(detail, "未知版本", size)
        PhonePlayerSheet("片源详情", { details = null }) {
            item { PanelNote(meta.fileName) }
            item { PanelNote(listOf(detail.addonName, meta.format.label, meta.playback, meta.facts, meta.details).filter(String::isNotBlank).joinToString("\n")) }
        }
        return
    }
    PhonePlayerSheet(if (episode) "选择本集片源" else "切换片源", dismiss, header = {
        s.cloudSelectionNotice?.let { Text(it, Modifier.padding(horizontal = 20.dp, vertical = 6.dp), color = MainText) }
    }) {
        item { PanelRow("刷新片源", error) { send(if (episode) PlayerEvent.OnReloadEpisodeStreams else PlayerEvent.OnReloadSourceStreams) } }
        if (addons.isNotEmpty()) item {
            FilterStrip(listOf("全部") + addons, addons.indexOf(filter) + 1) { index ->
                val name = addons.getOrNull(index - 1)
                send(if (episode) PlayerEvent.OnEpisodeAddonFilterSelected(name) else PlayerEvent.OnSourceAddonFilterSelected(name))
            }
        }
        itemsIndexed(rows, key = { i, _ -> keys[i] }) { i, stream ->
            val size = stream.behaviorHints?.videoSize?.takeIf { s.showFileSizeBadges && it > 0 }?.let { android.text.format.Formatter.formatFileSize(context, it) }
            val meta = remember(stream, size) { parseTvStreamCardMeta(stream, "未知版本", size) }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f)) { PanelRow(meta.format.label.ifBlank { meta.fileName },
                    listOf(stream.addonName, meta.playback, meta.facts).filter(String::isNotBlank).joinToString(" · "),
                    selected = i == active, caption = meta.fileName.takeIf { meta.format.label.isNotBlank() && it != meta.format.label }) {
                    send(if (episode) PlayerEvent.OnEpisodeStreamSelected(stream) else PlayerEvent.OnSourceStreamSelected(stream))
                } }
                IconButton({ details = stream }) { Icon(Icons.Default.Info, "片源详情") }
            }
            if (stream.badges.isNotEmpty()) PlayerBadges(stream.badges)
            if (!episode && i == rows.lastIndex) LaunchedEffect(rows.size, filter) { vm.controller.expandSourceFilteredStreamsIfNeeded() }
        }
        if (loading || (rows.isEmpty() && error == null)) item { PanelNote(if (loading) "正在查找片源…" else "没有找到可用片源") }
    }
}
