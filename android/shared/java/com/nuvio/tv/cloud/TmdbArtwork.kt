package com.nuvio.tv.cloud

import coil3.disk.DiskCache
import coil3.imageLoader
import coil3.intercept.Interceptor
import coil3.memory.MemoryCache
import coil3.request.ImageResult
import coil3.size.Dimension
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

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
        // w780 is also a poster size. Only rewrite known backdrops to w300.
        "w1280" -> when {
            width <= 300 -> "w300"
            width <= 780 -> "w780"
            else -> source
        }
        else -> source
    }
    if (target == source) return url
    return TMDB_IMAGES + target + url.substring(TMDB_IMAGES.length + source.length)
}

// Never serve a smaller thumbnail to the detail view, nor fetch a larger variant on a miss.
internal fun DiskCache.cachedArtwork(sized: String): String {
    if (!sized.startsWith(TMDB_IMAGES)) return sized
    val size = sized.substring(TMDB_IMAGES.length).substringBefore('/')
    val larger = when (size) {
        "w185" -> listOf("w342", "w500")
        "w342" -> listOf("w500")
        "w300" -> listOf("w780", "w1280")
        "w780" -> listOf("w1280")
        else -> return sized
    }
    fun cached(url: String) = openSnapshot(url)?.use { true } == true
    if (cached(sized)) return sized
    val path = sized.substring(TMDB_IMAGES.length + size.length)
    return larger.firstNotNullOfOrNull { (TMDB_IMAGES + it + path).takeIf(::cached) } ?: sized
}

internal object TmdbArtwork : Interceptor {
    override suspend fun intercept(chain: Interceptor.Chain): ImageResult {
        val url = chain.request.data as? String ?: return chain.proceed()
        val width = (chain.size.width as? Dimension.Pixels)?.px ?: return chain.proceed()
        val sized = tmdbArtworkForWidth(url, width)
        // Discovery often supplies w342 directly while a previous detail view fetched w500.
        if (sized == url && !url.startsWith("${TMDB_IMAGES}w342/")) return chain.proceed()
        val cacheKey = chain.request.diskCacheKey
        if (cacheKey != null && cacheKey != url) return chain.proceed()
        val original = chain.request
        val loader = original.context.imageLoader
        val memoryKey = MemoryCache.Key(original.memoryCacheKey ?: sized, original.memoryCacheKeyExtras)
        val inMemory = original.memoryCachePolicy.readEnabled && loader.memoryCache?.get(memoryKey) != null
        val source = if (inMemory || !original.diskCachePolicy.readEnabled) sized else withContext(Dispatchers.IO) {
            try {
                loader.diskCache?.cachedArtwork(sized) ?: sized
            } catch (_: IOException) {
                sized
            }
        }
        if (source == url) return chain.proceed()
        val request = original.newBuilder().data(source)
        if (cacheKey != null) request.diskCacheKey(source)
        return chain.withRequest(request.build()).proceed()
    }
}
