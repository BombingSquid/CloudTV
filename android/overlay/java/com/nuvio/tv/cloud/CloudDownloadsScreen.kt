@file:OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)

package com.nuvio.tv.cloud

import android.content.BroadcastReceiver
import android.content.Intent
import android.content.IntentFilter
import android.content.Context
import android.net.Uri
import android.os.Environment
import android.os.storage.StorageManager
import android.text.format.Formatter
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.widthIn
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.tv.material3.Border
import androidx.tv.material3.Button
import androidx.tv.material3.ButtonDefaults
import androidx.tv.material3.Card
import androidx.tv.material3.CardDefaults
import androidx.tv.material3.ExperimentalTvMaterial3Api
import androidx.tv.material3.MaterialTheme
import androidx.tv.material3.Text
import com.nuvio.tv.core.build.AppFeaturePolicy
import com.nuvio.tv.core.torrent.TorrentSettings
import com.nuvio.tv.core.torrent.TorrentSettingsData
import com.nuvio.tv.ui.components.P2pConsentDialog
import com.nuvio.tv.ui.theme.NuvioTheme
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json

@Composable
private fun compactDownloadLayout(): Boolean =
    LocalConfiguration.current.screenWidthDp < 600 || LocalDensity.current.fontScale > 1.35f

@Composable
private fun DownloadLine(modifier: Modifier, content: @Composable (Modifier) -> Unit) {
    if (compactDownloadLayout()) {
        Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) { content(Modifier.fillMaxWidth()) }
    } else {
        Row(modifier, horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
            content(Modifier.weight(1f))
        }
    }
}

private val dlOk = Color(0xFF75E2A0)
private val dlOkBg = Color(0x2475E2A0)
private val dlWarn = Color(0xFFFFD080)
private val dlWarnBg = Color(0x24FFD080)
private val dlErr = Color(0xFFFF9A95)
private val dlErrBg = Color(0x24FF9A95)
private val dlHairline = Color(0x24FFFFFF)

private fun providerMeta(provider: String): Triple<String, Color, Color> = when (provider) {
    "aliyun" -> Triple("阿里云盘", Color(0xFF6695FF), Color(0x246695FF))
    "quark" -> Triple("夸克网盘", Color(0xFFA093FF), Color(0x24A093FF))
    else -> Triple("免费磁力", Color(0xFF4AC9B5), Color(0x244AC9B5))
}

private fun friendlyFolderName(raw: String): String = raw.substringBefore(" · ").ifBlank { "本机" }

private fun discoverRemovableStorages(context: Context): List<Pair<File, String>> {
    val manager = context.getSystemService(StorageManager::class.java)
    return context.getExternalFilesDirs(Environment.DIRECTORY_MOVIES).filterNotNull()
        .mapNotNull { directory ->
            val volume = manager.getStorageVolume(directory)
            if (volume?.isRemovable == true) File(directory, "TVCloud") to volume.getDescription(context)
            else null
        }
}

@Composable
internal fun storageRevision(context: Context): Int {
    var revision by remember { mutableStateOf(0) }
    LifecycleResumeEffect(context) {
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) { revision++ }
        }
        val filter = IntentFilter().apply {
            addAction(Intent.ACTION_MEDIA_MOUNTED)
            addAction(Intent.ACTION_MEDIA_UNMOUNTED)
            addAction(Intent.ACTION_MEDIA_EJECT)
            addAction(Intent.ACTION_MEDIA_REMOVED)
            addAction(Intent.ACTION_MEDIA_BAD_REMOVAL)
            addDataScheme("file")
        }
        ContextCompat.registerReceiver(context, receiver, filter, ContextCompat.RECEIVER_NOT_EXPORTED)
        revision++
        onPauseOrDispose { context.unregisterReceiver(receiver) }
    }
    return revision
}

private fun formatEta(remainingBytes: Long, speedBytes: Long): String? {
    if (remainingBytes <= 0L || speedBytes <= 0L) return null
    val secs = remainingBytes / speedBytes
    return when {
        secs < 60 -> "剩余不足 1 分钟"
        secs < 3600 -> "剩余约 ${secs / 60} 分 ${secs % 60} 秒"
        else -> "剩余约 ${secs / 3600} 小时 ${(secs % 3600) / 60} 分"
    }
}

private suspend fun enqueueDownloadTask(
    context: Context,
    request: CloudDownloadRequest,
    folderUri: String?,
    folderName: String
) {
    withContext(Dispatchers.IO) { CloudDownloads.load(context) }
    if (request.provider != "magnet" && !CloudEngine.isConnectedLocally(request.provider)) {
        check(CloudLoginActivity.connect(context, request.provider, "加入离线下载：${request.name}")) { "已取消网盘授权" }
    }
    val task = CloudDownloadTask(request, folderUri, folderName)
    withContext(Dispatchers.IO) {
        CloudDownloadFiles(context).stats(folderUri).problem(request.estimatedBytes, folderUri != null)?.let(::error)
        CloudDownloads.enqueue(task) { CloudDownloadService.command(context) }
    }
}

