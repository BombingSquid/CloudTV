package app.tvcloud.mobile

import android.content.pm.ActivityInfo
import android.content.res.Configuration
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.nuvio.tv.data.local.InternalPlayerEngine
import com.nuvio.tv.ui.screens.settings.SettingsPickerOption
import com.nuvio.tv.ui.screens.settings.SettingsSingleChoiceDialog
import com.nuvio.tv.domain.model.StreamBadge
import com.nuvio.tv.ui.screens.player.*
import java.util.Locale

internal fun phoneTime(ms: Long): String {
    val seconds = ms.coerceAtLeast(0) / 1000
    return if (seconds >= 3600) String.format(Locale.ROOT, "%d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
        else String.format(Locale.ROOT, "%d:%02d", seconds / 60, seconds % 60)
}

@Composable
internal fun PhonePlayerControls(state: PlayerUiState, vm: PlayerViewModel, onBack: () -> Unit,
    badges: List<StreamBadge>, onClearance: (Float) -> Unit, onOpenInExternalPlayer: (() -> Unit)?) {
    val timeline by vm.playbackTimeline.collectAsState()
    val activity = LocalActivity.current
    val landscape = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
    var chooseOrientation by rememberSaveable { mutableStateOf(false) }
    if (chooseOrientation) {
        fun dismiss() { chooseOrientation = false; vm.scheduleHideControls() }
        SettingsSingleChoiceDialog("屏幕方向",
            listOf(SettingsPickerOption(true, "横屏"), SettingsPickerOption(false, "竖屏")), landscape,
            { horizontal ->
                dismiss()
                if (horizontal != landscape) activity?.requestedOrientation = if (horizontal)
                    ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE else ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
            }, ::dismiss)
    }
    val live = timeline.isLive || state.isLive
    val seek = state.seekable && !live && timeline.duration > 0
    val send = vm::onEvent
    val shade = Color.Black.copy(alpha = .84f)
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.displayCutout)) {
        Row(Modifier.align(Alignment.TopCenter).fillMaxWidth()
            .background(Brush.verticalGradient(listOf(shade, Color.Transparent))).padding(horizontal = 8.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically) {
            IconButton(onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回", tint = Color.White) }
            Column(Modifier.weight(1f)) {
                Text(state.title.ifBlank { state.contentName.orEmpty() }, color = Color.White, fontWeight = FontWeight.SemiBold,
                    maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleMedium)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (state.isHdrVideo) Text("HDR 片源", color = MainText, style = MaterialTheme.typography.labelSmall)
                    if (badges.isNotEmpty()) PlayerBadges(badges)
                }
            }
            IconButton({
                vm.controller.hideControlsJob?.cancel()
                chooseOrientation = true
            }) { Icon(Icons.Default.ScreenRotation, "屏幕方向", tint = Color.White) }
            IconButton({ send(PlayerEvent.OnShowMoreDialog) }) { Icon(Icons.Default.MoreHoriz, "更多播放选项", tint = Color.White) }
        }
        val transport: @Composable () -> Unit = {
            Row(horizontalArrangement = Arrangement.spacedBy(22.dp), verticalAlignment = Alignment.CenterVertically) {
                TransportButton(Icons.Default.FastRewind, "快退", seek) { send(PlayerEvent.OnSeekBackward) }
                FilledIconButton({ send(PlayerEvent.OnPlayPause) }, Modifier.size(60.dp), shape = CircleShape,
                    colors = IconButtonDefaults.filledIconButtonColors(containerColor = MainText, contentColor = Ink)) {
                    Icon(if (state.isPlaying) Icons.Default.Pause else Icons.Default.PlayArrow, if (state.isPlaying) "暂停" else "播放", Modifier.size(32.dp))
                }
                TransportButton(Icons.Default.FastForward, "快进", seek) { send(PlayerEvent.OnSeekForward) }
            }
        }
        if (state.showPauseOverlay && !state.isPlaying && !live) {
            val area = Modifier.fillMaxSize().padding(start = 16.dp, end = 16.dp, top = 68.dp, bottom = 112.dp)
            if (landscape) {
                Row(area, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                    PauseDetails(state, Modifier.weight(1f))
                    transport()
                }
            } else {
                Column(area, horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    PauseDetails(state, Modifier.weight(1f))
                    transport()
                }
            }
        } else Box(Modifier.align(Alignment.Center)) { transport() }
        Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().background(Brush.verticalGradient(listOf(Color.Transparent, shade, shade)))
            .onSizeChanged { onClearance(it.height.toFloat()) }.padding(horizontal = 12.dp, vertical = 4.dp)) {
            if (live) Text("直播", Modifier.padding(horizontal = 6.dp, vertical = 8.dp), color = MainText)
            else PhonePlayhead(timeline, seek, vm)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                Tool("字幕", Icons.Default.Subtitles) { send(PlayerEvent.OnShowSubtitleOverlay) }
                Tool("音轨", Icons.Default.Audiotrack) { send(PlayerEvent.OnShowAudioOverlay) }
                if (!live) Tool("${state.playbackSpeed}×", Icons.Default.Speed) { send(PlayerEvent.OnShowSpeedDialog) }
                Tool("换源", Icons.Default.SwapHoriz) { send(PlayerEvent.OnShowSourcesPanel) }
                if (state.currentEpisode != null) Tool("选集", Icons.Default.VideoLibrary) { send(PlayerEvent.OnShowEpisodesPanel) }
            }
        }
    }
    if (state.showMoreDialog) {
        fun close() = send(PlayerEvent.OnDismissMoreDialog)
        fun select(event: PlayerEvent) { close(); send(event) }
        PhonePlayerSheet("更多播放选项", ::close) {
            item {
                PlayerChoiceRow("画面比例", state.aspectOptions.map { SettingsPickerOption(it, stringResource(it.labelResId)) }, state.currentAspect) {
                    select(PlayerEvent.OnSetAspectRatio(it))
                }
            }
            if (state.chapters.isNotEmpty()) item { PanelRow("章节") { select(PlayerEvent.OnShowChaptersPanel) } }
            if (state.nextEpisode?.hasAired == true) item { PanelRow("下一集") { select(PlayerEvent.OnPlayNextEpisode) } }
            item { PanelRow("片源信息") { select(PlayerEvent.OnShowStreamInfo) } }
            if (state.playerStatsHudButtonAvailable) item { PlayerOnOffRow("播放性能数据", state.playerStatsHudEnabled) { select(PlayerEvent.OnTogglePlayerStatsHud) } }
            if (state.isTorrentStream && !state.hideTorrentStats) item { PlayerOnOffRow("磁力传输状态", state.showTorrentStats) { select(PlayerEvent.OnToggleTorrentStats) } }
            item {
                PlayerChoiceRow("播放内核", listOf(SettingsPickerOption(InternalPlayerEngine.EXOPLAYER, "ExoPlayer"),
                    SettingsPickerOption(InternalPlayerEngine.MVP_PLAYER, "MPV")), state.internalPlayerEngine) {
                    select(PlayerEvent.OnSelectInternalPlayerEngine(it))
                }
            }
            onOpenInExternalPlayer?.let { item { PanelRow("用外部播放器打开") { close(); it() } } }
            if (!state.description.isNullOrBlank()) item { Text(state.description.orEmpty(), Modifier.padding(8.dp), color = Muted, style = MaterialTheme.typography.bodySmall) }
            if (state.castMembers.isNotEmpty()) item { Text(state.castMembers.joinToString(" · ") { it.name }, Modifier.padding(8.dp), color = Muted, style = MaterialTheme.typography.bodySmall) }
        }
    }
}

