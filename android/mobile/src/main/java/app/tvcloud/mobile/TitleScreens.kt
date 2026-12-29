package app.tvcloud.mobile

import com.nuvio.tv.cloud.CloudLocalSources
import com.nuvio.tv.cloud.CloudDownloadFiles
import com.nuvio.tv.cloud.rememberLocalSources
import com.nuvio.tv.domain.model.Stream

import com.nuvio.tv.data.local.PlayerPreference

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Bookmark
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.outlined.BookmarkBorder
import androidx.compose.material.icons.automirrored.outlined.OpenInNew
import androidx.compose.material.icons.outlined.FileDownload
import androidx.compose.material.icons.filled.MoreHoriz
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.rememberScrollState
import kotlinx.coroutines.ensureActive
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.nuvio.tv.cloud.CloudCandidate
import com.nuvio.tv.cloud.CloudDownloadConfirmDialog
import com.nuvio.tv.cloud.CloudDownloadRequest
import com.nuvio.tv.cloud.CloudEngine
import com.nuvio.tv.cloud.CloudDrivePreferences
import com.nuvio.tv.cloud.CloudLoginActivity
import com.nuvio.tv.cloud.CloudPlaybackFailure
import com.nuvio.tv.cloud.candidates
import com.nuvio.tv.cloud.hasExternalVideoPlayer
import com.nuvio.tv.cloud.preloadIndex
import com.nuvio.tv.cloud.imdbRatingLabel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.IOException

@Composable
internal fun TitleRoute(
    ref: TitleRef, preview: Title?, favorite: Boolean, progress: List<SavedProgress>,
    sourceSeason: Int, sourceEpisode: Int, onBack: () -> Unit, onFavorite: (Title) -> Unit,
    onSources: (PlayTarget, Boolean) -> Unit, playerMode: PlayerPreference,
    onLocal: (PlayTarget, Stream) -> Unit,
    onPlay: (PlayTarget, String?, CloudCandidate, Boolean) -> Unit
) {
    var result by remember(ref) { mutableStateOf(MediaCatalog.cachedDetails(ref)?.let { Result.success(it) }) }
    var revision by remember(ref) { mutableIntStateOf(0) }
    LaunchedEffect(ref, revision) { result = attempt { MediaCatalog.details(ref) } }
    val full = result?.getOrNull()
    LaunchedEffect(ref, full?.name) {
        full?.searchMetadata?.let { CloudEngine.preloadIndex(ref.kind.api, ref.id, it) }
    }
    val detailState = rememberSaveableStateHolder()
    val episode = full?.episodes?.firstOrNull { it.season == sourceSeason && it.number == sourceEpisode }
    val title = full ?: preview
    if (sourceSeason >= 0 && title != null) {
        val recorded = progress.firstOrNull { it.target.ref == ref && it.target.season == sourceSeason &&
            it.target.episode == sourceEpisode }?.target
        val target = title.target(episode).copy(ref = ref, season = sourceSeason, episode = sourceEpisode,
            videoId = recorded?.videoId ?: if (sourceEpisode > 0) "${ref.id}:$sourceSeason:$sourceEpisode" else ref.id,
            contentLanguage = title.contentLanguage ?: recorded?.contentLanguage,
            episodeTitle = episode?.title ?: recorded?.episodeTitle.orEmpty())
        key(ref, sourceSeason, sourceEpisode) {
            SourceScreen(title, target, onBack, playerMode, onLocal, onPlay)
        }
        return
    }
    detailState.SaveableStateProvider(ref.id) {
        Box(Modifier.fillMaxSize().detailSwipeBack(onBack)) {
            if (title == null) {
                Column {
                    PhoneHeader("影片详情", onBack)
                    if (result?.isFailure == true) PageState("影片详情暂时没有加载出来", retry = { result = null; revision++ })
                    else PageState("正在载入影片详情…", loading = true)
                }
            } else {
                DetailScreen(
                    title = title,
                    ready = full != null,
                    failed = result?.isFailure == true,
                    favorite = favorite,
                    titleProgress = progress.filter { it.target.ref == title.ref },
                    back = onBack,
                    onFavorite = { onFavorite(title) },
                    onSources = onSources,
                    retry = { result = null; revision++ }
                )
            }
        }
    }
}

