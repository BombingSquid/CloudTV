package com.nuvio.tv.cloud

import android.net.Uri
import android.util.Log
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.nuvio.tv.domain.model.Stream
import com.nuvio.tv.domain.model.StreamBehaviorHints
import java.security.MessageDigest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.onStart
import org.json.JSONObject

internal object CloudLocalSources {
    const val label = "已下载"
    const val id = "tvcloud:local"

    fun mediaKey(type: String, videoId: String, season: Int?, episode: Int?): String? {
        if (type.isBlank() || videoId.isBlank()) return null
        if (CloudStreams.canServe(type, videoId)) {
            val (base, s, e) = CloudStreams.address(type, videoId, season, episode) ?: return null
            return if (type == "series") "$type|$base:$s:$e" else "$type|$base"
        }
        val suffix = if (type == "series" && season != null && episode != null) ":$season:$episode" else ""
        return "$type|${videoId.removeSuffix(suffix)}$suffix"
    }

    // Older downloads have the provider's file identity but no catalog or episode ID.
    private fun matchesOriginal(request: CloudDownloadRequest, streams: List<Stream>): Boolean {
        if (streams.isEmpty()) return false
        if (request.provider == "magnet") {
            return !request.infoHash.isNullOrBlank() && streams.any {
                it.isTorrent() && request.infoHash.equals(it.getEffectiveInfoHash(), ignoreCase = true) &&
                    request.fileIndex == it.getEffectiveFileIdx() &&
                    (request.fileIndex != null || request.name == (it.behaviorHints?.filename ?: it.title))
            }
        }
        val item = runCatching { JSONObject(request.snapshot ?: return false) }.getOrNull() ?: return false
        val path = item.optString("path").takeIf { !item.isNull("path") && it.isNotEmpty() }
        val identity = path ?: run {
            if (item.isNull("share_id") || item.isNull("file_id")) return false
            "${request.provider}:${item.getString("share_id")}:${item.getString("file_id")}"
        }
        val hash = MessageDigest.getInstance("SHA-256").digest(identity.toByteArray())
        val sourceItemId = hash.take(12).joinToString("") { "%02x".format(it) }
        return streams.any { it.sourceId == "tvcloud:${request.provider}" && it.sourceItemId == sourceItemId }
    }

    fun streams(files: CloudDownloadFiles, tasks: List<CloudDownloadTask>, key: String?, remote: List<Stream>): List<Stream> =
        tasks.mapNotNull { task ->
            val request = task.request
            if (task.status != CloudDownloadStatus.DONE || key == null) return@mapNotNull null
            if (request.mediaKey?.let { it == key } ?: matchesOriginal(request, remote)) {
                val file = files.readableFile(task) ?: return@mapNotNull null
                Stream(name = request.qualityBadge, title = request.name, description = null, url = Uri.fromFile(file).toString(),
                    ytId = null, infoHash = null, fileIdx = null, externalUrl = null,
                    behaviorHints = StreamBehaviorHints(true, null, null, null, videoSize = file.length(), filename = request.name),
                    addonName = label, addonLogo = null, sourceId = id, sourceItemId = request.id)
            } else null
        }

    fun isReadable(files: CloudDownloadFiles, stream: Stream): Boolean {
        val task = CloudDownloads.tasks.value.firstOrNull {
            it.request.id == stream.sourceItemId && it.status == CloudDownloadStatus.DONE
        } ?: return false
        val file = files.readableFile(task) ?: return false
        return Uri.fromFile(file).toString() == stream.url
    }
}

@Composable
internal fun rememberLocalSources(mediaKey: String?, remote: List<Stream>, revision: Int): List<Stream>? {
    val context = LocalContext.current.applicationContext
    val storage = storageRevision(context)
    return key(mediaKey) {
        val flow = remember(context, mediaKey, remote, storage, revision) {
            val files = CloudDownloadFiles(context)
            CloudDownloads.tasks.onStart { CloudDownloads.load(context) }
                .map { tasks -> tasks.filter { it.status == CloudDownloadStatus.DONE } }.distinctUntilChanged()
                .map { CloudLocalSources.streams(files, it, mediaKey, remote) }
                .catch { error ->
                    Log.w("CloudLocalSources", "无法读取本地下载", error)
                    emit(emptyList())
                }
                .flowOn(Dispatchers.IO)
        }
        flow.collectAsStateWithLifecycle(initialValue = null).value
    }
}