@Composable
private fun PauseDetails(state: PlayerUiState, modifier: Modifier) {
    Column(modifier.fillMaxWidth().background(Color.Black.copy(alpha = .72f), RoundedCornerShape(14.dp))
        .verticalScroll(rememberScrollState()).padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(state.contentName ?: state.title, color = Color.White, fontWeight = FontWeight.Bold)
        val info = listOfNotNull(state.releaseYear, state.currentSeason?.let(::seasonLabel),
            state.currentEpisode?.let { "第 $it 集" }, state.currentEpisodeTitle).filter { it.isNotBlank() }
        if (info.isNotEmpty()) Text(info.joinToString(" · "), color = MainText)
        state.description?.takeIf { it.isNotBlank() }?.let { Text(it, color = MainText) }
        if (state.castMembers.isNotEmpty()) Text("主演 · " + state.castMembers.take(8).joinToString("、") { it.name }, color = Muted)
    }
}

@Composable
private fun PhonePlayhead(timeline: PlaybackTimelineState, seekable: Boolean, vm: PlayerViewModel) {
    val duration = timeline.duration.coerceAtLeast(0)
    var scrub by remember(duration) { mutableStateOf<Float?>(null) }
    val fraction = scrub ?: (timeline.currentPosition.toFloat() / duration.coerceAtLeast(1)).coerceIn(0f, 1f)
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(phoneTime(scrub?.let { (it * duration).toLong() } ?: timeline.currentPosition), color = Color.White, style = MaterialTheme.typography.labelMedium)
        PhoneSlider("播放进度", fraction, seekable && duration > 0, Modifier.weight(1f),
            buffered = (timeline.bufferedPosition.toFloat() / duration.coerceAtLeast(1)).coerceIn(0f, 1f),
            onStart = { vm.controller.hideControlsJob?.cancel() },
            onPreview = { scrub = it },
            onCommit = { vm.onEvent(PlayerEvent.OnSeekTo((it * duration).toLong())) },
            onFinish = { scrub = null; vm.scheduleHideControls() })
        Text(phoneTime(duration), color = Color.White, style = MaterialTheme.typography.labelMedium)
    }
}

