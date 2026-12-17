package com.nuvio.tv.cloud

import coil3.intercept.Interceptor
import coil3.request.ImageResult
import coil3.size.Dimension

private const val TMDB_IMAGES = "https://image.tmdb.org/t/p/"

internal fun tmdbArtworkForWidth(url: String, width: Int): String {
    if (width <= 0 || !url.startsWith(TMDB_IMAGES)) return url
    val source = url.substring(TMDB_IMAGES.length).substringBefore('/')
    val target = when (source) {
        "w342", "w500" -> when {
            width <= 185 -> "w185"
            width <= 342 -> "w342"
            else -> source
        }
        "w1280" -> if (width <= 780) "w780" else source
        else -> source
    }
    if (target == source) return url
    return TMDB_IMAGES + target + url.substring(TMDB_IMAGES.length + source.length)
}

internal object TmdbArtwork : Interceptor {
    override suspend fun intercept(chain: Interceptor.Chain): ImageResult {
        val url = chain.request.data as? String ?: return chain.proceed()
        val width = (chain.size.width as? Dimension.Pixels)?.px ?: return chain.proceed()
        val sized = tmdbArtworkForWidth(url, width)
        if (sized == url) return chain.proceed()
        val cacheKey = chain.request.diskCacheKey
        if (cacheKey != null && cacheKey != url) return chain.proceed()
        val request = chain.request.newBuilder().data(sized)
        if (cacheKey != null) request.diskCacheKey(sized)
        return chain.withRequest(request.build()).proceed()
    }
}
