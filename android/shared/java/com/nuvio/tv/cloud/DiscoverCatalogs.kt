package com.nuvio.tv.cloud

import org.json.JSONObject

internal val discoverCatalogOrder = listOf("tmdb.top", "tmdb.latest", "tmdb.trending", "tmdb.year", "tmdb.language")

internal val homeCatalogOrder = listOf("tmdb.trending", "tmdb.latest", "tmdb.language")

internal const val BROWSE_CATALOG = "tmdb.browse"
internal val defaultBrowseFilters = mapOf("category" to "movie")

internal data class BrowseField(val key: String, val label: String, val options: Map<String, String>)

internal fun browseCategory(filters: Map<String, String>): String = filters["category"] ?: "movie"

internal fun browseFields(options: Map<String, Map<String, String>>, filters: Map<String, String>): List<BrowseField> {
    val category = browseCategory(filters)
    return buildList {
        options["topic.$category"]?.let { add(BrowseField("topic", "题材", it)) }
        for ((key, label) in listOf("region" to "地区", "period" to "时间", "language" to "原声")) {
            options[key]?.let { add(BrowseField(key, label, it)) }
        }
        if (category == "series" || filters["form"] == "series") {
            options["status"]?.let { add(BrowseField("status", "播出状态", it)) }
        }
        options["sort"]?.let { add(BrowseField("sort", "排序", it)) }
    }
}

internal fun changeBrowseFilter(filters: Map<String, String>, key: String, value: String): Map<String, String> {
    if (key == "reset") return mapOf("category" to browseCategory(filters))
    if (key == "category" && value == browseCategory(filters) || key == "form" && value == filters[key].orEmpty()) return filters
    val next = (if (value.isEmpty() || key == "sort" && value == "popular") filters - key else filters + (key to value))
    return when (key) {
        "category" -> next - setOf("form", "topic", "status")
        "form" -> next - "status"
        else -> next
    }
}

internal fun readBrowseFilters(value: String?): Map<String, String> = runCatching {
    val data = JSONObject(value.orEmpty())
    defaultBrowseFilters + data.keys().asSequence().associateWith(data::getString)
}.getOrDefault(defaultBrowseFilters)

internal fun homeCatalogLabel(id: String, type: String): String? {
    val series = type == "series"
    return when (id) {
        "tmdb.trending" -> if (series) "本周热门剧集" else "本周热门电影"
        "tmdb.latest" -> if (series) "近一年口碑剧集" else "近一年口碑电影"
        "tmdb.language" -> if (series) "华语剧集" else "华语电影"
        else -> null
    }
}

// The addon calculates its page from the offset in units of 20, before filtering previews.
internal fun tmdbNextCatalogOffset(offset: Int, count: Int): Int = offset + if (count == 0) 0 else 20

internal fun discoverCatalogLabel(id: String, type: String): String {
    val media = if (type == "series") "剧集" else "电影"
    return when (id) {
        "tmdb.top" -> "按题材找$media"
        "tmdb.latest" -> "最新$media"
        "tmdb.trending" -> "本周热门$media"
        "tmdb.year" -> "按年份找$media"
        "tmdb.language" -> "按语言找$media"
        else -> id
    }
}