@Composable
private fun DlBadge(text: String, fg: Color, bg: Color, border: Color = fg.copy(alpha = 0.35f)) {
    Box(
        Modifier
            .background(bg, RoundedCornerShape(6.dp))
            .border(1.dp, border, RoundedCornerShape(6.dp))
            .padding(horizontal = 8.dp, vertical = 3.dp)
    ) {
        Text(text, color = fg, style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

@OptIn(ExperimentalTvMaterial3Api::class)
@Composable
private fun TvActionBtn(
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    primary: Boolean = false,
    danger: Boolean = false,
    enabled: Boolean = true
) {
    val container = when {
        danger -> dlErrBg
        primary -> Color(0xFFF5F5F7)
        else -> NuvioTheme.colors.BackgroundCard
    }
    val content = when {
        danger -> dlErr
        primary -> Color(0xFF17181B)
        else -> NuvioTheme.colors.TextPrimary
    }
    val focusContainer = when {
        danger -> dlErr.copy(alpha = 0.28f)
        primary -> Color.White
        else -> Color.White
    }
    val focusContent = when {
        danger -> Color.White
        primary -> Color(0xFF18191B)
        else -> Color(0xFF18191B)
    }
    val shape = RoundedCornerShape(50)
    Button(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.heightIn(min = 48.dp),
        colors = ButtonDefaults.colors(
            containerColor = container,
            contentColor = content,
            focusedContainerColor = focusContainer,
            focusedContentColor = focusContent
        ),
        border = ButtonDefaults.border(
            border = Border(border = BorderStroke(1.dp, if (danger) dlErr.copy(alpha = 0.45f) else dlHairline), shape = shape),
            focusedBorder = Border(border = BorderStroke(2.dp, if (danger) dlErr else NuvioTheme.colors.FocusRing), shape = shape)
        ),
        shape = ButtonDefaults.shape(shape)
    ) {
        Text(label, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
internal fun CloudDownloadConfirmDialog(
    request: CloudDownloadRequest,
    onDismiss: () -> Unit,
    onQueued: () -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val startFocus = remember { FocusRequester() }
    val folderFocus = remember { FocusRequester() }
    val settings = remember { TorrentSettings(context.applicationContext) }
    val torrentSettings by settings.settings.collectAsStateWithLifecycle(initialValue = TorrentSettingsData())
    val preferences = remember { context.getSharedPreferences("tvcloud_downloads", 0) }
    var folder by remember { mutableStateOf(preferences.getString("folder", null)) }
    var folderName by remember {
        mutableStateOf(friendlyFolderName(preferences.getString("folderName", "本机") ?: "本机"))
    }
    val files = remember(context) { CloudDownloadFiles(context) }
    val revision = storageRevision(context)
    var stats by remember(folder) { mutableStateOf<StorageSpaceStats?>(null) }
    var removable by remember { mutableStateOf(emptyList<Pair<File, String>>()) }
    var choosingFolder by remember { mutableStateOf(false) }
    var returnToFolder by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var consent by remember { mutableStateOf(false) }
    val estimated = request.estimatedBytes
    val problem = stats?.problem(estimated, folder != null)

    LaunchedEffect(folder, revision) {
        stats = withContext(Dispatchers.IO) { files.stats(folder) }
    }
    LaunchedEffect(choosingFolder, revision) {
        if (choosingFolder) removable = withContext(Dispatchers.IO) { discoverRemovableStorages(context) }
    }
    LaunchedEffect(choosingFolder, consent, stats != null, problem) {
        if (!choosingFolder && !consent && stats != null) {
            withFrameNanos { }
            runCatching { (if (problem == null && !returnToFolder) startFocus else folderFocus).requestFocus() }
            returnToFolder = false
        }
    }

    fun startQueue(consentGranted: Boolean = false) {
        if (busy || stats == null || problem != null) return
        if (request.provider == "magnet" && !AppFeaturePolicy.p2pEnabled) {
            error = "当前版本未启用 P2P 下载"
            return
        }
        if (request.provider == "magnet" && !torrentSettings.p2pEnabled && !consentGranted) {
            consent = true
            return
        }
        busy = true
        error = null
        val targetFolder = folder
        val targetName = folderName
        scope.launch {
            try {
                if (consentGranted) settings.setP2pEnabled(true)
                val current = withContext(Dispatchers.IO) { files.stats(targetFolder) }
                stats = current
                current.problem(estimated, targetFolder != null)?.let { return@launch }
                enqueueDownloadTask(context, request, targetFolder, targetName)
                preferences.edit().putString("folder", targetFolder).putString("folderName", targetName).apply()
                onQueued()
            } catch (cancel: kotlinx.coroutines.CancellationException) {
                throw cancel
            } catch (failure: Exception) {
                stats = withContext(Dispatchers.IO) { files.stats(targetFolder) }
                error = failure.message ?: "加入下载队列失败，请检查登录与存储状态"
            } finally {
                busy = false
            }
        }
    }

    Dialog(
        onDismissRequest = { if (!busy) onDismiss() },
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 16.dp).widthIn(max = 630.dp).fillMaxWidth()
                .clip(RoundedCornerShape(24.dp)).background(NuvioTheme.colors.BackgroundElevated)
                .verticalScroll(rememberScrollState()).padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Text("下载《${request.title ?: request.name}》", style = MaterialTheme.typography.headlineSmall, color = NuvioTheme.colors.TextPrimary)
            Text(request.qualityBadge ?: request.name, style = MaterialTheme.typography.titleMedium, color = NuvioTheme.extendedColors.textSecondary)
            Text("保存位置", style = MaterialTheme.typography.labelLarge, color = NuvioTheme.extendedColors.textSecondary)
            TvActionBtn(
                "$folderName · 应用专用目录  ›",
                onClick = { returnToFolder = true; choosingFolder = true },
                modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp).focusRequester(folderFocus),
                enabled = !busy
            )
            val available = stats?.availableBytes?.takeIf { it >= 0 }
            val capacity = available?.let { Formatter.formatFileSize(context, it) } ?: if (stats == null) "正在读取…" else "未知"
            val size = if (estimated > 0) Formatter.formatFileSize(context, estimated) else "大小未知"
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(20.dp)) {
                Text("可用空间  $capacity", modifier = Modifier.weight(1f), color = NuvioTheme.extendedColors.textSecondary)
                Text("预计下载  $size", modifier = Modifier.weight(1f), color = NuvioTheme.extendedColors.textSecondary)
            }
            (problem ?: error)?.let { Text(it, color = dlErr, style = MaterialTheme.typography.bodyMedium) }
            FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.End), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                TvActionBtn("取消", onClick = onDismiss, enabled = !busy)
                TvActionBtn(
                    if (busy) "正在入队…" else "开始下载",
                    onClick = { startQueue() },
                    modifier = Modifier.focusRequester(startFocus),
                    primary = true,
                    enabled = !busy && stats != null && problem == null
                )
            }
        }
    }
    if (choosingFolder) {
        StoragePickerDialog(context, folder, files, removable, revision,
            onSelect = { uri, name ->
                returnToFolder = false
                folder = uri
                folderName = name
                error = null
                choosingFolder = false
            },
            onDismiss = { choosingFolder = false }
        )
    }
    if (consent) P2pConsentDialog(
        onEnableP2p = { consent = false; startQueue(consentGranted = true) },
        onDismiss = { consent = false }
    )
}

