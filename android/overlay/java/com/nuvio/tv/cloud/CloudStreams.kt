package com.nuvio.tv.cloud

import android.content.Context
import com.nuvio.tv.core.contracts.StreamSourceGroup
import com.nuvio.tv.core.contracts.StreamSourceProvider
import com.nuvio.tv.domain.model.AddonStreams
import com.nuvio.tv.domain.model.Stream
import com.nuvio.tv.domain.model.StreamBehaviorHints
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.lastOrNull
import kotlinx.coroutines.withContext
import org.json.JSONArray

internal fun CloudDriveSelection.scopeGroups(groups: List<StreamSourceGroup>): List<StreamSourceGroup> {
    val only = onlyKey
    val visible = if (only == null) groups else groups.filter {
        !CloudStreams.isDriveGroup(it.sourceId) || it.sourceId == "tvcloud:$only"
    }
    return prioritize(visible) { it.sourceId.removePrefix("tvcloud:") }
}

internal fun CloudDriveSelection.allows(stream: Stream): Boolean {
    val only = onlyKey ?: return true
    val url = stream.url
    return when {
        url?.startsWith("tvcloud://") == true -> url.startsWith("tvcloud://$only/")
        CloudStreams.isDriveGroup(stream.sourceId) -> stream.sourceId == "tvcloud:$only"
        else -> true
    }
}

internal fun List<Stream>.orderedForCloudDisplay(): List<Stream> {
    val selection = CloudDrivePreferences.selection.value
    return selection.prioritize(sortedByDescending { it.wasLastWatched }) { it.sourceId?.removePrefix("tvcloud:") }
}

internal class CloudStreams(private val context: Context) : StreamSourceProvider {
    companion object {
        const val QUERY_BUDGET_MS = 75_000L
        private val driveGroups = listOf(
            StreamSourceGroup("tvcloud:aliyun", "阿里云盘"),
            StreamSourceGroup("tvcloud:quark", "夸克网盘")
        )
        private val groups = driveGroups + StreamSourceGroup("tvcloud:magnet", "免费磁力")
        private val metadataId = Regex("(?:tt[0-9]+|tmdb:[0-9]+)(?::[0-9]+:[0-9]+)?")
        fun canServe(type: String, id: String) =
            (type == "movie" || type == "series") && metadataId.matches(id)

        fun isDriveGroup(sourceId: String?) = driveGroups.any { it.sourceId == sourceId }

        fun address(type: String, videoId: String, season: Int?, episode: Int?): Triple<String, Int?, Int?>? {
            if (!canServe(type, videoId)) return null
            val id = videoId.split(':')
            val base = if (id.first() == "tmdb") id.take(2).joinToString(":") else id.first()
            val s = if (type == "series") season ?: id.getOrNull(id.lastIndex - 1)?.toIntOrNull() else null
            val e = if (type == "series") episode ?: id.lastOrNull()?.toIntOrNull() else null
            if (type == "series" && (s == null || e == null)) return null
            return Triple(base, s, e)
        }

        fun snapshots(
            groups: List<StreamSourceGroup>, type: String, videoId: String, season: Int?, episode: Int?,
            selection: CloudDriveSelection = CloudDrivePreferences.selection.value
        ): Flow<List<AddonStreams>> {
            val (base, s, e) = address(type, videoId, season, episode) ?: return emptyFlow()
            fun build(candidates: List<CloudCandidate>, complete: Set<String>?): List<AddonStreams> {
                val batches = candidates.withIndex().groupBy { it.value.provider }
                return groups.mapNotNull { group ->
                    val provider = group.sourceId.substringAfter(':')
                    val rows = batches[provider].orEmpty()
                    if (rows.isEmpty() && complete == null) return@mapNotNull null
                    val connected = CloudEngine.isConnectedLocally(provider)
                    val streams = rows.map { (rank, item) ->
                        val copyStatus = if (item.owned) "已有文件" else "播放时转存"
                        val linkStatus = if (connected) "" else " · 需连接"
                        Stream(name = item.resolution, title = item.fileName,
                            description = "${group.addonName} · $copyStatus$linkStatus\n${item.format}",
                            url = "tvcloud://$provider/${item.ticket}?rank=$rank",
                            ytId = null, infoHash = null, fileIdx = null, externalUrl = null,
                            behaviorHints = StreamBehaviorHints(true, null, null, null,
                                videoSize = item.bytes, filename = item.fileName),
                            addonName = group.addonName, addonLogo = null, sourceId = group.sourceId,
                            sourceItemId = item.id, wasLastWatched = item.wasLastWatched)
                    }
                    AddonStreams(group.addonName, null, streams, complete?.contains(provider))
                }
            }
            return kotlinx.coroutines.flow.flow {
                val completed = java.util.concurrent.atomic.AtomicReference<Set<String>>()
                var latest = emptyList<CloudCandidate>()
                CloudEngine.candidates(type, base, s, e, selection, onCompletion = completed::set).collect { candidates ->
                    latest = candidates
                    emit(build(candidates, null))
                }
                completed.get()?.let { emit(build(latest, it)) }
            }.flowOn(Dispatchers.IO)
        }

        fun rememberMagnet(type: String, videoId: String, season: Int?, episode: Int?, hash: String, index: Int?, watchedAt: Long) {
            val (base, s, e) = address(type, videoId, season, episode) ?: return
            CloudEngine.module.callAttr("remember_magnet", type, base, s ?: -1, e ?: -1, hash, index ?: -1, watchedAt)
        }

        private fun magnetResults(group: StreamSourceGroup, type: String, videoId: String, season: Int?, episode: Int?): List<Stream> {
            val (base, s, e) = address(type, videoId, season, episode) ?: return emptyList()
            val result = CloudEngine.module.callAttr("magnet_streams", type, base, s ?: -1, e ?: -1)
            val rows = JSONArray(result.toString())
            return List(rows.length()) { i ->
                val item = rows.getJSONObject(i)
                Stream(name = item.getString("resolution"), title = item.getString("name"),
                    description = (if (item.isNull("seeders")) "做种数未知" else "上报做种数 ${item.getInt("seeders")}") + " · " +
                        "${"%.2f".format(java.util.Locale.ROOT, item.getLong("size") / 1073741824.0)} GB\n" +
                        item.getString("label"),
                    url = null, infoHash = item.getString("hash"),
                    fileIdx = item.optInt("fileIdx", -1).takeIf { it >= 0 },
                    ytId = null, externalUrl = null,
                    sources = item.optJSONArray("sources")?.let { sources ->
                        List(sources.length()) { index -> sources.getString(index) }
                    },
                    behaviorHints = StreamBehaviorHints(true, null, null, null,
                        videoSize = item.getLong("size"), filename = item.getString("filename")),
                    addonName = group.addonName, addonLogo = null, sourceId = group.sourceId,
                    wasLastWatched = item.getBoolean("wasLastWatched"))
            }
        }
    }

