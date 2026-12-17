package com.nuvio.tv.cloud

import android.content.Context
import android.net.Uri
import android.os.Environment
import android.os.StatFs
import android.util.AtomicFile
import com.nuvio.tv.domain.model.Stream
import java.io.File
import java.io.FileNotFoundException
import java.util.UUID
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

private val downloadJson = Json { ignoreUnknownKeys = true }

@Serializable
internal data class CloudDownloadRequest(
    val id: String = UUID.randomUUID().toString(),
    val name: String,
    val provider: String,
    val snapshot: String? = null,
    val infoHash: String? = null,
    val fileIndex: Int? = null,
    val trackers: List<String> = emptyList(),
    val estimatedBytes: Long = 0L,
    val qualityBadge: String? = null,
    val title: String? = null,
    val mediaKey: String? = null
) {
    companion object {
        fun supports(stream: Stream): Boolean = stream.isTorrent() ||
            stream.url?.startsWith("tvcloud://aliyun/") == true ||
            stream.url?.startsWith("tvcloud://quark/") == true

        fun fromStream(stream: Stream, title: String?, mediaKey: String?): CloudDownloadRequest {
            require(supports(stream))
            val name = stream.behaviorHints?.filename ?: stream.title ?: "video.mkv"
            val estimatedBytes = (stream.behaviorHints?.videoSize ?: 0L).coerceAtLeast(0L)
            val quality = com.nuvio.tv.ui.screens.player.releaseSpecification(
                listOfNotNull(stream.quality, stream.name, stream.title, stream.description, name).joinToString(" ")
            ).ifBlank { null }
            if (stream.isTorrent()) {
                return CloudDownloadRequest(
                    name = name, provider = "magnet", infoHash = stream.getEffectiveInfoHash(),
                    fileIndex = stream.getEffectiveFileIdx(),
                    trackers = stream.sources.orEmpty().filter { it.startsWith("tracker:") }
                        .map { it.removePrefix("tracker:") },
                    estimatedBytes = estimatedBytes,
                    qualityBadge = quality, title = title, mediaKey = mediaKey
                )
            }
            val uri = Uri.parse(stream.url)
            val snapshot = CloudEngine.module.callAttr("download_snapshot", uri.lastPathSegment).toString()
            return CloudDownloadRequest(
                name = name,
                provider = requireNotNull(uri.host),
                snapshot = snapshot,
                estimatedBytes = estimatedBytes,
                qualityBadge = quality, title = title, mediaKey = mediaKey
            )
        }


    }
}

@Serializable
internal enum class CloudDownloadStatus { QUEUED, DOWNLOADING, DONE, FAILED, CANCELLED }

@Serializable
internal data class CloudDownloadTask(
    val request: CloudDownloadRequest,
    val folderUri: String?,
    val folderName: String,
    val status: CloudDownloadStatus = CloudDownloadStatus.QUEUED,
    val fileUri: String? = null,
    val totalBytes: Long = 0,
    val writtenBytes: Long = 0,
    val speedBytes: Long = 0,
    val error: String? = null,
    val etag: String? = null,
    val needsAuthorization: Boolean = false
)

internal object CloudDownloads {
    private val mutableTasks = MutableStateFlow<List<CloudDownloadTask>>(emptyList())
    val tasks = mutableTasks.asStateFlow()
    private var file: AtomicFile? = null

    @Synchronized
    fun load(context: Context) {
        if (file != null) return
        val target = AtomicFile(File(context.filesDir, "downloads.json"))
        val loaded = try {
            downloadJson.decodeFromString<List<CloudDownloadTask>>(target.openRead().bufferedReader().use { it.readText() })
        } catch (error: FileNotFoundException) {
            if (target.baseFile.exists() || File(target.baseFile.path + ".bak").exists()) throw error
            emptyList()
        }
        file = target
        val files = CloudDownloadFiles(context)
        val recovered = loaded.map { task ->
            if (task.status == CloudDownloadStatus.DONE) return@map task
            val written = runCatching { files.partial(task).length() }.getOrDefault(task.writtenBytes)
            when (task.status) {
                CloudDownloadStatus.QUEUED, CloudDownloadStatus.DOWNLOADING ->
                    task.copy(status = CloudDownloadStatus.FAILED, writtenBytes = written, speedBytes = 0,
                        error = "下载已中断，请重试")
                else -> task.copy(writtenBytes = written)
            }
        }
        try {
            persist(recovered)
            mutableTasks.value = recovered
        } catch (error: Exception) {
            file = null
            throw error
        }
    }

    @Synchronized
    fun enqueue(task: CloudDownloadTask, startService: () -> Unit = {}) {
        check(file != null)
        check(mutableTasks.value.none { it.request.id == task.request.id })
        // The service takes this same lock in load() before it can drain the queue.
        startService()
        replace(mutableTasks.value + task)
    }