@OptIn(ExperimentalTvMaterial3Api::class)
@Composable
internal fun CloudDownloadsScreen(
    requestJson: String?,
    onRequestHandled: () -> Unit,
    onBack: () -> Unit,
    onPlay: (CloudDownloadTask) -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val initialFocus = remember { FocusRequester() }
    var focusAssigned by remember { mutableStateOf(false) }
    val tasks by CloudDownloads.tasks.collectAsStateWithLifecycle()
    val settings = remember { TorrentSettings(context.applicationContext) }
    val torrentSettings by settings.settings.collectAsStateWithLifecycle(initialValue = TorrentSettingsData())
    val preferences = remember { context.getSharedPreferences("tvcloud_downloads", 0) }
    var folder by rememberSaveable { mutableStateOf(preferences.getString("folder", null)) }
    var folderName by rememberSaveable {
        mutableStateOf(friendlyFolderName(preferences.getString("folderName", "本机") ?: "本机"))
    }
    var loaded by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var showStorage by remember { mutableStateOf(false) }
    var storageLocations by remember { mutableStateOf<List<Pair<File, String>>>(emptyList()) }
    var deleteCandidate by remember { mutableStateOf<CloudDownloadTask?>(null) }
    val files = remember(context) { CloudDownloadFiles(context) }
    var localRevision by remember { mutableStateOf(0) }
    val storageRevision = storageRevision(context) + localRevision
    val storageStats = remember(folder, tasks.size, storageRevision) { files.stats(folder) }
    LaunchedEffect(storageRevision, showStorage) {
        if (showStorage) storageLocations = withContext(Dispatchers.IO) { discoverRemovableStorages(context) }
    }
    val pending = remember(requestJson) { requestJson?.let { Json.decodeFromString<CloudDownloadRequest>(it) } }
    BackHandler(onBack = onBack)

    LaunchedEffect(Unit) {
        try {
            withContext(Dispatchers.IO) { CloudDownloads.load(context) }
            loaded = true
        } catch (_: Exception) {
            error = "无法读取下载记录，请检查本地存储空间"
        }
    }

    val activeTasks = remember(tasks) {
        tasks.asReversed().filter { it.status == CloudDownloadStatus.DOWNLOADING || it.status == CloudDownloadStatus.QUEUED }
    }
    val failedTasks = remember(tasks) {
        tasks.asReversed().filter { it.status == CloudDownloadStatus.FAILED || it.status == CloudDownloadStatus.CANCELLED }
    }
    val doneTasks = remember(tasks) {
        tasks.asReversed().filter { it.status == CloudDownloadStatus.DONE }
    }

    if (pending != null) {
        CloudDownloadConfirmDialog(
            request = pending,
            onDismiss = onRequestHandled,
            onQueued = {
                onRequestHandled()
                folder = preferences.getString("folder", null)
                folderName = friendlyFolderName(preferences.getString("folderName", "本机") ?: "本机")
                localRevision++
            }
        )
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = if (compactDownloadLayout()) 16.dp else NuvioTheme.spacing.screen.horizontal, vertical = NuvioTheme.spacing.screen.vertical),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        item {
            Row(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text("下载", style = MaterialTheme.typography.headlineLarge, color = NuvioTheme.colors.TextPrimary)
                if (!context.packageName.startsWith("app.tvcloud.mobile")) TvActionBtn("返回", onClick = onBack)
            }
        }

        // 顶部紧凑存储摘要胶囊
        item {
            DownloadLine(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(14.dp))
                    .background(NuvioTheme.colors.BackgroundElevated)
                    .border(1.dp, if (storageStats.mounted) dlHairline else dlWarn.copy(alpha = 0.5f), RoundedCornerShape(14.dp))
                    .padding(horizontal = 18.dp, vertical = 14.dp),
            ) { area ->
                Column(area, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(
                            "保存位置：$folderName",
                            color = NuvioTheme.colors.TextPrimary,
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold
                        )
                        DlBadge(
                            text = if (storageStats.mounted && storageStats.availableBytes >= 0 && storageStats.totalBytes > 0) {
                                "剩余 ${Formatter.formatFileSize(context, storageStats.availableBytes)} / ${Formatter.formatFileSize(context, storageStats.totalBytes)}"
                            } else if (storageStats.mounted) "可用空间未知" else "存储未连接",
                            fg = if (storageStats.mounted) dlOk else dlWarn,
                            bg = if (storageStats.mounted) dlOkBg else dlWarnBg
                        )
                    }
                    if (storageStats.mounted && storageStats.totalBytes > 0L) {
                        val used = ((storageStats.totalBytes - storageStats.availableBytes).toFloat() / storageStats.totalBytes).coerceIn(0f, 1f)
                        LinearProgressIndicator(
                            progress = { used },
                            modifier = Modifier.fillMaxWidth(0.55f).height(4.dp).clip(RoundedCornerShape(4.dp)),
                            color = NuvioTheme.colors.Primary,
                            trackColor = dlHairline
                        )
                    }
                }
                TvActionBtn("切换存储位置", modifier = Modifier.focusRequester(initialFocus), onClick = {
                    scope.launch {
                        try {
                            storageLocations = withContext(Dispatchers.IO) { discoverRemovableStorages(context) }
                            showStorage = true
                        } catch (_: Exception) {
                            error = "无法读取外接存储，请检查设备连接"
                        }
                    }
                })
            }
            LaunchedEffect(Unit) {
                if (!focusAssigned) focusAssigned = initialFocus.requestFocus()
            }
        }

        error?.let { message ->
            item {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(10.dp))
                        .background(dlErrBg)
                        .border(1.dp, dlErr.copy(alpha = 0.4f), RoundedCornerShape(10.dp))
                        .padding(horizontal = 14.dp, vertical = 10.dp)
                ) {
                    Text(message, color = dlErr, style = MaterialTheme.typography.bodyMedium)
                }
            }
        }

        if (loaded && tasks.isEmpty() && pending == null) {
            item {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(14.dp))
                        .background(NuvioTheme.colors.BackgroundElevated)
                        .border(1.dp, dlHairline, RoundedCornerShape(14.dp))
                        .padding(28.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("暂无下载", style = MaterialTheme.typography.headlineSmall, color = NuvioTheme.colors.TextPrimary)
                        Text("在片源旁选择下载，完成后即可离线观看。", style = MaterialTheme.typography.bodyMedium,
                            color = NuvioTheme.colors.TextSecondary)
                    }
                }
            }
        }

        if (activeTasks.isNotEmpty()) {
            item(key = "header-active") {
                SectionHeader("下载中", "${activeTasks.size} 项")
            }
            items(activeTasks, key = { it.request.id }) { task ->
                ActiveTaskCard(
                    task = task,
                    onCancel = {
                        try {
                            CloudDownloadService.command(context, "cancel", task.request.id)
                        } catch (_: Exception) {
                            error = "无法取消任务，请重试"
                        }
                    }
                )
            }
        }

        if (failedTasks.isNotEmpty()) {
            item(key = "header-failed") {
                SectionHeader("下载中断或已取消", "${failedTasks.size} 项", dlErr)
            }
            items(failedTasks, key = { it.request.id }) { task ->
                FailedTaskCard(
                    task = task,
                    onRetry = {
                        if (task.request.provider == "magnet" && (!AppFeaturePolicy.p2pEnabled || !torrentSettings.p2pEnabled)) {
                            error = "P2P 未启用或当前版本不支持磁力下载"
                        } else {
                            scope.launch {
                                try {
                                    val provider = task.request.provider
                                    if (provider != "magnet" && (task.needsAuthorization || !CloudEngine.isConnectedLocally(provider)) &&
                                        !CloudLoginActivity.connect(context, provider, "继续离线下载：${task.request.name}")
                                    ) return@launch
                                    CloudDownloadService.command(context, "retry", task.request.id)
                                } catch (_: Exception) {
                                    error = "无法启动下载服务，请重试"
                                }
                            }
                        }
                    },
                    onDelete = { deleteCandidate = task }
                )
            }
        }

        if (doneTasks.isNotEmpty()) {
            item(key = "header-done") {
                SectionHeader("已完成离线片库", "${doneTasks.size} 部")
            }
            items(doneTasks, key = { it.request.id }) { task ->
                val state = remember(task, storageRevision) { files.offlineState(task) }
                DoneTaskCard(
                    task = task,
                    state = state,
                    onPlay = {
                        val current = files.offlineState(task)
                        if (current == OfflineFileState.READY) onPlay(task) else {
                            localRevision++
                            error = "${friendlyFolderName(task.folderName)} · ${current.label}"
                        }
                    },
                    onAskDelete = { deleteCandidate = task }
                )
            }
        }
    }

    if (showStorage) {
        StoragePickerDialog(
            context = context,
            currentFolder = folder,
            files = files,
            removable = storageLocations,
            revision = storageRevision,
            onSelect = { newUri, newName ->
                folder = newUri
                folderName = newName
                if (newUri == null) preferences.edit().remove("folder").remove("folderName").apply()
                else preferences.edit().putString("folder", newUri).putString("folderName", newName).apply()
                localRevision++
                showStorage = false
                error = null
            },
            onDismiss = { showStorage = false }
        )
    }

    deleteCandidate?.let { victim ->
        val keepFocus = remember { FocusRequester() }
        val finished = victim.status == CloudDownloadStatus.DONE
        Dialog(
            onDismissRequest = { deleteCandidate = null },
            properties = DialogProperties(usePlatformDefaultWidth = false)
        ) {
            LaunchedEffect(victim.request.id) { keepFocus.requestFocus() }
            Column(
                modifier = Modifier
                    .padding(horizontal = 16.dp).widthIn(max = 520.dp).fillMaxWidth()
                    .clip(RoundedCornerShape(24.dp))
                    .background(NuvioTheme.colors.BackgroundElevated)
                    .border(1.dp, dlErr.copy(alpha = 0.5f), RoundedCornerShape(24.dp))
                    .verticalScroll(rememberScrollState())
                    .padding(24.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp)
            ) {
                Text(if (finished) "确认删除离线视频？" else "确认删除下载任务和文件？", style = MaterialTheme.typography.headlineSmall, color = NuvioTheme.colors.TextPrimary)
                Column(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .background(NuvioTheme.colors.BackgroundCard)
                        .border(1.dp, dlHairline, RoundedCornerShape(12.dp))
                        .padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(5.dp)
                ) {
                    Text(victim.request.name, color = NuvioTheme.colors.TextPrimary, fontWeight = FontWeight.SemiBold, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    val savedSize = Formatter.formatFileSize(context, if (finished) victim.totalBytes else victim.writtenBytes)
                    Text(
                        "位置：${friendlyFolderName(victim.folderName)} · 已下载 $savedSize",
                        color = NuvioTheme.extendedColors.textSecondary,
                        style = MaterialTheme.typography.bodySmall
                    )
                }
                Text(
                    if (finished) "将移除任务及本地文件。" else "将清除已下载的内容，之后需要从头下载。",
                    color = NuvioTheme.extendedColors.textSecondary,
                    style = MaterialTheme.typography.bodySmall
                )
                FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp, Alignment.End), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    TvActionBtn("保留文件", onClick = { deleteCandidate = null }, modifier = Modifier.focusRequester(keepFocus), primary = true)
                    TvActionBtn("确认永久删除", onClick = {
                        val target = victim
                        deleteCandidate = null
                        try {
                            CloudDownloadService.command(context, "delete", target.request.id)
                        } catch (_: Exception) {
                            error = "无法删除文件，若保存在外接 U 盘请确认设备仍已连接"
                        }
                    }, danger = true)
                }
            }
        }
    }
}

