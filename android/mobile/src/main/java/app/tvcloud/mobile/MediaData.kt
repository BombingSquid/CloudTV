package app.tvcloud.mobile

import android.content.Context
import android.net.Uri
import android.os.SystemClock
import android.util.LruCache
import com.nuvio.tv.cloud.CloudEngine
import com.nuvio.tv.cloud.FeaturedCatalog
import com.nuvio.tv.cloud.homeCatalogLabel
import com.nuvio.tv.cloud.homeCatalogOrder
import com.nuvio.tv.cloud.imdbTitleId
import com.nuvio.tv.cloud.FeaturedTitle
import com.nuvio.tv.cloud.withPublicCatalogCache
import kotlinx.coroutines.Dispatchers
import com.nuvio.tv.domain.model.WatchProgress
import com.nuvio.tv.domain.model.countryToLanguageCode
import com.nuvio.tv.domain.model.normalizeLanguageCode
import com.nuvio.tv.ui.screens.home.ContinueWatchingItem
import com.nuvio.tv.ui.screens.home.HomeEvent
import com.nuvio.tv.ui.screens.home.contentId
import com.nuvio.tv.ui.screens.home.season
import com.nuvio.tv.ui.screens.home.episode
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import okhttp3.Cache
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Dispatcher
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resumeWithException

internal enum class Kind(val api: String, val label: String) {
    MOVIE("movie", "电影"), SERIES("series", "剧集");
    companion object { fun of(api: String) = entries.first { it.api == api } }
}

private val hdrSourceTags = listOf(
    "杜比视界" to """dv|dovi|dolby[ ._-]*vision|杜比视界""",
    "HDR10+" to """hdr10(?:\+|plus|p)""",
    "HDR10" to "hdr10",
    "HLG" to "hlg",
    "HDR" to "hdr"
).map { (label, tokens) -> label to Regex("""(?i)(?<![a-z0-9])(?:$tokens)(?![a-z0-9])""") }

internal fun hdrSourceLabel(metadata: String): String? =
    hdrSourceTags.firstOrNull { (_, pattern) -> pattern.containsMatchIn(metadata) }?.first

private val titleId = Regex("(?:tmdb:|tt)[0-9]+")

internal data class TitleRef(val kind: Kind, val id: String, val type: String = kind.api) {
    val inCatalog get() = type == kind.api && titleId.matches(id)
    companion object {
        fun fromLibrary(type: String, id: String) =
            TitleRef(Kind.entries.firstOrNull { it.api == type } ?: Kind.MOVIE, id, type)
    }
}

internal fun seasonLabel(season: Int) = if (season == 0) "特别篇" else "第 $season 季"

internal data class Episode(val season: Int, val number: Int, val title: String, val still: String?)

internal data class Title(
    val ref: TitleRef, val name: String, val poster: String?, val backdrop: String?,
    val year: String = "", val genres: List<String> = emptyList(), val synopsis: String = "",
    val runtime: String = "", val rating: String = "", val episodes: List<Episode> = emptyList(),
    val country: String? = null, val searchMetadata: String? = null, val contentLanguage: String? = null
) {
    val metadata get() = (listOf(year) + genres.take(2) + listOf(runtime))
        .filter(String::isNotBlank).joinToString(" · ")
    fun target(episode: Episode? = null) = PlayTarget(
        ref, name, poster, backdrop, episode?.season ?: 0, episode?.number ?: 0, episode?.title.orEmpty(), contentLanguage
    )
}

internal fun FeaturedTitle.asPhoneTitle() = Title(TitleRef(Kind.of(type), id), name, poster, background,
    year = year, synopsis = description.orEmpty(), rating = rating.orEmpty())

internal data class Shelf(val name: String, val kind: Kind, val catalog: String, val genre: String? = null) {
    val weeklyTrend get() = catalog == "tmdb.trending"
}
internal data class CatalogPage(
    val titles: List<Title>, val rawCount: Int, val nextOffset: Int = 0,
    val hasMore: Boolean = rawCount > 0, val duplicatePages: Int = 0
)

