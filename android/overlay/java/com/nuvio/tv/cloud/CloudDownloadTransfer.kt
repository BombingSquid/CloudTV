package com.nuvio.tv.cloud

import com.nuvio.tv.core.recordings.internal.DownloadSniff
import java.io.EOFException
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.RandomAccessFile
import java.net.ProtocolException
import java.net.SocketException
import java.net.SocketTimeoutException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

internal class MagnetDownloadException(message: String, cause: Throwable? = null) : IOException(message, cause)

internal class DownloadAuthorizationExpired : IOException("网盘登录已失效，请重新连接后重试")

internal class CloudDownloadTransfer {
    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .callTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    suspend fun save(
        url: String,
        part: File,
        previousTotal: Long = 0L,
        previousEtag: String? = null,
        torrentSize: Long? = null,
        started: (written: Long, total: Long, etag: String?) -> Unit = { _, _, _ -> },
        progress: (written: Long, total: Long) -> Unit
    ): Long {
        var retries = 0
        while (true) {
            try {
                return saveOnce(url, part, previousTotal, previousEtag, torrentSize, started, progress)
            } catch (error: IOException) {
                currentCoroutineContext().ensureActive()
                val interruptedRead = error is SocketTimeoutException || error is SocketException ||
                    error is EOFException || error is ProtocolException
                if (torrentSize == null || !interruptedRead) throw error
                if (retries == 2) throw MagnetDownloadException("磁力数据传输中断，可重试续传", error)
                retries++
                delay(1000L * retries)
            }
        }
    }

    private suspend fun saveOnce(
        url: String,
        part: File,
        previousTotal: Long,
        previousEtag: String?,
        torrentSize: Long?,
        started: (Long, Long, String?) -> Unit,
        progress: (Long, Long) -> Unit
    ): Long {
        val offset = part.length()
        val rangeStart = (offset - OVERLAP_BYTES).coerceAtLeast(0)
        suspend fun attempt(resume: Boolean): Long? = request(url, rangeStart.takeIf { resume }) { response ->
            val body = response.body
            val source = body.source()
            val etag = response.header("ETag")?.takeIf { it.startsWith('"') && it.endsWith('"') }
            if (torrentSize == null && response.code == 401) throw DownloadAuthorizationExpired()
            val append = resume && response.code == 206
            if (torrentSize != null && response.code in setOf(503, 504)) {
                throw SocketTimeoutException("磁力节点暂未返回数据")
            }
            if (torrentSize != null && resume && !append) {
                throw MagnetDownloadException("磁力源未能从断点续传，请重试")
            }
            if (resume && response.code == 416) return@request null
            check(append || response.code == 200) { "下载请求失败（${response.code}）" }
            val type = response.header("Content-Type").orEmpty()
            check(response.header("Content-Encoding", "identity").equals("identity", true) &&
                !type.contains("text/html", true) && !type.contains("application/json", true) &&
                !DownloadSniff.isHlsPlaylist(type, byteArrayOf())) { "该地址未返回可下载的原视频文件" }

            val responseSize = if (append) {
                val total = rangeTotal(response, rangeStart)
                if (torrentSize != null && total != torrentSize) throw MagnetDownloadException("磁力续传范围不匹配，请重试")
                if (total == null) return@request null
                if (total < offset || previousTotal > 0 && previousTotal != total ||
                    previousEtag != null && etag != null && previousEtag != etag) return@request null
                val overlap = (offset - rangeStart).toInt()
                val local = ByteArray(overlap)
                RandomAccessFile(part, "r").use {
                    check(it.length() == offset) { "临时文件已更改" }
                    it.seek(rangeStart)
                    it.readFully(local)
                }
                // shortcut: Match the bytes at the join when the server has no strong ETag.
                if (!local.contentEquals(source.readByteArray(overlap.toLong()))) return@request null
                total
            } else {
                source.request(DownloadSniff.PEEK_BYTES.toLong())
                val first = source.peek().readByteArray(minOf(source.buffer.size, DownloadSniff.PEEK_BYTES.toLong()))
                check(first.isNotEmpty() && !DownloadSniff.isHlsPlaylist(type, first)) { "该地址未返回可下载的原视频文件" }
                body.contentLength()
            }

            if (torrentSize != null && responseSize >= 0 && responseSize != torrentSize) {
                throw MagnetDownloadException("磁力文件大小与种子信息不符，请重新选源")
            }
            val expected = torrentSize ?: responseSize
            var written = if (append) offset else 0L
            currentCoroutineContext().ensureActive()
            FileOutputStream(part, append).use { file ->
                started(written, expected.coerceAtLeast(0), etag ?: previousEtag.takeIf { append })
                val buffer = ByteArray(256 * 1024)
                file.buffered(buffer.size).use { output ->
                    val input = source.inputStream()
                    while (true) {
                        currentCoroutineContext().ensureActive()
                        val count = input.read(buffer)
                        if (count < 0) break
                        check(expected < 0 || count <= expected - written) { "视频下载长度异常" }
                        output.write(buffer, 0, count)
                        written += count
                        progress(written, expected.coerceAtLeast(0))
                    }
                    output.flush()
                    if (torrentSize != null && written < torrentSize) throw EOFException("磁力数据传输中断")
                    check(written > 0 && (expected < 0 || written == expected)) { "视频下载不完整，请重试" }
                    file.fd.sync()
                }
            }
            written
        }
        return (if (offset > 0) attempt(resume = true) else null) ?: checkNotNull(attempt(resume = false))
    }

    private fun rangeTotal(response: Response, start: Long): Long? {
        val range = CONTENT_RANGE.matchEntire(response.header("Content-Range").orEmpty()) ?: return null
        val total = range.groupValues[3].toLongOrNull() ?: return null
        if (range.groupValues[1].toLongOrNull() != start || start >= total ||
            range.groupValues[2].toLongOrNull() != total - 1) return null
        val length = response.body.contentLength()
        return total.takeIf { length < 0 || length == total - start }
    }

    private suspend fun request(
        url: String,
        start: Long?,
        consume: suspend (Response) -> Long?
    ): Long? = coroutineScope {
        val request = Request.Builder().url(url).header("Accept-Encoding", "identity").apply {
            if (start != null) header("Range", "bytes=$start-")
        }.build()
        val call = client.newCall(request)
        val cancellation = launch(kotlinx.coroutines.Dispatchers.IO, start = kotlinx.coroutines.CoroutineStart.UNDISPATCHED) {
            try { awaitCancellation() } finally { call.cancel() }
        }
        try {
            call.execute().use { consume(it) }
        } catch (error: IOException) {
            currentCoroutineContext().ensureActive()
            throw error
        } finally {
            cancellation.cancel()
        }
    }

    private companion object {
        const val OVERLAP_BYTES = 64 * 1024L
        val CONTENT_RANGE = Regex("bytes ([0-9]+)-([0-9]+)/([0-9]+)")
    }
}