@Composable
private fun SectionHeader(title: String, trailing: String, tint: Color = NuvioTheme.extendedColors.textSecondary) {
    Row(
        Modifier.fillMaxWidth().padding(top = 4.dp, bottom = 2.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(title, color = tint, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.Bold)
        Text(trailing, color = tint, style = MaterialTheme.typography.labelMedium)
    }
}

@Composable
private fun ActiveTaskCard(task: CloudDownloadTask, onCancel: () -> Unit) {
    val context = LocalContext.current
    val (pName, pColor, pBg) = providerMeta(task.request.provider)
    val downloading = task.status == CloudDownloadStatus.DOWNLOADING
    val magnet = task.request.provider == "magnet"
    val resolvingP2p = downloading && task.totalBytes <= 0L && magnet
    val saving = downloading && task.totalBytes > 0 && task.writtenBytes == task.totalBytes
    var waiting by remember(task.request.id, task.writtenBytes, task.totalBytes, downloading) { mutableStateOf(false) }
    LaunchedEffect(task.request.id, task.writtenBytes, task.totalBytes, downloading) {
        if (magnet && downloading && task.writtenBytes < task.totalBytes) {
            kotlinx.coroutines.delay(10_000)
            waiting = true
        }
    }
    val pct = if (task.totalBytes > 0L) ((task.writtenBytes.toDouble() / task.totalBytes) * 100).toInt().coerceIn(0, 100) else 0
    val eta = if (downloading && !waiting && task.totalBytes > 0L) formatEta(task.totalBytes - task.writtenBytes, task.speedBytes) else null

    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .background(NuvioTheme.colors.BackgroundCard)
            .border(1.dp, if (downloading) NuvioTheme.colors.Primary.copy(alpha = 0.4f) else dlHairline, RoundedCornerShape(14.dp))
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        DownloadLine(Modifier.fillMaxWidth()) { area ->
            FlowRow(area, horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                DlBadge(pName, pColor, pBg)
                task.request.qualityBadge?.let { DlBadge(it, NuvioTheme.colors.TextPrimary, Color(0x14FFFFFF)) }
                Text(task.request.name, color = NuvioTheme.colors.TextPrimary, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            Text(
                when {
                    resolvingP2p -> "连接 P2P 节点中…"
                    saving -> "正在保存文件…"
                    waiting -> "等待磁力数据 · $pct%"
                    downloading && task.totalBytes == 0L -> "正在下载文件…"
                    downloading -> "${Formatter.formatFileSize(context, task.speedBytes)}/s · $pct%"
                    else -> "排队等待中"
                },
                color = when {
                    resolvingP2p -> Color(0xFF4AC9B5)
                    downloading -> NuvioTheme.colors.Primary
                    else -> NuvioTheme.extendedColors.textSecondary
                },
                style = MaterialTheme.typography.labelLarge,
                fontWeight = FontWeight.Bold
            )
        }
        when {
            downloading && task.totalBytes <= 0L -> LinearProgressIndicator(
                modifier = Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(4.dp)),
                color = Color(0xFF4AC9B5),
                trackColor = dlHairline
            )
            downloading -> LinearProgressIndicator(
                progress = { (task.writtenBytes.toFloat() / task.totalBytes).coerceIn(0f, 1f) },
                modifier = Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(4.dp)),
                color = NuvioTheme.colors.Primary,
                trackColor = dlHairline
            )
            else -> Box(Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(4.dp)).background(dlHairline))
        }
        DownloadLine(Modifier.fillMaxWidth()) { area ->
            val detail = when {
                resolvingP2p -> "正在向种子节点获取文件体积 · ${friendlyFolderName(task.folderName)}"
                downloading -> listOfNotNull(
                    "${Formatter.formatFileSize(context, task.writtenBytes)} / ${Formatter.formatFileSize(context, task.totalBytes)}",
                    eta,
                    friendlyFolderName(task.folderName)
                ).joinToString(" · ")
                else -> "串行队列中 · 前序任务完成后自动开始 · ${friendlyFolderName(task.folderName)}"
            }
            Text(detail, color = NuvioTheme.extendedColors.textSecondary, style = MaterialTheme.typography.bodySmall, modifier = area)
            TvActionBtn("取消下载", onClick = onCancel)
        }
    }
}