    override fun isHandledId(videoId: String?) = false

    override suspend fun directStreams(videoId: String): List<AddonStreams> = emptyList()

    override fun matchSourceGroups(type: String) = groups.takeIf { type == "movie" || type == "series" }.orEmpty()

    override fun isMatchSourceId(providerAddonId: String) = groups.any { it.sourceId == providerAddonId }

    override suspend fun resolveMatchStreams(sourceId: String, type: String, videoId: String, season: Int?, episode: Int?): List<Stream> =
        withContext(Dispatchers.IO) {
            val selection = CloudDrivePreferences.selection.value
            val group = selection.scopeGroups(groups).firstOrNull { it.sourceId == sourceId } ?: return@withContext emptyList()
            if (sourceId == "tvcloud:magnet") {
                return@withContext magnetResults(group, type, videoId, season, episode)
            }
            snapshots(listOf(group), type, videoId, season, episode, selection).lastOrNull()?.firstOrNull()?.streams.orEmpty()
        }

    override fun isDeferredUrl(url: String?) = url?.startsWith("tvcloud://") == true

    override suspend fun resolveDeferredUrl(url: String, forceMint: Boolean, onStatus: (String) -> Unit): String? {
        val uri = android.net.Uri.parse(url)
        val provider = uri.host?.takeIf { it == "aliyun" || it == "quark" } ?: throw CloudPlaybackFailure("source")
        val ticket = uri.lastPathSegment?.takeIf { it.matches(Regex("[A-Za-z0-9_-]{32}")) }
            ?: throw CloudPlaybackFailure("source")
        return CloudEngine.openSource(context, provider, ticket, "授权完成后将自动续播所选片源") {
            onStatus(it.status)
        }
    }
}
