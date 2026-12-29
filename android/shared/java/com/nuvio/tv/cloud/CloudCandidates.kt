package com.nuvio.tv.cloud

import androidx.annotation.Keep
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.buffer
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.withContext
import kotlinx.coroutines.launch
import java.util.concurrent.atomic.AtomicBoolean
import org.json.JSONArray
import com.chaquo.python.PyException

internal data class CloudSubtitle(val name: String, val url: String, val language: String)

internal fun CloudEngine.playbackSubtitles(url: String): List<CloudSubtitle> {
    if (!isPlaybackUrl(url) || "/tvcloud/" !in url) return emptyList()
    val rows = JSONArray(module.callAttr("playback_subtitles", url).toString())
    return List(rows.length()) { i ->
        val row = rows.getJSONObject(i)
        val name = row.getString("name")
        val tags = name.lowercase().substringBeforeLast('.').split(Regex("""[^\p{L}\p{N}]+"""))
        val language = when {
            tags.any { it in setOf("cht", "hant", "zht", "tw") || it.contains("繁") } -> "zh-TW"
            tags.any { it in setOf("chs", "hans", "zhc", "cn") || it.contains("简") || it.contains("簡") } -> "zh-CN"
            tags.any { it in setOf("zh", "zho", "chi") || it in setOf("中文", "中英", "双语", "雙語") } -> "zh"
            tags.any { it in setOf("en", "eng", "english", "英文") } -> "en"
            tags.any { it in setOf("ja", "jp", "jpn", "日文") } -> "ja"
            else -> "und"
        }
        CloudSubtitle(name, row.getString("url"), language)
    }
}

internal data class CloudCandidate(
    val ticket: String,
    val provider: String,
    val fileName: String,
    val resolution: String,
    val format: String,
    val bytes: Long,
    val owned: Boolean,
    val id: String,
    val wasLastWatched: Boolean
)

@Keep
internal class CloudCandidateObserver(
    private val receive: (String) -> Unit,
    private val complete: (Set<String>) -> Unit
) {
    fun publish(rows: String) = receive(rows)
    fun publishCompletion(providers: String) {
        val values = JSONArray(providers)
        complete((0 until values.length()).mapTo(mutableSetOf()) { values.getString(it) })
    }
    private val cancelled = AtomicBoolean(false)
    fun isCancelled() = cancelled.get()
    private val active = java.util.concurrent.ConcurrentHashMap.newKeySet<okhttp3.Call>()
    fun register(call: okhttp3.Call) {
        active.add(call)
        if (isCancelled()) call.cancel()
    }
    fun finished(call: okhttp3.Call) { active.remove(call) }
    fun cancel() {
        cancelled.set(true)
        active.forEach { it.cancel() }
    }
}

internal suspend fun CloudEngine.preloadIndex(type: String, id: String, metadata: String) {
    delay(400)
    withContext(Dispatchers.IO) {
        try {
            module.callAttr("preload_index", type, id, metadata)
        } catch (_: PyException) {
            // A failed warmup can be retried through the normal lookup.
        }
    }
}

internal fun CloudEngine.candidates(
    type: String, id: String, season: Int? = null, episode: Int? = null,
    selection: CloudDriveSelection = CloudDrivePreferences.selection.value,
    onCompletion: (Set<String>) -> Unit = {}
): Flow<List<CloudCandidate>> = channelFlow {
    val revision = generation()
    val preferences = selection.forSearch(false)
    if (CloudDrivePreferences.selection.value != preferences) return@channelFlow
    fun current() = generation() == revision && CloudDrivePreferences.selection.value == preferences
    val observer = CloudCandidateObserver({ rows ->
        if (current()) trySend(rows)
    }, { completed -> if (current()) onCompletion(completed) })
    val settingsWatch = launch {
        CloudDrivePreferences.selection.first { it != preferences }
        close(kotlinx.coroutines.CancellationException("Drive selection changed"))
    }
    launch(Dispatchers.IO) {
        try {
            check(current())
            val result = module.callAttr("streams", "all", type, id, season ?: -1, episode ?: -1,
                revision, observer, null, 25, selection.onlyKey).toString()
            check(current())
            send(result)
            close()
        } catch (error: Exception) {
            close(error)
        }
    }
    awaitClose {
        settingsWatch.cancel()
        observer.cancel()
    }
}.buffer(Channel.CONFLATED).distinctUntilChanged().map { payload ->
    val rows = JSONArray(payload)
    val candidates = List(rows.length()) { index ->
        val row = rows.getJSONObject(index)
        CloudCandidate(
            row.getString("ticket"), row.getString("provider"), row.getString("name"),
            row.getString("resolution"), row.getString("label"), row.getLong("size"),
            row.getBoolean("owned"), row.getString("id"), row.getBoolean("wasLastWatched")
        )
    }
    selection.prioritize(candidates) { it.provider }
}
