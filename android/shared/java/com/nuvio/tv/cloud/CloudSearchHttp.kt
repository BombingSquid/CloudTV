package com.nuvio.tv.cloud

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Call
import okhttp3.ConnectionPool
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.concurrent.TimeUnit

internal object CloudSearchHttp {
    private val publicClient = OkHttpClient.Builder()
        .connectionPool(ConnectionPool(24, 2, TimeUnit.MINUTES))
        .connectTimeout(5, TimeUnit.SECONDS).readTimeout(12, TimeUnit.SECONDS)
        .followSslRedirects(false).build()
    // Signed headers and share passwords must never follow a redirect.
    private val privateClient = publicClient.newBuilder().followRedirects(false).build()

    fun request(url: String, body: String?, headers: Map<String, String>, timeoutMillis: Int): Call {
        val builder = Request.Builder().url(url)
        headers.forEach { (name, value) -> builder.header(name, value) }
        if (body != null) builder.post(body.toRequestBody("application/json; charset=utf-8".toMediaType()))
        val authenticated = headers.keys.any {
            it.equals("Authorization", true) || it.equals("X-Share-Token", true) || it.equals("Cookie", true)
        }
        val call = (if (body != null || authenticated) privateClient else publicClient).newCall(builder.build())
        call.timeout().timeout(timeoutMillis.coerceAtLeast(1).toLong(), TimeUnit.MILLISECONDS)
        return call
    }
}