@Composable
private fun DetailScreen(
    title: Title, ready: Boolean, failed: Boolean, favorite: Boolean, titleProgress: List<SavedProgress>,
    back: () -> Unit, onFavorite: () -> Unit, onSources: (PlayTarget, Boolean) -> Unit, retry: () -> Unit
) {
    val series = title.ref.kind == Kind.SERIES
    val latestProgress = titleProgress.firstOrNull()
    val nav = LocalPhoneNav.current
    val seasons = remember(title.episodes) { title.episodes.map(Episode::season).distinct().sortedBy { it == 0 } }
    var season by rememberSaveable(title.ref.id, seasons.firstOrNull()) {
        mutableIntStateOf(latestProgress?.target?.season?.takeIf { it in seasons } ?: seasons.firstOrNull() ?: 1)
    }
    val episodes = remember(title.episodes, season) { title.episodes.filter { it.season == season } }
    val current = remember(title.episodes, latestProgress?.target) {
        latestProgress?.target?.let { resume ->
            title.episodes.firstOrNull { it.season == resume.season && it.number == resume.episode }
        }
    }
    LazyColumn(contentPadding = PaddingValues(bottom = 28.dp)) {
        item {
            Box(Modifier.fillMaxWidth().height(312.dp)) {
                Artwork(title.backdrop ?: title.poster, "${title.name}剧照", Modifier.fillMaxSize())
                Box(
                    Modifier.fillMaxSize().background(
                        Brush.verticalGradient(0f to Ink.copy(alpha = .28f), .36f to Color.Transparent, .70f to Ink.copy(alpha = .75f), 1f to Ink)
                    )
                )
                Box(Modifier.statusBarsPadding().padding(start = 10.dp, top = 6.dp)) {
                    IconButton(back, Modifier.clip(CircleShape).background(Ink.copy(alpha = .66f))) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回", tint = MainText)
                    }
                }
            }
            Column(Modifier.padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                EditorialTitle(title.name)
                Text(
                    listOf(title.metadata, imdbRatingLabel(title.rating))
                        .filter(String::isNotBlank).joinToString(" · "),
                    color = Muted,
                    style = MaterialTheme.typography.bodyMedium
                )
                if (!series || current != null || ready && episodes.isNotEmpty()) {
                    val playable = ready || (!series && failed)
                    val primaryTarget = current ?: episodes.firstOrNull()
                    Button(
                        { onSources(title.target(primaryTarget), false) },
                        Modifier.fillMaxWidth().heightIn(min = 50.dp),
                        enabled = playable,
                        shape = RoundedCornerShape(50),
                        colors = ButtonDefaults.buttonColors(containerColor = ActionColor, contentColor = Ink)
                    ) {
                        Icon(Icons.Filled.PlayArrow, null)
                        Spacer(Modifier.width(6.dp))
                        Text(
                            when {
                                latestProgress != null && current != null -> "继续观看第 ${current.number} 集"
                                latestProgress != null -> "继续观看"
                                else -> "播放"
                            },
                            fontWeight = FontWeight.Bold
                        )
                    }
                    TextButton({ onSources(title.target(primaryTarget), true) }, enabled = playable) {
                        Text("手动选源")
                    }
                }
                OutlinedButton(
                    onFavorite,
                    Modifier.fillMaxWidth().heightIn(min = 48.dp),
                    enabled = ready,
                    shape = RoundedCornerShape(50),
                    border = BorderStroke(1.dp, if (favorite) SelectedBorder else BorderStrong),
                    colors = ButtonDefaults.outlinedButtonColors(
                        containerColor = if (favorite) SelectedFill else Color.Transparent,
                        contentColor = MainText
                    )
                ) {
                    Icon(if (favorite) Icons.Filled.Bookmark else Icons.Outlined.BookmarkBorder, null, tint = if (favorite) ActionColor else MainText)
                    Spacer(Modifier.width(7.dp))
                    Text(if (favorite) "已加入片单收藏" else "收藏到片单", fontWeight = FontWeight.SemiBold)
                }
                TextButton({ nav.navigate(com.nuvio.tv.ui.navigation.Screen.Detail.createRoute(title.ref.id, title.ref.kind.api)) }) {
                    Text("演员、预告与更多资料", color = MainText)
                }
                if (failed) PageState("影片资料暂时不可用", retry = retry)
                else if (!ready) PageState("正在载入详情…", loading = true)
                if (title.synopsis.isNotBlank()) {
                    Text("剧情简介", Modifier.padding(top = 10.dp), style = MaterialTheme.typography.titleMedium,
                        color = MainText, fontWeight = FontWeight.Bold)
                    Text(title.synopsis, color = Muted, style = MaterialTheme.typography.bodyMedium)
                }
            }
        }
        if (series && ready) {
            item {
                Text("选集", Modifier.padding(start = 20.dp, top = 22.dp, bottom = 6.dp),
                    style = MaterialTheme.typography.titleMedium, color = MainText, fontWeight = FontWeight.Bold)
                if (seasons.isEmpty()) PageState("暂无可选剧集")
                else LazyRow(contentPadding = PaddingValues(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(seasons, key = { it }) { s ->
                        FilterChip(
                            s == season, { season = s }, { Text(seasonLabel(s)) },
                            colors = FilterChipDefaults.filterChipColors(selectedContainerColor = ActionColor, selectedLabelColor = Ink)
                        )
                    }
                }
            }
            items(episodes, key = { "${it.season}:${it.number}" }) { item ->
                val epProg = titleProgress.firstOrNull { it.target.season == item.season && it.target.episode == item.number }
                val ratio = if (epProg != null && epProg.duration > 0L) (epProg.position.toFloat() / epProg.duration).coerceIn(0f, 1f) else 0f
                val isCurrent = current?.season == item.season && current.number == item.number
                Row(
                    Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 20.dp, vertical = 4.dp)
                        .clip(PanelShape)
                        .background(if (isCurrent) CardInk else SurfaceInk)
                        .border(1.dp, if (isCurrent) SelectedBorder else Border, PanelShape)
                        .clickable { onSources(title.target(item), false) }
                        .padding(10.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Box(
                        Modifier
                            .width(108.dp)
                            .aspectRatio(16f / 9f)
                            .clip(RoundedCornerShape(8.dp))
                    ) {
                        Artwork(item.still ?: title.backdrop ?: title.poster, null, Modifier.fillMaxSize())
                        Surface(
                            Modifier.align(Alignment.TopStart).padding(4.dp),
                            shape = RoundedCornerShape(4.dp),
                            color = Ink.copy(alpha = .78f)
                        ) {
                            Text(
                                "E${item.number.toString().padStart(2, '0')}",
                                Modifier.padding(horizontal = 5.dp, vertical = 1.dp),
                                color = if (isCurrent) MainText else MainText,
                                style = MaterialTheme.typography.labelSmall,
                                fontWeight = FontWeight.Bold
                            )
                        }
                        if (ratio > 0f) LinearProgressIndicator(
                            { ratio },
                            Modifier.fillMaxWidth().height(3.dp).align(Alignment.BottomCenter),
                            color = ActionColor,
                            trackColor = Border
                        )
                    }
                    Column(Modifier.weight(1f).padding(horizontal = 12.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Text(
                            item.title,
                            color = if (isCurrent) MainText else MainText,
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis
                        )
                        Text(
                            if (ratio > 0f) "已看 ${(ratio * 100).toInt()}% · 点按继续播放" else "第 ${item.number} 集 · 点按播放",
                            color = if (ratio > 0f) ActionColor else Subtle,
                            style = MaterialTheme.typography.bodySmall
                        )
                    }
                    TextButton({ onSources(title.target(item), true) }) { Text("选源") }
                }
            }
        }
    }
}

private enum class SourceFilter(val label: String, val providerKey: String?) {
    ALL("全部", null),
    ALI("阿里云盘", "aliyun"),
    QUARK("夸克网盘", "quark"),
    MAGNET("免费磁力", "magnet");

    fun includes(candidate: CloudCandidate) = providerKey == null || candidate.provider == providerKey
}

@Composable
private fun SourceScreen(
    title: Title, target: PlayTarget, back: () -> Unit, playerMode: PlayerPreference,
    onLocal: (PlayTarget, Stream) -> Unit,
    onPlay: (PlayTarget, String?, CloudCandidate, Boolean) -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val preferences by CloudDrivePreferences.selection.collectAsState()
    var showOthers by remember(target.key, preferences) { mutableStateOf(false) }
    val selection = preferences.forSearch(showOthers)
    val filters = remember(selection) {
        val drives = listOf(SourceFilter.ALI, SourceFilter.QUARK)
            .filter { selection.onlyKey == null || it.providerKey == selection.onlyKey }
        listOf(SourceFilter.ALL) + selection.prioritize(drives) { it.providerKey } + SourceFilter.MAGNET
    }
    var selectedFilter by rememberSaveable(target.key, selection) { mutableStateOf(SourceFilter.ALL.name) }
    val filter = selectedFilter.takeIf { name -> filters.any { it.name == name } } ?: SourceFilter.ALL.name
    var revision by remember(target.key) { mutableIntStateOf(0) }
    var completeDrives by remember(target.key, revision, selection) { mutableStateOf(emptySet<String>()) }
    var expanded by remember(target.key, revision, selection) { mutableStateOf(emptySet<String>()) }
    var driveRows by remember(target.key, selection) { mutableStateOf(emptyList<CloudCandidate>()) }
    var magnetRows by remember(target.key) { mutableStateOf(emptyList<CloudCandidate>()) }
    val nav = LocalPhoneNav.current
    val torrent = remember(context) { context.phoneServices.torrents() }
    val torrentSettings by torrent.settings.collectAsState(initial = null)
    val candidates = remember(driveRows, magnetRows) { driveRows + magnetRows }
    var consent by remember(target.key) { mutableStateOf<Pair<CloudCandidate, Boolean>?>(null) }
    var magnetState by remember(target.key) { mutableStateOf<Result<Unit>?>(null) }
    var driveState by remember(target.key, selection) { mutableStateOf<Result<Unit>?>(null) }
    val state = when (filter) {
        SourceFilter.MAGNET.name -> magnetState
        SourceFilter.ALL.name -> if (magnetState == null || driveState == null) null
            else listOf(magnetState, driveState).firstOrNull { it?.isFailure == true } ?: driveState
        else -> driveState
    }
    var download by remember(target.key) { mutableStateOf<(() -> CloudDownloadRequest)?>(null) }
    val notice = remember { SnackbarHostState() }
    var openJob by remember(target.key) { mutableStateOf<kotlinx.coroutines.Job?>(null) }
    var opening by remember(target.key) { mutableStateOf(false) }
    var openingCandidate by remember(target.key) { mutableStateOf<CloudCandidate?>(null) }
    var openStage by remember(target.key) { mutableStateOf<CloudEngine.OpenSourceStage?>(null) }
    var authCancelled by remember(target.key) { mutableStateOf<String?>(null) }
    var elapsedSec by remember(target.key, revision) { mutableIntStateOf(0) }
    var failure by remember(target.key) { mutableStateOf(false) }
    var choice by remember(target.key, selection) { mutableStateOf<CloudCandidate?>(null) }
    val mediaKey = CloudLocalSources.mediaKey(target.ref.type, target.videoId, target.season, target.episode)
    val local = rememberLocalSources(mediaKey, emptyList(), revision).orEmpty()
    val downloads = if (filter == SourceFilter.ALL.name) local else emptyList()
    fun openLocal(stream: Stream) {
        if (opening) return
        opening = true
        scope.launch {
            try {
                if (withContext(Dispatchers.IO) { CloudLocalSources.isReadable(CloudDownloadFiles(context), stream) }) {
                    onLocal(target, stream)
                } else {
                    revision++
                    android.widget.Toast.makeText(context, "文件无法读取，请检查下载或存储设备", android.widget.Toast.LENGTH_SHORT).show()
                }
            } finally {
                opening = false
            }
        }
    }
    val providers = remember(candidates, preferences) {
        candidates.map(CloudCandidate::provider).toSet() + listOfNotNull(preferences.onlyKey)
    }
    var connected by remember { mutableStateOf(emptyMap<String, Boolean>()) }
    LaunchedEffect(providers, opening, revision, CloudEngine.generation()) {
        if (!opening) connected = withContext(Dispatchers.IO) {
            (providers - "magnet").associateWith(CloudEngine::isConnectedLocally)
        }
    }
    LaunchedEffect(target.key, revision, state == null) {
        if (state != null) return@LaunchedEffect
        elapsedSec = 0
        while (true) {
            delay(1_000)
            elapsedSec++
        }
    }
    fun resetOpen() {
        opening = false
        openingCandidate = null
        openStage = null
        openJob = null
    }
    fun cancelOpen() {
        openJob?.cancel()
        resetOpen()
    }
    DisposableEffect(target.key) { onDispose { openJob?.cancel() } }
    fun play(candidate: CloudCandidate, external: Boolean) {
        if (opening) return
        notice.currentSnackbarData?.dismiss()
        if (external && !hasExternalVideoPlayer(context)) {
            missingExternalPlayer(context)
            return
        }
        if (candidate.provider == "magnet") {
            if (torrentSettings?.p2pEnabled == true) onPlay(target, null, candidate, external)
            else consent = candidate to external
            return
        }
        opening = true
        openingCandidate = candidate
        openStage = CloudEngine.OpenSourceStage.CHECKING_ACCOUNT
        authCancelled = null
        failure = false
        openJob = scope.launch {
            try {
                val hint = "${target.label}（${candidate.resolution.ifBlank { "高清片源" }}）"
                attempt {
                    CloudEngine.openSource(
                        context = context,
                        provider = candidate.provider,
                        ticket = candidate.ticket,
                        resumeHint = hint,
                        onStage = { stage -> openStage = stage }
                    )
                }.fold(
                    onSuccess = { url ->
                        ensureActive()
                        if (url != null) {
                            onPlay(target, url, candidate, external)
                        } else {
                            val name = if (candidate.provider == "quark") "夸克网盘" else "阿里云盘"
                            authCancelled = "已取消${name}授权，可继续选择其他可用片源"
                        }
                    },
                    onFailure = { error ->
                        ensureActive()
                        val reason = error as? CloudPlaybackFailure
                        val message = reason?.userMessage ?: "未能打开片源，请重试或换源"
                        val refresh = reason?.refreshSources == true
                        scope.launch {
                            val action = if (refresh) "刷新片源" else "重试"
                            if (notice.showSnackbar(message, action, duration = SnackbarDuration.Long) == SnackbarResult.ActionPerformed) {
                                if (refresh) revision++ else play(candidate, external)
                            }
                        }
                    }
                )
            } finally {
                // A cancelled request may still be unwinding a blocking drive call.
                if (isActive) resetOpen()
            }
        }
    }
    androidx.activity.compose.BackHandler(openingCandidate != null) { cancelOpen() }
    download?.let { prepareRequest ->
        CloudDownloadConfirmDialog(prepareRequest, onDismiss = { download = null }, onQueued = {
            download = null
            scope.launch {
                notice.currentSnackbarData?.dismiss()
                if (notice.showSnackbar("已加入下载", "查看下载", duration = SnackbarDuration.Long) == SnackbarResult.ActionPerformed) {
                    nav.navigate(com.nuvio.tv.ui.navigation.Screen.Downloads.route)
                }
            }
        })
    }
    consent?.let { (candidate, external) ->
        AlertDialog(onDismissRequest = { consent = null }, title = { Text("使用免费磁力播放？") },
            text = { Text("启用 P2P 后，其他节点可看到你的 IP 地址。播放会消耗流量，并可能上传已下载的片段。可在播放设置中关闭 P2P 或上传。") },
            confirmButton = { TextButton(onClick = {
                consent = null
                scope.launch {
                    attempt { torrent.enableForPlayback() }
                        .onSuccess { onPlay(target, null, candidate, external) }
                        .onFailure { failure = true }
                }
            }) { Text("启用并播放") } },
            dismissButton = { TextButton(onClick = { consent = null }) { Text("取消") } })
    }
    choice?.let { candidate ->
        AlertDialog(
            onDismissRequest = { choice = null },
            containerColor = SurfaceInk,
            titleContentColor = MainText,
            textContentColor = Muted,
            title = { Text("选择播放器") },
            text = { Text("请选择这个片源的打开方式。") },
            confirmButton = {
                TextButton(onClick = { choice = null; play(candidate, true) }) { Text("外部播放器", color = MainText) }
            },
            dismissButton = {
                TextButton(onClick = { choice = null; play(candidate, false) }) { Text("内置播放器", color = MainText) }
            }
        )
    }
    LaunchedEffect(target.key, revision) {
        magnetState = null
        magnetRows = emptyList()
        magnetState = attempt { magnetRows = magnetCandidates(target) }
    }
    LaunchedEffect(target.key, revision, selection) {
        driveState = null
        driveRows = emptyList()
        failure = false
        driveState = attempt {
            withTimeoutOrNull(75_000) {
                CloudEngine.candidates(target.ref.kind.api, target.ref.id, target.season.takeIf { target.episode > 0 }, target.episode.takeIf { it > 0 },
                    selection = selection, onCompletion = { completeDrives = it }).collect { driveRows = it }
            } ?: throw IOException("Source search deadline")
        }
    }
    val counts = remember(candidates) { candidates.groupingBy(CloudCandidate::provider).eachCount() }
    val filtered = remember(candidates, filter) { candidates.filter((SourceFilter.entries.find { it.name == filter } ?: SourceFilter.ALL)::includes) }
    val shown = remember(filtered, expanded) {
        val seen = mutableMapOf<String, Int>()
        filtered.filter { row ->
            val count = seen.getOrDefault(row.provider, 0) + 1
            seen[row.provider] = count
            count <= 5 || row.provider in expanded || row.provider == "magnet"
        }
    }

    Box(Modifier.fillMaxSize()) {
        if (title.backdrop != null || title.poster != null) {
            Artwork(title.backdrop ?: title.poster, null, Modifier.fillMaxWidth().height(260.dp).alpha(.2f))
            Box(Modifier.fillMaxWidth().height(260.dp).background(Brush.verticalGradient(listOf(Color.Transparent, Ink))))
        }
        Column(Modifier.fillMaxSize()) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f)) { PhoneHeader("选择播放源", back) }
                TextButton({ nav.navigate(target.streamRoute(manualSelection = true)) }) { Text("扩展片源", color = MainText) }
            }
            LazyColumn(
                Modifier.fillMaxSize(),
                contentPadding = PaddingValues(bottom = 24.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                item {
                    Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp), verticalAlignment = Alignment.CenterVertically) {
                        Artwork(
                            title.poster, "${title.name}海报",
                            Modifier.width(82.dp).aspectRatio(2f / 3f).clip(RoundedCornerShape(10.dp)).border(1.dp, BorderStrong, RoundedCornerShape(10.dp))
                        )
                        Column(Modifier.weight(1f).padding(start = 14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(title.name, style = MaterialTheme.typography.titleLarge, color = MainText, fontWeight = FontWeight.Bold)
                            if (title.metadata.isNotBlank()) Text(title.metadata, color = Muted, style = MaterialTheme.typography.bodySmall)
                            if (target.episode > 0) SpecPill("${seasonLabel(target.season)} · 第 ${target.episode} 集", SelectedFill, MainText, SelectedBorder)
                        }
                    }
                    Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp, top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("可用片源", style = MaterialTheme.typography.titleMedium, color = MainText, fontWeight = FontWeight.Bold)
                            Text(
                                if (state == null) "正在并行检索，已返回的片源可立即点击播放" else "共 ${candidates.size + local.size} 条候选",
                                color = Subtle,
                                style = MaterialTheme.typography.labelSmall
                            )
                        }
                        IconButton(onClick = { revision++ }, enabled = state != null && !opening) {
                            Icon(Icons.Outlined.Refresh, "重新查找", tint = ActionColor)
                        }
                    }
                    LazyRow(contentPadding = PaddingValues(horizontal = 20.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        items(filters, key = { it.name }) { item ->
                            val countLabel = when (item) {
                                SourceFilter.ALL -> if (driveState == null || magnetState == null) "${item.label} ${candidates.size + local.size}…" else "${item.label} ${candidates.size + local.size}"
                                else -> {
                                    val c = counts[item.providerKey] ?: 0
                                    if (item != SourceFilter.MAGNET) {
                                        val status = when {
                                            item.providerKey in completeDrives -> "已完成"
                                            driveState == null -> "检索中"
                                            else -> "部分未完成"
                                        }
                                        "${item.label} $c · $status"
                                    } else if (c > 0) "${item.label} $c"
                                    else if ((if (item == SourceFilter.MAGNET) magnetState else driveState) == null) "${item.label} · 检索中"
                                    else "${item.label} 0"
                                }
                            }
                            FilterChip(
                                item.name == filter,
                                { selectedFilter = item.name },
                                { Text(countLabel, maxLines = 1) },
                                colors = FilterChipDefaults.filterChipColors(selectedContainerColor = ActionColor, selectedLabelColor = Ink)
                            )
                        }
                    }
                    preferences.onlyKey?.let { key ->
                        Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp)) {
                            if (connected[key] == false) TextButton(
                                enabled = !opening,
                                onClick = {
                                    scope.launch {
                                        if (CloudLoginActivity.connect(context, key, "连接后将重新查找片源")) revision++
                                    }
                                }
                            ) { Text("连接${preferences.preferred.label}", color = ActionColor) }
                            if (driveState != null && counts[key] == null) TextButton(
                                enabled = !opening, onClick = { revision++ }
                            ) { Text("重试", color = ActionColor) }
                            TextButton(enabled = !opening, onClick = { showOthers = !showOthers }) {
                                Text(if (showOthers) "仅看${preferences.preferred.label}" else "临时查看其他网盘", color = ActionColor)
                            }
                        }
                    }
                }
                items(downloads, key = { "local/${it.sourceItemId}" }) { stream ->
                    Surface(
                        { openLocal(stream) },
                        Modifier.fillMaxWidth().padding(horizontal = 20.dp), enabled = !opening,
                        shape = PanelShape, color = SurfaceInk, border = BorderStroke(1.dp, SelectedBorder)
                    ) {
                        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text("已下载 · ${stream.name.orEmpty()}", color = ActionColor)
                                Text(stream.title.orEmpty(), color = MainText)
                            }
                            Icon(Icons.Filled.PlayArrow, "内置播放", tint = ActionColor)
                        }
                    }
                }
                if (state == null) item {
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 20.dp).clip(PanelShape).background(SurfaceInk)
                            .border(1.dp, SelectedBorder, PanelShape).padding(horizontal = 14.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        CircularProgressIndicator(Modifier.size(16.dp), color = ActionColor, strokeWidth = 2.dp)
                        Text(
                            if (candidates.isEmpty()) "正在查找片源（已等待 ${elapsedSec} 秒）…"
                            else "已展示 ${shown.size} 条可用片源（可立即点播），仍在查找其他来源 · 已耗时 ${elapsedSec} 秒",
                            color = MainText,
                            style = MaterialTheme.typography.bodySmall
                        )
                    }
                }
                authCancelled?.let { notice ->
                    item {
                        Row(
                            Modifier.fillMaxWidth().padding(horizontal = 20.dp).clip(PanelShape).background(WarnBg)
                                .border(1.dp, WarnColor.copy(alpha = 0.4f), PanelShape)
                                .padding(horizontal = 14.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            Text(notice, Modifier.weight(1f), color = WarnColor, style = MaterialTheme.typography.bodySmall)
                            TextButton(onClick = { authCancelled = null }, contentPadding = PaddingValues(horizontal = 8.dp)) {
                                Text("知道了", color = MainText)
                            }
                        }
                    }
                }
                if (failure) item { PageState("未能打开片源，可以重试或换一个版本。") }
                if (state == null && shown.isEmpty() && downloads.isEmpty()) {
                    items(3, key = { "skel-$it" }) { SourceSkeletonCard() }
                }
                items(shown, key = { it.provider + "/" + it.id }) { candidate ->
                    SourceRow(
                        candidate = candidate,
                        needsConnection = connected[candidate.provider] == false,
                        enabled = !opening && download == null,
                        onDownload = {
                            if (!opening && download == null) download = { candidate.downloadRequest(target) }
                        },
                        onExternal = { play(candidate, true) }
                    ) {
                        when (playerMode) {
                            PlayerPreference.INTERNAL -> play(candidate, false)
                            PlayerPreference.EXTERNAL -> play(candidate, true)
                            PlayerPreference.ASK_EVERY_TIME -> choice = candidate
                        }
                    }
                }
                filters.filter { it == SourceFilter.ALI || it == SourceFilter.QUARK }.forEach { drive ->
                    val provider = drive.providerKey!!
                    val more = (counts[provider] ?: 0) - 5
                    if (more > 0 && provider !in expanded && (filter == SourceFilter.ALL.name || filter == drive.name)) {
                        item(key = "more-$provider") {
                            TextButton({ expanded = expanded + provider }, modifier = Modifier.fillMaxWidth()) {
                                Text("${drive.label} · 展开其余 $more 个版本", color = MainText)
                            }
                        }
                    }
                }
                when {
                    state == null -> Unit
                    state.isFailure -> item {
                        PageState(if (shown.isEmpty()) "片源暂时没有加载出来" else "片源更新失败", retry = { revision++ })
                    }
                    shown.isEmpty() && downloads.isEmpty() -> item {
                        Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                            PageState(if (filter == SourceFilter.ALL.name) "没有找到可用片源" else "这个来源下暂无片源")
                            if (filter != SourceFilter.ALL.name && candidates.isNotEmpty()) {
                                OutlinedButton(
                                    onClick = { selectedFilter = SourceFilter.ALL.name },
                                    border = BorderStroke(1.dp, SelectedBorder),
                                    shape = RoundedCornerShape(10.dp)
                                ) {
                                    Text("查看全部片源 (${candidates.size + local.size})", color = MainText)
                                }
                            }
                        }
                    }
                }
            }
        }
        SnackbarHost(notice, Modifier.align(Alignment.BottomCenter))
        openingCandidate?.let { active ->
            OpenSourceOverlay(candidate = active, stage = openStage, targetLabel = target.label, cancel = ::cancelOpen)
        }
    }
}