@Composable
private fun FailedTaskCard(task: CloudDownloadTask, onRetry: () -> Unit, onDelete: () -> Unit) {
    val (pName, pColor, pBg) = providerMeta(task.request.provider)
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .background(Color(0x14FF9A95))
            .border(1.dp, dlErr.copy(alpha = 0.4f), RoundedCornerShape(14.dp))
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        DownloadLine(Modifier.fillMaxWidth()) { area ->
            FlowRow(area, horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                DlBadge(if (task.status == CloudDownloadStatus.CANCELLED) "已取消" else "失败", dlErr, dlErrBg)
                DlBadge(pName, pColor, pBg)
                Text(task.request.name, color = NuvioTheme.colors.TextPrimary, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                TvActionBtn(if (task.writtenBytes > 0) "继续下载" else "重试下载", onClick = onRetry, primary = true)
                TvActionBtn("删除任务和文件", onClick = onDelete, danger = true)
            }
        }
        val saved = task.writtenBytes.takeIf { it > 0 }?.let {
            "已保留 " + Formatter.formatFileSize(LocalContext.current, it)
        }
        Text(
            listOfNotNull(task.error, saved, friendlyFolderName(task.folderName)).joinToString(" · "),
            color = Color(0xFFF5B3B3),
            style = MaterialTheme.typography.bodySmall
        )
    }
}