internal val shelves = homeCatalogOrder.flatMap { id ->
    val genre = when (id) {
        "tmdb.language" -> "Mandarin"
        else -> null
    }
    Kind.entries.map { kind -> Shelf(requireNotNull(homeCatalogLabel(id, kind.api)), kind, id, genre) }
}

internal object MediaCatalog {
    private const val ROOT = "https://tmdb.elfhosted.com/zh"
    private val releaseYear = Regex("[0-9]{4}")
    private lateinit var context: Context
    private val cache = LruCache<TitleRef, Title>(48)
    private val pages = LruCache<String, Pair<Long, CatalogPage>>(24)
    private val client by lazy {
        OkHttpClient.Builder()
            .cache(Cache(context.cacheDir.resolve("metadata"), 16L * 1024 * 1024))
            .dispatcher(Dispatcher().apply { maxRequestsPerHost = 8 })
            .connectTimeout(8, TimeUnit.SECONDS).callTimeout(14, TimeUnit.SECONDS)
            .build().withPublicCatalogCache()
    }

    fun initialize(app: Context) {
        context = app.applicationContext
    }

    suspend fun browseOptions(): Map<String, Map<String, String>> = withContext(Dispatchers.IO) {
        val data = context.assets.open("browse-options.json").bufferedReader().use { JSONObject(it.readText()) }
        val periods = data.getJSONObject("period")
        val year = java.util.Calendar.getInstance(java.util.Locale.ROOT).get(java.util.Calendar.YEAR)
        val current = linkedMapOf("" to periods.getString(""), "year" to periods.getString("year"))
        for (decade in year / 10 * 10 downTo 1900 step 10) current["d$decade"] = "${decade}年代"
        for (y in year downTo 1900) current["y$y"] = y.toString()
        data.keys().asSequence().associateWith { key ->
            if (key == "period") current else {
                val values = data.getJSONObject(key)
                values.keys().asSequence().associateWith(values::getString)
            }
        }
    }

    fun cachedSearch(kind: Kind, query: String): List<Title>? = cachedPage(searchUrl(kind, query))?.titles

    suspend fun search(kind: Kind, query: String): List<Title> = loadPage(kind, searchUrl(kind, query)).titles

    suspend fun page(shelf: Shelf, skip: Int = 0, refresh: Boolean = false): CatalogPage {
        val page = FeaturedCatalog.homePage(shelf.catalog, shelf.kind.api, skip, refresh, cacheFirstPage = true)
        val titles = page.titles.map(FeaturedTitle::asPhoneTitle).distinctBy(Title::ref)
        return CatalogPage(titles, page.titles.size, skip + 20, page.hasMore)
    }

    private fun searchUrl(kind: Kind, query: String) =
        "$ROOT/catalog/${kind.api}/tmdb.search/search=${Uri.encode(query)}.json"

    private fun cachedPage(url: String): CatalogPage? =
        pages.get(url)?.takeIf { SystemClock.elapsedRealtime() - it.first < 300_000L }?.second

    private suspend fun loadPage(kind: Kind, url: String): CatalogPage {
        cachedPage(url)?.let { return it }
        val rows = get(url) { it.getJSONArray("metas") }
        val objects = rows.objects()
        val ratingIds = objects.map { it.ratingId() }
        val ratings = FeaturedCatalog.ratings(ratingIds)
        return CatalogPage(objects.mapIndexedNotNull { index, item ->
            item.asTitle(kind, rating = ratings[ratingIds[index]].orEmpty())
        }.distinctBy(Title::ref), rows.length()).also { pages.put(url, SystemClock.elapsedRealtime() to it) }
    }

