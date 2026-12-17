package app.tvcloud.mobile

import com.nuvio.tv.cloud.CloudCandidate
import com.nuvio.tv.cloud.CloudEngine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray

internal suspend fun magnetCandidates(target: PlayTarget): List<CloudCandidate> = withContext(Dispatchers.IO) {
    val rows = JSONArray(CloudEngine.module.callAttr("magnet_streams", target.ref.kind.api, target.ref.id,
        target.season.takeIf { target.episode > 0 } ?: -1, target.episode.takeIf { it > 0 } ?: -1).toString())
    List(rows.length()) { i ->
        val row = rows.getJSONObject(i)
        val seeds = if (row.isNull("seeders")) "做种数未知" else "做种数 ${row.getInt("seeders")}"
        CloudCandidate(row.toString(), "magnet", row.getString("name"), row.getString("resolution"),
            listOf(row.getString("label"), seeds).filter(String::isNotBlank).joinToString(" · "),
            row.getLong("size"), false, "bt-${row.getString("hash")}-${row.optInt("fileIdx", -1)}", row.getBoolean("wasLastWatched"))
    }
}

internal fun CloudCandidate.downloadRequest(target: PlayTarget): com.nuvio.tv.cloud.CloudDownloadRequest {
    val row = if (provider == "magnet") org.json.JSONObject(ticket) else null
    val sources = row?.optJSONArray("sources")
    val mediaKey = com.nuvio.tv.cloud.CloudLocalSources.mediaKey(target.ref.kind.api, target.ref.id, target.season, target.episode)
    return com.nuvio.tv.cloud.CloudDownloadRequest(
        name = row?.getString("filename") ?: fileName, provider = provider, title = target.label,
        mediaKey = mediaKey, qualityBadge = resolution, estimatedBytes = bytes,
        snapshot = if (row == null) CloudEngine.module.callAttr("download_snapshot", ticket).toString() else null,
        infoHash = row?.getString("hash"), fileIndex = row?.optInt("fileIdx", -1)?.takeIf { target.episode == 0 && it >= 0 },
        trackers = if (sources == null) emptyList() else List(sources.length()) { sources.getString(it) }
            .filter { it.startsWith("tracker:") }.map { it.removePrefix("tracker:") }
    )
}