@Composable
private fun DoneTaskCard(task: CloudDownloadTask, state: OfflineFileState, onPlay: () -> Unit, onAskDelete: () -> Unit) {
    val context = LocalContext.current
    val available = state == OfflineFileState.READY
    val (pName, pColor, pBg) = providerMeta(task.request.provider)
    DownloadLine(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .background(NuvioTheme.colors.BackgroundElevated)
            .border(1.dp, if (available) dlHairline else dlWarn.copy(alpha = 0.5f), RoundedCornerShape(14.dp))
            .padding(16.dp),
    ) { area ->
        Column(area, verticalArrangement = Arrangement.spacedBy(5.dp)) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                DlBadge(pName, pColor, pBg)
                task.request.qualityBadge?.let { DlBadge(it, NuvioTheme.colors.TextPrimary, Color(0x14FFFFFF)) }
                DlBadge(
                    state.label,
                    if (available) dlOk else dlWarn,
                    if (available) dlOkBg else dlWarnBg
                )
            }
            Text(task.request.name, color = NuvioTheme.colors.TextPrimary, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            Text(
                "${Formatter.formatFileSize(context, task.totalBytes)} · 保存于 ${friendlyFolderName(task.folderName)}",
                color = NuvioTheme.extendedColors.textSecondary,
                style = MaterialTheme.typography.bodySmall
            )
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            TvActionBtn("播放", onClick = onPlay, primary = available, enabled = available)
            TvActionBtn("删除任务和文件", onClick = onAskDelete, danger = true, enabled = state != OfflineFileState.UNMOUNTED)
        }
    }
}

