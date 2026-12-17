package com.nuvio.tv.cloud

import com.chaquo.python.PyException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.io.IOException
import java.util.Locale
import java.util.concurrent.TimeUnit

internal const val FEATURED_TITLE = "精选片单"

internal data class FeaturedCategory(
    val id: String, val title: String, val description: String, val cover: String, val lists: List<FeaturedList>
)

internal data class FeaturedList(
    val id: String, val title: String, val types: List<String> = listOf("movie"), val minVotes: Int = 0
) {
    val description: String
        get() = if (minVotes > 0) {
            (if (id.startsWith("classic-")) "上映或首播满十年 · " else "") +
                "TMDB 评分 ≥ 8.0 · 至少 $minVotes 人评价"
        } else "按 TMDB 热度排序"
}

private val tv = listOf("tv")
private val movieAndTv = listOf("movie", "tv")

internal val featuredCategories = listOf(
    FeaturedCategory("rated", "高分与经典", "口碑佳作与经典作品", "pNjh59JSxChQktamG3LMp9ZoQzp.jpg", listOf(
        FeaturedList("rated-movie", "高分电影", minVotes = 10000),
        FeaturedList("rated-tv", "高分剧集", types = tv, minVotes = 2000),
        FeaturedList("classic-movie", "经典电影", minVotes = 1000),
        FeaturedList("classic-tv", "经典剧集", types = tv, minVotes = 200),
    )),
    FeaturedCategory("movies", "题材电影", "按喜欢的题材找电影", "xJHokMbljvjADYdit5fK5VQsXEG.jpg", listOf(
        FeaturedList("action-movie", "动作冒险"),
        FeaturedList("fantasy-movie", "科幻奇幻"),
        FeaturedList("crime-movie", "悬疑犯罪"),
        FeaturedList("comedy-movie", "轻松喜剧"),
        FeaturedList("romance-movie", "爱情"),
        FeaturedList("family-movie", "家庭"),
    )),
    FeaturedCategory("series", "题材剧集", "从悬疑推理到都市生活", "56v2KjBlU4XaOv9rVYEQypROD7P.jpg", listOf(
        FeaturedList("crime-tv", "悬疑犯罪", types = tv),
        FeaturedList("fantasy-tv", "科幻奇幻", types = tv),
        FeaturedList("action-tv", "动作冒险", types = tv),
        FeaturedList("romance-tv", "都市情感", types = tv),
        FeaturedList("history-tv", "古装历史", types = tv),
        FeaturedList("comedy-tv", "轻松喜剧", types = tv),
    )),
    FeaturedCategory("variety", "综艺", "舞台、旅行与竞技节目", "x8pSFa3BXyVpkjHyn7YxmLyhjoh.jpg", listOf(
        FeaturedList("popular-variety", "热门综艺", types = tv),
        FeaturedList("music-variety", "音乐舞台", types = tv),
        FeaturedList("comedy-variety", "喜剧脱口秀", types = tv),
        FeaturedList("travel-variety", "旅行生活", types = tv),
        FeaturedList("game-variety", "竞技挑战", types = tv),
    )),
    FeaturedCategory("animation", "动画", "动画电影与各地动画剧集", "6oaL4DP75yABrd5EbC4H2zq5ghc.jpg", listOf(
        FeaturedList("animation-movie", "动画电影"),
        FeaturedList("animation-cn", "国产动画剧集", types = tv),
        FeaturedList("animation-jp", "日本动画剧集", types = tv),
        FeaturedList("animation-us", "美国动画剧集", types = tv),
        FeaturedList("animation-other", "其他地区动画剧集", types = tv),
    )),
    FeaturedCategory("documentary", "纪录片", "自然、人文、科学与社会", "rsQDFOcMvmX93MNot0bwLaRi9hK.jpg", listOf(
        FeaturedList("nature", "自然地理", types = movieAndTv),
        FeaturedList("history", "历史人文", types = movieAndTv),
        FeaturedList("science", "科学技术", types = movieAndTv),
        FeaturedList("society", "社会纪实", types = movieAndTv),
    )),
)

internal fun FeaturedCategory.coverUrl() = "https://image.tmdb.org/t/p/w780/$cover"

internal data class FeaturedTitle(
    val id: String, val type: String, val name: String, val poster: String?, val year: String, val rating: String?,
    val background: String? = null, val description: String? = null, val released: String? = null
) {
    val key get() = "$type:$id"
}