    @Synchronized
    fun update(id: String, persist: Boolean = true, transform: (CloudDownloadTask) -> CloudDownloadTask) {
        val updated = mutableTasks.value.map { if (it.request.id == id) transform(it) else it }
        if (persist) replace(updated) else mutableTasks.value = updated
    }

    @Synchronized
    fun remove(id: String) = replace(mutableTasks.value.filterNot { it.request.id == id })

    private fun replace(tasks: List<CloudDownloadTask>) {
        persist(tasks)
        mutableTasks.value = tasks
    }

    private fun persist(tasks: List<CloudDownloadTask>) {
        val target = checkNotNull(file)
        val output = target.startWrite()
        try {
            output.write(downloadJson.encodeToString(tasks).toByteArray(Charsets.UTF_8))
            target.finishWrite(output)
        } catch (error: Exception) {
            target.failWrite(output)
            throw error
        }
    }
}

internal fun safeDownloadName(name: String): String {
    val leaf = name.substringAfterLast('/').substringAfterLast('\\')
        .replace(Regex("[\\p{Cntrl}]"), "_").trim(' ', '.')
        .ifEmpty { "video.mkv" }
    return if (leaf.length <= 64) leaf else leaf.take(48) + "." + leaf.substringAfterLast('.', "mkv").take(8)
}

internal data class StorageSpaceStats(val availableBytes: Long, val totalBytes: Long, val mounted: Boolean) {
    fun problem(estimated: Long, removable: Boolean): String? = when {
        !mounted -> if (removable) "外接存储未连接或不可写，请更换位置" else "本机存储不可写"
        availableBytes >= 0 && estimated > availableBytes -> "可用空间不足，请更换保存位置"
        else -> null
    }
}

internal enum class OfflineFileState(val label: String) {
    READY("可离线播放"), MISSING("文件已移走或不可读"), UNMOUNTED("请接回硬盘")
}

internal class CloudDownloadFiles(private val context: Context) {
    private fun directory(task: CloudDownloadTask, forReading: Boolean = false): File {
        val folder = task.folderUri ?: return File(context.filesDir, "downloads")
        val uri = Uri.parse(folder)
        check(uri.scheme == "file") { "无效的下载目录" }
        val directory = File(requireNotNull(uri.path))
        val state = Environment.getExternalStorageState(directory)
        check(state == Environment.MEDIA_MOUNTED || (forReading && state == Environment.MEDIA_MOUNTED_READ_ONLY)) {
            "所选存储设备未连接或不可写"
        }
        return directory
    }

    private fun readableFile(folder: File, task: CloudDownloadTask): File? =
        File(folder, name(task)).takeIf { it.isFile && it.canRead() }

    fun readableFile(task: CloudDownloadTask): File? = runCatching {
        readableFile(directory(task, forReading = true), task)
    }.getOrNull()

    fun offlineState(task: CloudDownloadTask): OfflineFileState {
        val folder = runCatching { directory(task, forReading = true) }.getOrElse { return OfflineFileState.UNMOUNTED }
        return if (readableFile(folder, task) != null) OfflineFileState.READY else OfflineFileState.MISSING
    }

    fun stats(folderUri: String?): StorageSpaceStats = runCatching {
        val dir = if (folderUri == null) {
            File(context.filesDir, "downloads").apply { if (!exists()) mkdirs() }
        } else {
            val uri = Uri.parse(folderUri)
            check(uri.scheme == "file")
            val target = File(requireNotNull(uri.path))
            check(Environment.getExternalStorageState(target) == Environment.MEDIA_MOUNTED)
            target.apply { if (!exists()) mkdirs() }
        }
        check(dir.isDirectory && dir.canWrite())
        val stat = runCatching { StatFs(dir.path) }.getOrNull()
        StorageSpaceStats(stat?.availableBytes ?: -1, stat?.totalBytes ?: -1, mounted = true)
    }.getOrElse { StorageSpaceStats(availableBytes = -1L, totalBytes = -1L, mounted = false) }

    private fun name(task: CloudDownloadTask): String =
        UUID.fromString(task.request.id).toString() + "_" + safeDownloadName(task.request.name)

    fun completed(task: CloudDownloadTask): File = File(directory(task), name(task))

    fun partial(task: CloudDownloadTask): File = File(directory(task), name(task) + ".part")

    fun finish(task: CloudDownloadTask, part: File): File {
        val target = completed(task)
        check(!target.exists() && part.renameTo(target)) { "无法保存已下载文件" }
        return target
    }

    fun delete(task: CloudDownloadTask) {
        val directory = directory(task)
        for (suffix in listOf("", ".part")) {
            val file = File(directory, name(task) + suffix)
            check(!file.exists() || file.delete()) { "无法删除下载文件" }
        }
    }
}