@OptIn(ExperimentalTvMaterial3Api::class)
@Composable
private fun StoragePickerDialog(
    context: Context,
    currentFolder: String?,
    files: CloudDownloadFiles,
    removable: List<Pair<File, String>>,
    revision: Int,
    onSelect: (uri: String?, friendlyName: String) -> Unit,
    onDismiss: () -> Unit
) {
    val storageFocus = remember { FocusRequester() }
    val listState = rememberLazyListState()
    val selectedIndex = if (currentFolder == null) 0 else removable.indexOfFirst {
        Uri.fromFile(it.first).toString() == currentFolder
    }.let { if (it < 0) 0 else it + 1 }
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        LaunchedEffect(selectedIndex) {
            if (listState.layoutInfo.visibleItemsInfo.none { it.index == selectedIndex }) listState.scrollToItem(selectedIndex)
            withFrameNanos { }
            runCatching { storageFocus.requestFocus() }
        }
        Column(
            modifier = Modifier
                .padding(horizontal = 16.dp).widthIn(max = 690.dp).fillMaxWidth()
                .clip(RoundedCornerShape(24.dp))
                .background(NuvioTheme.colors.BackgroundElevated)
                .border(1.dp, dlHairline, RoundedCornerShape(24.dp))
                .padding(28.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("选择下载保存位置", style = MaterialTheme.typography.headlineSmall, color = NuvioTheme.colors.TextPrimary)
                Text("专用目录内影片随应用卸载清除；大体积 4K 原盘推荐接入外接硬盘。", style = MaterialTheme.typography.bodySmall, color = NuvioTheme.extendedColors.textSecondary)
            }
            LazyColumn(
                state = listState,
                modifier = Modifier.weight(1f, fill = false),
                contentPadding = androidx.compose.foundation.layout.PaddingValues(4.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                item {
                    val stats = remember(revision) { files.stats(null) }
                    StorageOptionCard(
                        title = "本机存储",
                        subtitle = "应用专用影视目录",
                        pathHint = null,
                        stats = stats,
                        selected = currentFolder == null,
                        modifier = if (selectedIndex == 0) Modifier.focusRequester(storageFocus) else Modifier,
                        onClick = { onSelect(null, "本机") }
                    )
                }
                if (removable.isEmpty()) {
                    item {
                        Box(
                            Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(12.dp))
                                .background(NuvioTheme.colors.BackgroundCard)
                                .border(1.dp, dlHairline, RoundedCornerShape(12.dp))
                                .padding(16.dp)
                        ) {
                            Text("未检测到可用的 U 盘或移动硬盘，插入外接存储后可在此处切换。", color = NuvioTheme.extendedColors.textSecondary)
                        }
                    }
                } else {
                    itemsIndexed(removable, key = { _, (directory, _) -> directory.path }) { index, (directory, name) ->
                        val uriStr = Uri.fromFile(directory).toString()
                        val stats = remember(uriStr, revision) { files.stats(uriStr) }
                        StorageOptionCard(
                            title = name,
                            subtitle = "外接移动存储（已授权读写）",
                            pathHint = directory.absolutePath,
                            stats = stats,
                            selected = currentFolder == uriStr,
                            modifier = if (selectedIndex == index + 1) Modifier.focusRequester(storageFocus) else Modifier,
                            onClick = { onSelect(uriStr, name) }
                        )
                    }
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TvActionBtn("返回", onClick = onDismiss)
            }
        }
    }
}