    suspend fun details(ref: TitleRef): Title {
        cachedDetails(ref)?.let { return it }
        val meta = get(metaUrl(ref)) { it.getJSONObject("meta") }
        val ratingId = meta.ratingId() ?: imdbTitleId(null, ref.id, null)
        val rating = FeaturedCatalog.ratings(listOf(ratingId))[ratingId].orEmpty()
        val detail = meta.asTitle(ref.kind, withEpisodes = true, rating = rating) ?: throw IOException("Missing title")
        cache.put(ref, detail)
        cache.put(detail.ref, detail)
        return detail
    }

    fun cachedDetails(ref: TitleRef): Title? = cache.get(ref)

    private fun metaUrl(ref: TitleRef) = "$ROOT/meta/${ref.kind.api}/${Uri.encode(ref.id)}.json"

    private suspend fun <T> get(url: String, decode: (JSONObject) -> T): T = suspendCancellableCoroutine { continuation ->
        val call = client.newCall(Request.Builder().url(url).build())
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) = continuation.resumeWithException(e)

            override fun onResponse(call: Call, response: Response) {
                response.use {
                    if (!continuation.isActive) return
                    continuation.resumeWith(runCatching {
                        if (!response.isSuccessful) throw IOException("HTTP ${response.code}")
                        decode(JSONObject(response.body.string()))
                    })
                }
            }
        })
    }

    private fun JSONObject.ratingId(): String? = imdbTitleId(text("imdb_id"), text("id"),
        optJSONArray("links")?.objects()?.firstOrNull { it.text("category") == "imdb" }?.text("url"))

    internal fun JSONObject.asTitle(kind: Kind, withEpisodes: Boolean = false, rating: String): Title? {
        val ref = TitleRef(kind, text("id")).takeIf { it.inCatalog } ?: return null
        val name = text("name").takeIf(String::isNotBlank) ?: return null
        val today = if (withEpisodes && kind == Kind.SERIES) today() else ""
        val episodes = if (withEpisodes && kind == Kind.SERIES) optJSONArray("videos")?.objects().orEmpty()
            .mapNotNull { item ->
                val s = item.optInt("season", -1)
                val e = item.optInt("episode", 0)
                if (s < 0 || e < 1 || !item.optBoolean("available", true) ||
                    item.text("released").take(10).let { it.length == 10 && it > today }) return@mapNotNull null
                Episode(s, e, item.text("title").ifBlank { item.text("name").ifBlank { "第 ${e} 集" } },
                    artwork(item.text("thumbnail"), "w500"))
            }.distinctBy { it.season to it.number }.sortedWith(compareBy(Episode::season, Episode::number))
        else emptyList()
        return Title(ref, name, artwork(text("poster"), "w500"), artwork(text("background"), "w1280"),
            releaseYear.find(text("releaseInfo").ifBlank { text("year").ifBlank { text("released") } })?.value.orEmpty(),
            (optJSONArray("genres") ?: optJSONArray("genre"))?.let { list -> List(list.length()) { list.optString(it) } }.orEmpty(),
            text("description"), chineseRuntime(text("runtime")), rating, episodes,
            text("country").takeIf(String::isNotBlank),
            if (withEpisodes) JSONObject().put("name", name).put("imdb_id", text("imdb_id")).put("id", text("id"))
                .put("originalTitle", text("originalTitle").ifBlank { text("original_title") })
                .put("originalName", text("originalName").ifBlank { text("original_name") })
                .put("releaseInfo", text("releaseInfo")).put("videos", optJSONArray("videos") ?: JSONArray()).toString() else null,
            normalizeLanguageCode(text("original_language").ifBlank { text("originalLanguage") }.ifBlank { text("language") })
                ?: countryToLanguageCode(text("country")))
    }

    private fun today() = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.ROOT).format(java.util.Date())
}

private fun artwork(raw: String, size: String): String? = raw.takeIf { it.startsWith("https://") }
    ?.let { if (it.startsWith("https://image.tmdb.org/t/p/original/")) it.replace("/t/p/original/", "/t/p/$size/") else it }

