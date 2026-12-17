package com.nuvio.tv.cloud

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import android.system.ErrnoException
import android.system.OsConstants
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.nuvio.engine.NuvioEngine
import com.nuvio.tv.core.torrent.DefaultTorrentTrackers
import com.nuvio.tv.core.torrent.TorrentSettings
import com.nuvio.tv.core.torrent.buildMagnetUri
import com.nuvio.tv.core.torrent.buildTorrentEngineConfig
import com.nuvio.tv.core.torrent.torrentEpisodeFileIndex
import dagger.hilt.android.AndroidEntryPoint
import java.io.File
import javax.inject.Inject
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.withContext

@AndroidEntryPoint
internal class CloudDownloadService : Service() {
    @Inject lateinit var torrentSettings: TorrentSettings
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val commands = Mutex()
    private var worker: Job? = null
    private var currentJob: Job? = null
    private var currentId: String? = null
    private var lastStartId = 0
    private var pendingCommands = 0

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStartId = startId
        try {
            ServiceCompat.startForeground(this, 0x7EC2, notification("准备下载", 0, 0),
                if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0)
        } catch (_: Exception) {
            stopSelf(startId)
            return START_NOT_STICKY
        }
        pendingCommands += 1
        scope.launch {
            try {
                commands.withLock {
                    withContext(Dispatchers.IO) { CloudDownloads.load(this@CloudDownloadService) }
                    val id = intent?.getStringExtra("id") ?: return@withLock
                    when (intent.action) {
                        "cancel", "delete" -> {
                            withContext(Dispatchers.IO) {
                                CloudDownloads.update(id) { task ->
                                    if (task.status in setOf(CloudDownloadStatus.QUEUED, CloudDownloadStatus.DOWNLOADING)) {
                                        task.copy(status = CloudDownloadStatus.CANCELLED, speedBytes = 0, error = null)
                                    } else task
                                }
                            }
                            if (currentId == id) currentJob?.cancelAndJoin()
                            if (intent.action == "delete") {
                                withContext(Dispatchers.IO) {
                                    CloudDownloads.tasks.value.firstOrNull { it.request.id == id }?.let {
                                        CloudDownloadFiles(this@CloudDownloadService).delete(it)
                                    }
                                    CloudDownloads.remove(id)
                                }
                            }
                        }
                        "retry" -> withContext(Dispatchers.IO) {
                            CloudDownloads.update(id) { task ->
                                if (task.status in setOf(CloudDownloadStatus.FAILED, CloudDownloadStatus.CANCELLED)) {
                                    task.copy(status = CloudDownloadStatus.QUEUED, error = null, needsAuthorization = false, speedBytes = 0)
                                } else task
                            }
                        }
                    }
                }
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                val id = intent?.getStringExtra("id")
                if (id != null) withContext(Dispatchers.IO) {
                    CloudDownloads.update(id) { it.copy(error = "操作失败，请检查存储设备和目录权限") }
                }
            } finally {
                pendingCommands -= 1
                if (scope.isActive) startWorker()
            }
        }
        return START_NOT_STICKY
    }

    private fun startWorker() {
        if (pendingCommands > 0 || worker?.isActive == true) return
        worker = scope.launch {
            try {
                while (isActive && pendingCommands == 0) {
                    val task = CloudDownloads.tasks.value.firstOrNull { it.status == CloudDownloadStatus.QUEUED } ?: break
                    currentId = task.request.id
                    currentJob = launch(Dispatchers.IO) { download(task) }
                    currentJob?.join()
                    currentJob = null
                    currentId = null
                }
            } finally {
                worker = null
                if (pendingCommands == 0) {
                    if (scope.isActive && CloudDownloads.tasks.value.any { it.status == CloudDownloadStatus.QUEUED }) {
                        startWorker()
                    } else stopSelfResult(lastStartId)
                }
            }
        }
    }

    private suspend fun download(task: CloudDownloadTask) {
        val id = task.request.id
        val files = CloudDownloadFiles(this)
        var engine: NuvioEngine? = null
        var streamId: String? = null
        var part: File? = null
        val cache = File(cacheDir, "download-engine")
        val wakeLock = (getSystemService(POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "$packageName:downloads")
        try {
            wakeLock.acquire()
            val partial = files.partial(task)
            part = partial
            val completed = files.completed(task)
            CloudDownloads.update(id) {
                if (it.status != CloudDownloadStatus.QUEUED) throw CancellationException()
                it.copy(status = CloudDownloadStatus.DOWNLOADING, writtenBytes = partial.length(), error = null)
            }
            if (completed.isFile && !partial.exists() && completed.length() > 0L &&
                (task.totalBytes == 0L || completed.length() == task.totalBytes)) {
                CloudDownloads.update(id) {
                    if (it.status != CloudDownloadStatus.DOWNLOADING) throw CancellationException()
                    it.copy(status = CloudDownloadStatus.DONE, fileUri = Uri.fromFile(completed).toString(),
                        writtenBytes = completed.length(), totalBytes = completed.length(), speedBytes = 0, etag = null)
                }
                return
            }
            check(!completed.exists()) { "目标文件已存在" }
            val directory = checkNotNull(partial.parentFile)
            check(directory.isDirectory || directory.mkdirs()) { "无法创建下载目录" }
            val request = task.request
            var torrentSize: Long? = null
            val url = if (request.provider == "magnet") {
                val settings = torrentSettings.settings.first()
                check(settings.p2pEnabled) { "请先在播放设置中启用 P2P" }
                val stateDirectory = File(cache, "state")
                val cacheDirectory = File(cache, "cache")
                check(stateDirectory.isDirectory || stateDirectory.mkdirs()) { "无法创建磁力下载状态目录" }
                check(cacheDirectory.isDirectory || cacheDirectory.mkdirs()) { "无法创建磁力下载缓存目录" }
                val config = buildTorrentEngineConfig(
                    stateDirectory, cacheDirectory,
                    settings.enableUpload, settings.torrentProfile, 256L * 1024 * 1024
                )
                val active = NuvioEngine.create(config)
                engine = active
                withTimeoutOrNull(90_000L) {
                    val torrentId = active.addMagnet(buildMagnetUri(checkNotNull(request.infoHash), DefaultTorrentTrackers + request.trackers))
                    val fileIndex = request.fileIndex ?: torrentEpisodeFileIndex(active.files(torrentId), request.name)
                    val stream = active.prepareStream(torrentId, fileIndex, request.name)
                    streamId = stream.id
                    check(stream.fileSize > 0) { "磁力文件长度无效" }
                    torrentSize = stream.fileSize
                    stream.url
                } ?: throw MagnetDownloadException("获取磁力文件信息超时，请重试或选择其他片源")
            } else {
                val resolved = CloudEngine.module.callAttr("mint_download", checkNotNull(request.snapshot)).toString()
                if (resolved.isEmpty()) throw DownloadAuthorizationExpired()
                check(CloudEngine.isPlaybackUrl(resolved))
                resolved
            }
            kotlinx.coroutines.currentCoroutineContext().ensureActive()
            var lastTime = SystemClock.elapsedRealtime()
            var lastBytes = partial.length()
            val size = CloudDownloadTransfer().save(url, partial, task.totalBytes, task.etag, torrentSize, started = { written, total, etag ->
                CloudDownloads.update(id) {
                    if (it.status != CloudDownloadStatus.DOWNLOADING) throw CancellationException()
                    it.copy(writtenBytes = written, totalBytes = total, speedBytes = 0, etag = etag, fileUri = null)
                }
                lastBytes = written
                lastTime = SystemClock.elapsedRealtime()
            }) { written, total ->
                val now = SystemClock.elapsedRealtime()
                if (now - lastTime >= 1000 || (total > 0 && written == total)) {
                    val speed = (written - lastBytes) * 1000 / (now - lastTime).coerceAtLeast(1)
                    CloudDownloads.update(id, persist = false) { current ->
                        if (current.status == CloudDownloadStatus.DOWNLOADING) {
                            current.copy(writtenBytes = written, totalBytes = total, speedBytes = speed)
                        } else current
                    }
                    (getSystemService(NOTIFICATION_SERVICE) as NotificationManager).notify(0x7EC2,
                        notification(request.name, written, total))
                    lastTime = now
                    lastBytes = written
                }
            }
            kotlinx.coroutines.currentCoroutineContext().ensureActive()
            withContext(NonCancellable) {
                CloudDownloads.update(id) {
                    if (it.status != CloudDownloadStatus.DOWNLOADING) throw CancellationException()
                    val saved = files.finish(task, partial)
                    it.copy(status = CloudDownloadStatus.DONE, fileUri = Uri.fromFile(saved).toString(),
                        writtenBytes = size, totalBytes = size, speedBytes = 0, error = null, etag = null)
                }
            }
        } catch (error: Exception) {
            withContext(NonCancellable) {
                CloudDownloads.update(id) { current ->
                    val written = part?.takeIf { it.isFile }?.length() ?: current.writtenBytes
                    if (current.status == CloudDownloadStatus.CANCELLED) {
                        return@update current.copy(writtenBytes = written, speedBytes = 0)
                    }
                    val errno = generateSequence<Throwable>(error) { it.cause }.filterIsInstance<ErrnoException>().firstOrNull()?.errno
                    if (task.request.provider == "magnet" && error !is CancellationException) {
                        val stats = engine?.stats?.value
                        android.util.Log.w("TVCloud", "Magnet download failed: ${error.javaClass.simpleName} " +
                            "written=$written total=${current.totalBytes} peers=${stats?.connectedPeers} errno=$errno")
                    }
                    current.copy(status = CloudDownloadStatus.FAILED, writtenBytes = written, speedBytes = 0,
                        needsAuthorization = error is DownloadAuthorizationExpired,
                        error = when {
                            error is DownloadAuthorizationExpired -> error.message
                            error is CancellationException -> "下载已中断，请重试"
                            errno == OsConstants.ENOSPC -> "存储空间不足，请释放空间后继续下载"
                            errno == OsConstants.EFBIG -> "文件超过目标存储支持的大小，请换用支持大文件的存储"
                            error is MagnetDownloadException -> error.message
                            task.request.provider == "magnet" -> "磁力下载失败，请检查节点连接、存储空间及设备后重试"
                            else -> "下载失败，请检查网络、登录状态及存储空间后重试"
                        })
                }
            }
        } finally {
            withContext(NonCancellable) {
                try {
                    val active = engine
                    if (active != null) {
                        try { streamId?.let { active.stopStream(it) } } finally { active.close() }
                        cache.deleteRecursively()
                    }
                } catch (_: Exception) {
                    android.util.Log.w("TVCloud", "Download engine cleanup failed")
                } finally {
                    if (wakeLock.isHeld) wakeLock.release()
                }
            }
        }
    }

    private fun notification(title: String, written: Long, total: Long): Notification {
        val manager = getSystemService(NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26) manager.createNotificationChannel(
            NotificationChannel("downloads", "下载", NotificationManager.IMPORTANCE_LOW))
        val launch = packageManager.getLaunchIntentForPackage(packageName) ?: Intent()
        return NotificationCompat.Builder(this, "downloads")
            .setSmallIcon(android.R.drawable.stat_sys_download).setContentTitle(title)
            .setContentText(if (total > 0) "${written * 100 / total}%" else "正在连接下载源")
            .setProgress(100, if (total > 0) (written * 100 / total).toInt().coerceIn(0, 100) else 0, total <= 0)
            .setOngoing(true).setOnlyAlertOnce(true)
            .setContentIntent(PendingIntent.getActivity(this, 0, launch, PendingIntent.FLAG_IMMUTABLE))
            .build()
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        scope.cancel()
        stopSelf()
    }

    override fun onDestroy() {
        scope.cancel()
        CloudDownloads.tasks.value.filter { it.status == CloudDownloadStatus.QUEUED }.forEach { task ->
            try {
                CloudDownloads.update(task.request.id) {
                    it.copy(status = CloudDownloadStatus.FAILED, error = "下载服务已停止，请重试")
                }
            } catch (_: Exception) {
                android.util.Log.w("TVCloud", "Could not persist interrupted download")
            }
        }
        super.onDestroy()
    }

    companion object {
        fun command(context: Context, action: String = "start", id: String? = null) {
            val intent = Intent(context, CloudDownloadService::class.java).setAction(action).putExtra("id", id)
            val started = if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(intent) else context.startService(intent)
            checkNotNull(started) { "无法启动下载服务，请重试" }
        }
    }
}