@OptIn(ExperimentalTvMaterial3Api::class)
@Composable
private fun StorageOptionCard(
    title: String,
    subtitle: String,
    pathHint: String?,
    stats: StorageSpaceStats,
    selected: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    val context = LocalContext.current
    val shape = RoundedCornerShape(14.dp)
    Card(
        onClick = onClick,
        modifier = modifier.fillMaxWidth(),
        shape = CardDefaults.shape(shape = shape),
        scale = CardDefaults.scale(focusedScale = 1f),
        colors = CardDefaults.colors(
            containerColor = if (selected) NuvioTheme.colors.BackgroundCard else Color(0xFF151310),
            focusedContainerColor = NuvioTheme.colors.BackgroundCard
        ),
        border = CardDefaults.border(
            border = Border(border = BorderStroke(1.dp, if (selected) NuvioTheme.colors.Primary else dlHairline), shape = shape),
            focusedBorder = Border(border = BorderStroke(2.dp, NuvioTheme.colors.FocusRing), shape = shape)
        )
    ) {
        Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(title, modifier = Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis, color = if (selected) NuvioTheme.colors.Primary else NuvioTheme.colors.TextPrimary, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                if (selected) DlBadge("当前使用", dlOk, dlOkBg)
            }
            Text(subtitle, color = NuvioTheme.extendedColors.textSecondary, style = MaterialTheme.typography.bodySmall)
            if (stats.mounted && stats.totalBytes > 0L && stats.availableBytes >= 0L) {
                val usedFraction = ((stats.totalBytes - stats.availableBytes).toFloat() / stats.totalBytes).coerceIn(0f, 1f)
                LinearProgressIndicator(
                    progress = { usedFraction },
                    modifier = Modifier.fillMaxWidth().height(5.dp).clip(RoundedCornerShape(5.dp)),
                    color = if (selected) NuvioTheme.colors.Primary else NuvioTheme.extendedColors.textSecondary,
                    trackColor = dlHairline
                )
                Text(
                    "剩余可用 ${Formatter.formatFileSize(context, stats.availableBytes)} / 总计 ${Formatter.formatFileSize(context, stats.totalBytes)}",
                    color = NuvioTheme.colors.TextPrimary,
                    style = MaterialTheme.typography.bodySmall,
                    fontWeight = FontWeight.SemiBold
                )
            }
            if (stats.availableBytes < 0) {
                Text(if (stats.mounted) "可用空间未知" else "存储不可写或已断开", color = NuvioTheme.extendedColors.textSecondary)
            }
            pathHint?.let {
                Text(it, color = NuvioTheme.extendedColors.textTertiary, style = MaterialTheme.typography.labelSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
    }
}