internal fun imdbRatingLabel(score: String?): String =
    score?.toDoubleOrNull()?.takeIf { it > 0.0 && it <= 10.0 }
        ?.let { String.format(Locale.ROOT, "IMDb %.1f", it) } ?: "暂无评分"

private val imdbTitlePattern = Regex("tt[0-9]{1,12}")
private val imdbLinkPattern = Regex("https?://(?:www\\.)?imdb\\.com/title/(tt[0-9]{1,12})/?(?:[?#].*)?")

internal fun imdbTitleId(imdbId: String?, id: String?, link: String?): String? =
    listOfNotNull(imdbId, id).firstOrNull(imdbTitlePattern::matches)
        ?: link?.let { imdbLinkPattern.matchEntire(it)?.groupValues?.get(1) }

internal data class FeaturedPage(val titles: List<FeaturedTitle>, val nextCursor: String?) {
    val hasMore get() = nextCursor != null
}

internal object FeaturedCatalog {
    private class HomePages {
        val mutex = Mutex()
        val cursors = mutableMapOf<Int, String?>()
        var updated = 0L
    }

    private val homePages = homeCatalogOrder.flatMap { catalog ->
        listOf("movie", "series").map { type -> (catalog to type) to HomePages() }
    }.toMap()

    suspend fun homePage(catalog: String, type: String, offset: Int, refresh: Boolean = false,
        cacheFirstPage: Boolean = false): FeaturedPage {
        require(offset >= 0 && offset % 20 == 0)
        val pages = homePages.getValue(catalog to type)
        return pages.mutex.withLock {
            val now = System.nanoTime()
            if (pages.cursors.isEmpty() ||
                (offset == 0 && (refresh || now - pages.updated >= TimeUnit.HOURS.toNanos(1)))) {
                pages.cursors.clear()
                pages.cursors[0] = ""
                pages.updated = now
            }
            var position = pages.cursors.keys.filter { it <= offset }.maxOrNull() ?: 0
            var cursor = pages.cursors[position]
            while (cursor != null) {
                val source = if (catalog == "tmdb.latest") "tmdb.recent-acclaimed" else catalog
                val page = discoverPage(source, type, cursor, option = "Mandarin".takeIf { catalog == "tmdb.language" },
                    refresh = refresh && position == offset, home = cacheFirstPage)
                pages.cursors[position + 20] = page.nextCursor
                if (position == offset) return@withLock page
                position += 20
                cursor = page.nextCursor
            }
            FeaturedPage(emptyList(), null)
        }
    }

    private fun module() = CloudEngine.catalogPython.getModule("tmdb_catalog")
    private fun browseModule() = CloudEngine.catalogPython.getModule("browse_catalog")

    // One public first page per home shelf and discovery category. Keep the filter
    // identity with the payload so a different selection can never reuse it.
    private fun firstPage(slot: String?, selection: String, refresh: Boolean, load: () -> String): FeaturedPage {
        if (slot == null) return parse(load())
        val prefs = CloudEngine.catalogPreferences
        val now = System.currentTimeMillis()
        val saved = prefs.getString(slot, null)?.let {
            try { JSONObject(it) } catch (_: JSONException) { null }
        }?.takeIf { it.optString("selection") == selection }
        val age = saved?.let { now - it.optLong("time") } ?: Long.MAX_VALUE
        val previous = if (saved != null && age in 0L..TimeUnit.DAYS.toMillis(1)) {
            try { parse(saved.getString("page")) } catch (_: JSONException) { null }
        } else null
        if (!refresh && previous != null && age < TimeUnit.HOURS.toMillis(1)) return previous
        val payload = try { load() } catch (e: PyException) { return previous ?: throw e }
        val result = parse(payload)
        if (result.titles.isNotEmpty()) {
            prefs.edit().putString(slot, JSONObject().put("selection", selection).put("time", now)
                .put("page", payload).toString()).apply()
        } else prefs.edit().remove(slot).apply()
        return result
    }

    suspend fun browseOptions(): Map<String, Map<String, String>> = withContext(Dispatchers.IO) {
        val data = JSONObject(CloudEngine.python.getModule("browse_catalog").callAttr("options_json").toString())
        data.keys().asSequence().associateWith { key ->
            val values = data.getJSONObject(key)
            values.keys().asSequence().associateWith(values::getString)
        }
    }

    suspend fun phoneBrowsePage(filters: Map<String, String>, cursor: String?): FeaturedPage = withContext(Dispatchers.IO) {
        val selection = JSONObject(filters.toSortedMap()).toString()
        firstPage("discover-${browseCategory(filters)}".takeIf { cursor.isNullOrEmpty() }, selection, false) {
            browseModule().callAttr("preview_json", selection, cursor.orEmpty()).toString()
        }
    }