private fun chineseRuntime(value: String): String {
    val hours = Regex("(\\d+)\\s*h", RegexOption.IGNORE_CASE).find(value)?.groupValues?.get(1)?.toIntOrNull() ?: 0
    val minutes = Regex("(\\d+)\\s*m", RegexOption.IGNORE_CASE).find(value)?.groupValues?.get(1)?.toIntOrNull()
        ?: value.toIntOrNull() ?: 0
    val total = hours * 60 + minutes
    return if (total <= 0) "" else buildString {
        if (total >= 60) append("${total / 60}小时")
        if (total % 60 != 0) append("${total % 60}分钟")
    }
}

internal fun JSONObject.text(key: String) = optString(key).takeUnless { it == "null" }.orEmpty()
private fun JSONArray.objects(): List<JSONObject> = (0 until length()).mapNotNull(::optJSONObject)

internal data class PlayTarget(
    val ref: TitleRef, val title: String, val poster: String?, val backdrop: String?,
    val season: Int, val episode: Int, val episodeTitle: String,
    val contentLanguage: String? = null,
    val videoId: String = if (episode > 0) "${ref.id}:$season:$episode" else ref.id
) {
    val key get() = "${ref.type}:${ref.id}:$season:$episode:$videoId"
    val label get() = if (episode > 0) "$title · ${seasonLabel(season)}第 ${episode} 集" else title
    fun asTitle() = Title(ref, title, poster, backdrop, contentLanguage = contentLanguage)
    fun json() = JSONObject().put("kind", ref.kind.api).put("id", ref.id).put("title", title)
        .put("poster", poster).put("backdrop", backdrop).put("season", season).put("episode", episode)
        .put("episodeTitle", episodeTitle).put("contentLanguage", contentLanguage).put("videoId", videoId)

    companion object {
        fun from(o: JSONObject) = PlayTarget(
            TitleRef(Kind.of(o.getString("kind")), o.getString("id")), o.getString("title"),
            o.text("poster").ifBlank { null }, o.text("backdrop").ifBlank { null },
            o.optInt("season"), o.optInt("episode"), o.text("episodeTitle"), o.text("contentLanguage").ifBlank { null }, o.getString("videoId")
        )
    }
}

internal data class SavedProgress(
    val target: PlayTarget, val position: Long, val duration: Long, val updated: Long,
    val item: ContinueWatchingItem
) {
    val nextUp get() = item is ContinueWatchingItem.NextUp
    // Next-up dismissal belongs to the previously watched episode that generated the suggestion.
    fun removalEvent() = HomeEvent.OnRemoveContinueWatching(item.contentId(), item.season(), item.episode(), nextUp)
}

internal fun ContinueWatchingItem.phoneProgress(): SavedProgress = when (this) {
    is ContinueWatchingItem.InProgress -> with(progress) {
        SavedProgress(PlayTarget(TitleRef.fromLibrary(contentType, contentId), name, poster, backdrop,
            season ?: 0, episode ?: 0, episodeTitle.orEmpty(), contentLanguage, videoId),
            resolveResumePosition(duration), duration, lastWatched, this@phoneProgress)
    }
    is ContinueWatchingItem.NextUp -> with(info) {
        SavedProgress(PlayTarget(TitleRef.fromLibrary(contentType, contentId), name, poster, backdrop,
            season, episode, episodeTitle.orEmpty(), contentLanguage, videoId), 0, 0, lastWatched, this@phoneProgress)
    }
}

internal fun PlayTarget.watchProgress(position: Long, duration: Long) = WatchProgress(
    contentId = ref.id, contentType = ref.type, name = title, poster = poster, backdrop = backdrop, logo = null,
    videoId = videoId, season = season.takeIf { episode > 0 },
    episode = episode.takeIf { it > 0 }, episodeTitle = episodeTitle.takeIf(String::isNotBlank),
    position = position, duration = duration, lastWatched = System.currentTimeMillis()
)

internal fun String.isCloudPlayback() = CloudEngine.isPlaybackUrl(this)
