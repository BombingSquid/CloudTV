package com.nuvio.tv.cloud

import okhttp3.CacheControl
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Dispatcher
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okio.blackholeSink
import java.io.IOException
import java.util.concurrent.TimeUnit

internal fun OkHttpClient.withPublicCatalogCache(): OkHttpClient {
    val refreshClient = newBuilder()
        .dispatcher(Dispatcher().apply { maxRequests = 2; maxRequestsPerHost = 2 })
        .callTimeout(12, TimeUnit.SECONDS)
        .build()
    return newBuilder().addInterceptor(PublicCatalogCache(refreshClient)).build()
}

internal class PublicCatalogCache(private val refreshClient: Call.Factory) : Interceptor {
    private val cachedOnly = CacheControl.Builder().onlyIfCached().maxStale(6, TimeUnit.HOURS).build()
    private val staleWhileRevalidate = Regex("""(?:^|,)\s*stale-while-revalidate\s*=\s*"?([0-9]+)""", RegexOption.IGNORE_CASE)
    private val refreshAfter = LinkedHashMap<HttpUrl, Long>(64, 0.75f, true)

    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val url = request.url
        if (request.method != "GET" || !url.isHttps || url.port != 443 || url.host != "tmdb.elfhosted.com" ||
            url.username.isNotEmpty() || url.password.isNotEmpty() ||
            url.query != null || !isPublicMetadataPath(url.encodedPath) || request.header("Authorization") != null ||
            request.header("Cookie") != null || request.header("Range") != null ||
            request.header("Cache-Control") != null || request.header("Pragma") != null) {
            return chain.proceed(request)
        }

        val cached = chain.proceed(request.newBuilder().cacheControl(cachedOnly).build())
        if (cached.isSuccessful && cached.cacheResponse != null && cached.request.url == url) {
            val maxAge = cached.cacheControl.maxAgeSeconds
            val received = cached.receivedResponseAtMillis
            val date = cached.headers.getDate("Date")?.time ?: received
            val ageHeader = cached.header("Age")?.toLongOrNull()?.coerceIn(0, Int.MAX_VALUE.toLong()) ?: 0L
            val age = maxOf(received - date, ageHeader * 1000L) +
                (received - cached.sentRequestAtMillis).coerceAtLeast(0) +
                (System.currentTimeMillis() - received).coerceAtLeast(0)
            if (maxAge >= 0 && age < maxAge * 1000L) return cached

            val window = cached.headers.values("Cache-Control").firstNotNullOfOrNull { value ->
                staleWhileRevalidate.find(value)?.groupValues?.get(1)?.toLongOrNull()
            }?.coerceAtMost(6 * 60 * 60)
            if (maxAge >= 0 && window != null && !cached.cacheControl.isPrivate &&
                age < (maxAge + window) * 1000L) {
                refresh(request)
                return cached
            }
        }
        cached.close()
        return chain.proceed(request)
    }

    private fun isPublicMetadataPath(path: String): Boolean =
        path == "/zh/manifest.json" ||
            ((path.startsWith("/zh/catalog/") || path.startsWith("/zh/meta/")) && path.endsWith(".json"))

    private fun refresh(request: Request) {
        val now = System.nanoTime()
        synchronized(refreshAfter) {
            val next = refreshAfter[request.url]
            if (next != null && next - now > 0) return
            if (refreshAfter.size >= 64) refreshAfter.remove(refreshAfter.keys.first())
            refreshAfter[request.url] = now + TimeUnit.MINUTES.toNanos(1)
        }
        refreshClient.newCall(request).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) = Unit

            override fun onResponse(call: Call, response: Response) {
                response.use {
                    if (response.isSuccessful) {
                        // The HTTP cache commits a replacement only once the response body is read.
                        runCatching { response.body?.source()?.readAll(blackholeSink()) }
                    }
                }
            }
        })
    }
}