@Composable
private fun SourceSkeletonCard() {
    val pulse by rememberInfiniteTransition(label = "skel").animateFloat(
        initialValue = 0.35f,
        targetValue = 0.78f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Reverse),
        label = "skelAlpha"
    )
    Column(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 20.dp)
            .clip(PanelShape)
            .background(SurfaceInk)
            .border(1.dp, Border, PanelShape)
            .padding(horizontal = 14.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(9.dp)
    ) {
        Box(Modifier.fillMaxWidth(0.45f).height(18.dp).clip(RoundedCornerShape(6.dp)).background(Color(0x28FFFFFF)).alpha(pulse))
        Box(Modifier.fillMaxWidth(0.68f).height(13.dp).clip(RoundedCornerShape(6.dp)).background(Color(0x1EFFFFFF)).alpha(pulse))
        Box(Modifier.fillMaxWidth(0.88f).height(11.dp).clip(RoundedCornerShape(6.dp)).background(Color(0x16FFFFFF)).alpha(pulse))
    }
}

@Composable
private fun OpenSourceOverlay(
    candidate: CloudCandidate,
    stage: CloudEngine.OpenSourceStage?,
    targetLabel: String,
    cancel: () -> Unit
) {
    val providerName = when (candidate.provider) {
        "aliyun" -> "阿里云盘"
        "quark" -> "夸克网盘"
        else -> "云端片源"
    }
    var stageSec by remember(stage) { mutableIntStateOf(0) }
    LaunchedEffect(stage) {
        stageSec = 0
        while (true) {
            delay(1_000)
            stageSec++
        }
    }
    val (headline, detail) = when (stage) {
        CloudEngine.OpenSourceStage.AUTHORIZING ->
            "正在连接${providerName}" to "请在授权页完成登录或扫码，完成后将自动续播《${targetLabel}》"
        CloudEngine.OpenSourceStage.TRANSFERRING ->
            "正在转存到${providerName}" to "正在确认《${targetLabel}》是否已转存（已用时 ${stageSec} 秒）…"
        CloudEngine.OpenSourceStage.MINTING_LINK ->
            "正在获取播放地址" to "正在连接${providerName}（已用时 ${stageSec} 秒）…"
        else ->
            "正在准备播放《${targetLabel}》" to "检查${providerName}连接状态（已等待 ${stageSec} 秒）…"
    }
    Box(
        Modifier
            .fillMaxSize()
            .background(Color(0xBD090908))
            .clickable(enabled = false) {},
        contentAlignment = Alignment.Center
    ) {
        Surface(
            Modifier.fillMaxWidth().padding(horizontal = 28.dp),
            shape = RoundedCornerShape(18.dp),
            color = CardInk,
            border = BorderStroke(1.dp, SelectedBorder)
        ) {
            Column(
                Modifier.verticalScroll(rememberScrollState()).padding(22.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                CircularProgressIndicator(Modifier.size(34.dp), color = ActionColor, strokeWidth = 2.5.dp)
                SpecPill(
                    providerName,
                    SelectedFill, MainText, SelectedBorder
                )
                Text(headline, color = MainText, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                Text(detail, color = Muted, style = MaterialTheme.typography.bodySmall)
                if (candidate.resolution.isNotBlank() || candidate.fileName.isNotBlank()) {
                    Text(
                        listOfNotNull(candidate.resolution.takeIf { it.isNotBlank() }, candidate.fileName.takeIf { it.isNotBlank() }).joinToString(" · "),
                        color = Subtle,
                        style = MaterialTheme.typography.labelSmall,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                }
                TextButton(onClick = cancel) { Text("取消打开") }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SourceRow(
    candidate: CloudCandidate,
    needsConnection: Boolean,
    enabled: Boolean,
    onDownload: () -> Unit,
    onExternal: () -> Unit,
    onClick: () -> Unit
) {
    val (pName, pColor, pBg) = when (candidate.provider) {
        "aliyun" -> Triple("阿里云盘", AliColor, AliBg)
        "quark" -> Triple("夸克网盘", QuarkColor, QuarkBg)
        "magnet" -> Triple("免费磁力", OkColor, CardInk)
        else -> return
    }
    val context = LocalContext.current
    val bytes = remember(context, candidate.bytes) {
        if (candidate.bytes > 0L) android.text.format.Formatter.formatShortFileSize(context, candidate.bytes) else "大小未知"
    }
    val specs = remember(candidate) {
        val raw = "${candidate.resolution} ${candidate.format} ${candidate.fileName}"
        val format = com.nuvio.tv.ui.screens.player.releaseFormat(raw)
        listOfNotNull(format.quality ?: candidate.resolution.ifBlank { null },
            hdrSourceLabel(raw) ?: format.range, format.audio.ifBlank { null })
            .joinToString(" · ").ifBlank { candidate.format.ifBlank { "规格未知" } }
    }
    val placement = when {
        candidate.provider == "magnet" -> "P2P 边下边播"
        needsConnection -> "需连接网盘"
        candidate.owned -> "已有文件"
        else -> "播放时转存"
    }
    var details by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp).clip(PanelShape)
        .background(SurfaceInk).clickable(enabled = enabled, onClickLabel = "打开片源", onClick = onClick)
        .padding(start = 16.dp, end = 4.dp, top = 13.dp, bottom = 13.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(5.dp)) {
            if (candidate.wasLastWatched) Text("上次观看", color = OkColor, style = MaterialTheme.typography.labelMedium)
            Text(specs, color = MainText, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text("$pName · $bytes", color = Muted, style = MaterialTheme.typography.bodyMedium)
            Text(placement, color = when {
                needsConnection -> WarnColor
                candidate.owned -> OkColor
                else -> Subtle
            }, style = MaterialTheme.typography.bodyMedium)
        }
        IconButton({ details = true }, enabled = enabled, modifier = Modifier.size(48.dp)) {
            Icon(Icons.Default.MoreHoriz, "版本详情、下载与外部播放", tint = MainText)
        }
    }
    if (details) ModalBottomSheet(onDismissRequest = { details = false }, containerColor = SurfaceInk) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp)
            .padding(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(specs, color = MainText, style = MaterialTheme.typography.titleLarge)
            SpecPill(pName, pBg, pColor, pColor.copy(alpha = .32f))
            Text("$placement · $bytes", color = Muted)
            if (candidate.fileName.isNotBlank()) Text(candidate.fileName, color = MainText)
            if (candidate.format.isNotBlank() && candidate.format != specs) Text(candidate.format, color = Muted)
            Button({ details = false; onClick() }, Modifier.fillMaxWidth().heightIn(min = 48.dp), enabled = enabled) {
                Text("打开此版本")
            }
            TextButton({ details = false; onDownload() }, Modifier.fillMaxWidth().heightIn(min = 48.dp), enabled = enabled) {
                Icon(Icons.Outlined.FileDownload, null)
                Text("下载此版本")
            }
            TextButton({ details = false; onExternal() }, Modifier.fillMaxWidth().heightIn(min = 48.dp), enabled = enabled) {
                Icon(Icons.AutoMirrored.Outlined.OpenInNew, null)
                Text("使用外部播放器")
            }
        }
    }
}

@Composable
internal fun Modifier.detailSwipeBack(back: () -> Unit): Modifier {
    val backAction by rememberUpdatedState(back)
    return pointerInput(Unit) {
        // Leave vertical scrolling and horizontal season lists to the child that claimed the gesture.
        awaitEachGesture {
            val down = awaitFirstDown(requireUnconsumed = false)
            var dragging = false
            val threshold = 72.dp.toPx()
            do {
                val event = awaitPointerEvent()
                val point = event.changes.firstOrNull { it.id == down.id } ?: break
                val delta = point.position - down.position
                if (event.changes.size != 1 || point.isConsumed) break
                if (!dragging && delta.getDistance() > viewConfiguration.touchSlop) {
                    if (delta.x <= kotlin.math.abs(delta.y) * 1.5f) break
                    dragging = true
                }
                if (dragging) point.consume()
                if (!point.pressed && dragging && delta.x >= threshold) backAction()
            } while (point.pressed)
        }
    }
}