@Composable
private fun TransportButton(icon: ImageVector, label: String, enabled: Boolean, click: () -> Unit) {
    FilledIconButton(click, Modifier.size(48.dp), enabled = enabled, colors = IconButtonDefaults.filledIconButtonColors(
        containerColor = Color.Black.copy(alpha = .56f), contentColor = Color.White)) { Icon(icon, label) }
}

@Composable
private fun RowScope.Tool(label: String, icon: ImageVector, click: () -> Unit) {
    Column(Modifier.weight(1f).clip(RoundedCornerShape(10.dp)).clickable(onClick = click).heightIn(min = 48.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Icon(icon, null, tint = Color.White, modifier = Modifier.size(20.dp))
        Text(label, color = Color.White, style = MaterialTheme.typography.labelSmall)
    }
}

@Composable
internal fun PhonePlaybackStatus(s: PlayerUiState, vm: PlayerViewModel, back: () -> Unit, retry: Boolean, reportMessage: String?) {
    val send = vm::onEvent
    if (s.error == null) {
        Row(Modifier.fillMaxWidth().windowInsetsPadding(WindowInsets.displayCutout).padding(8.dp),
            horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
            TransportButton(Icons.AutoMirrored.Filled.ArrowBack, "返回", true, back)
            FilledTonalButton({ send(PlayerEvent.OnShowSourcesPanel) }) { Text("换源") }
        }
        return
    }
    androidx.compose.foundation.lazy.LazyColumn(Modifier.fillMaxSize().background(Ink).windowInsetsPadding(WindowInsets.displayCutout),
        verticalArrangement = Arrangement.Center, contentPadding = PaddingValues(20.dp)) {
        item { Text("无法播放", color = MainText, style = MaterialTheme.typography.headlineSmall) }
        val position = vm.playbackTimeline.value.currentPosition
        if (!s.isLive && position > 0) item { Text("播放位置 · ${phoneTime(position)}", color = MainText) }
        item { Text(s.error.orEmpty(), color = Muted, modifier = Modifier.padding(vertical = 12.dp)) }
        if (retry) item { PanelRow("重试") { send(PlayerEvent.OnRetry) } }
        item { PanelRow("切换片源") { send(PlayerEvent.OnShowSourcesPanel) } }
        if (s.showSwitchToMpvErrorAction && s.internalPlayerEngine != com.nuvio.tv.data.local.InternalPlayerEngine.MVP_PLAYER)
            item { PanelRow("尝试 MPV 播放") { send(PlayerEvent.OnSwitchToMpvPlayer) } }
        item { PanelRow("报告播放问题", reportMessage, enabled = s.playbackReportState.canSubmit) { send(PlayerEvent.OnReportPlaybackIssue) } }
        item { PanelRow("返回", click = back) }
    }
}