    suspend fun cardDetails(keys: List<String>): Map<String, Pair<String?, String?>> = withContext(Dispatchers.IO) {
        val rows = JSONArray(browseModule().callAttr("card_details_json", JSONArray(keys).toString()).toString())
        (0 until rows.length()).associate { i ->
            val row = rows.getJSONObject(i)
            row.getString("key") to (row.optString("imdbRating").takeUnless { row.isNull("imdbRating") }
                to row.optString("description").takeUnless { row.isNull("description") })
        }
    }

    suspend fun browsePage(filters: Map<String, String>, cursor: String?): FeaturedPage = withContext(Dispatchers.IO) {
        try {
            parse(browseModule().callAttr("page_json", JSONObject(filters).toString(), cursor.orEmpty()).toString())
        } catch (error: PyException) {
            throw IOException("TMDB discovery unavailable", error)
        } catch (error: JSONException) {
            throw IOException("TMDB discovery format changed", error)
        }
    }

    suspend fun discoverPage(catalog: String, type: String, cursor: String?, option: String? = null,
        region: String? = null, decade: Int? = null, released: Boolean = false, refresh: Boolean = false,
        home: Boolean = false): FeaturedPage =
        withContext(Dispatchers.IO) {
            try {
                val kind = if (type == "series") "tv" else "movie"
                firstPage("home-$catalog-$type".takeIf { home && cursor.isNullOrEmpty() }, option.orEmpty(), refresh) {
                    module().callAttr("discover_page_json", catalog, kind, cursor.orEmpty(), option.orEmpty(),
                        region.orEmpty(), decade, released, refresh).toString()
                }
            } catch (error: PyException) {
                throw IOException("TMDB catalog unavailable", error)
            } catch (error: JSONException) {
                throw IOException("TMDB catalog format changed", error)
            }
        }

    suspend fun ratings(ids: Collection<String?>): Map<String, String> {
        val requested = ids.filterNotNull().filter(imdbTitlePattern::matches).distinct()
        if (requested.isEmpty()) return emptyMap()
        return withContext(Dispatchers.IO) {
            try {
                val module = CloudEngine.catalogPython.getModule("imdb_ratings")
                val scores = JSONObject(module.callAttr("ratings_json", JSONArray(requested).toString()).toString())
                requested.mapNotNull { id ->
                    scores.optDouble(id).takeIf { it > 0.0 && it <= 10.0 }?.let { id to it.toString() }
                }.toMap()
            } catch (_: PyException) {
                emptyMap()
            } catch (_: JSONException) {
                emptyMap()
            }
        }
    }

    suspend fun page(id: String, kind: String, cursor: String?, refresh: Boolean): FeaturedPage = withContext(Dispatchers.IO) {
        try {
            val payload = module().callAttr("page_json", id, kind, cursor.orEmpty(), refresh).toString()
            parse(payload)
        } catch (error: PyException) {
            throw IOException("TMDB catalog unavailable", error)
        } catch (error: JSONException) {
            throw IOException("TMDB catalog format changed", error)
        }
    }

    internal fun parse(payload: String): FeaturedPage {
        val data = JSONObject(payload)
        val items = data.getJSONArray("items")
        val titles = (0 until items.length()).map { index ->
            val item = items.getJSONObject(index)
            fun optional(key: String) = item.optString(key, "").takeIf { it.isNotBlank() && !item.isNull(key) }
            FeaturedTitle(item.getString("id"), item.getString("type"), item.getString("name"), optional("poster"),
                item.optString("year"), optional("imdbRating"), optional("background"), optional("description"),
                optional("released"))
        }
        val cursor = if (data.isNull("nextCursor")) null else data.getString("nextCursor")
        return FeaturedPage(titles, cursor)
    }
}

internal data class FeaturedFeed(
    val kind: String,
    val titles: List<FeaturedTitle> = emptyList(),
    val nextPage: Int = 1,
    val hasMore: Boolean = true,
    val nextCursor: String? = null
) {
    suspend fun next(list: FeaturedList, refresh: Boolean): FeaturedFeed {
        val page = FeaturedCatalog.page(list.id, kind, nextCursor, refresh)
        return copy(titles = (titles + page.titles).distinctBy(FeaturedTitle::key),
            nextPage = nextPage + 1, hasMore = page.hasMore, nextCursor = page.nextCursor)
    }
}
