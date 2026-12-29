package com.nuvio.tv.cloud

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.res.AssetFileDescriptor
import android.database.Cursor
import android.net.Uri
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.system.Os
import android.system.OsConstants
import android.system.StructPollfd
import android.util.Log
import androidx.annotation.Keep
import java.io.DataOutputStream
import java.io.File
import java.io.InputStream
import java.nio.ByteBuffer

private const val MIME = "application/json"
private const val MAX_SNAPSHOT = 8 * 1024 * 1024
private const val UNAVAILABLE = """{"error":"search_failed"}"""

// Keep the Go runtime outside the UI process. A native loader crash cannot be caught
// by the Kotlin/Python bridge. Only the title and cache flag cross this boundary.
class CloudIndexProvider : ContentProvider() {
    companion object {
        // Android installs the process's providers before Application.onCreate.
        internal var isIndexProcess = false
            private set
    }

    override fun onCreate(): Boolean {
        isIndexProcess = true
        return true
    }

    override fun openTypedAssetFile(uri: Uri, mimeTypeFilter: String, opts: Bundle?): AssetFileDescriptor {
        val title = requireNotNull(opts?.getByteArray("title"))
        val cachedOnly = opts.getBoolean("cachedOnly")
        val cache = File(checkNotNull(context).cacheDir, "pansou")
        // Snapshot size varies and can exceed Binder's shared transaction buffer.
        val pipe = openPipeHelper(uri, MIME, null, Unit) { output, _, _, _, _ ->
            try {
                cache.mkdirs()
                val bytes = PanSou.query(cache.absolutePath.toByteArray(), title, cachedOnly)
                check(bytes.size in 1..MAX_SNAPSHOT)
                DataOutputStream(ParcelFileDescriptor.AutoCloseOutputStream(output)).use {
                    it.writeInt(bytes.size)
                    it.write(bytes)
                }
            } catch (error: LinkageError) {
                Log.w("TVCloud", "Search library unavailable: ${error.javaClass.simpleName}")
            } catch (error: Exception) {
                Log.w("TVCloud", "Search snapshot interrupted: ${error.javaClass.simpleName}")
            }
        }
        return AssetFileDescriptor(pipe, 0, AssetFileDescriptor.UNKNOWN_LENGTH)
    }

    override fun getType(uri: Uri) = MIME
    override fun query(uri: Uri, projection: Array<out String>?, selection: String?,
        selectionArgs: Array<out String>?, sortOrder: String?): Cursor? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?) = 0
}

@Keep
internal object PanSou {
    init { System.loadLibrary("tvcloud_search") }
    external fun query(cachePath: ByteArray, title: ByteArray, cachedOnly: Boolean): ByteArray
}

internal class CloudIndex(private val context: Context) {
    private val uri = Uri.parse("content://${context.packageName}.tvcloud.index/search")
    private var retryAfter = 0L

    // Only snapshot reads are serialized. The actual searches run asynchronously in Go.
    @Synchronized
    fun query(title: String, cachedOnly: Boolean): String {
        if (SystemClock.elapsedRealtime() < retryAfter) return UNAVAILABLE
        // Match PanSou's 500-byte query limit before constructing the Binder request.
        if (title.isEmpty() || title.length > 500) return UNAVAILABLE
        val keyword = title.toByteArray()
        if (keyword.size > 500) return UNAVAILABLE
        return try {
            val request = Bundle().apply {
                putByteArray("title", keyword)
                putBoolean("cachedOnly", cachedOnly)
            }
            // A stable provider connection would also kill the client on provider death.
            checkNotNull(context.contentResolver.acquireUnstableContentProviderClient(uri)).use { client ->
                checkNotNull(client.openTypedAssetFileDescriptor(uri, MIME, request)).use { file ->
                    val poll = arrayOf(StructPollfd().apply {
                        fd = file.fileDescriptor
                        events = OsConstants.POLLIN.toShort()
                    })
                    val deadline = SystemClock.elapsedRealtime() + 5_000L
                    file.createInputStream().use { input ->
                        readSearchSnapshot(input) {
                            val remaining = deadline - SystemClock.elapsedRealtime()
                            check(remaining > 0 && Os.poll(poll, remaining.toInt()) > 0)
                        }
                    }
                }
            }
        } catch (error: Exception) {
            // Don't respawn a failed native process on every alias or progress poll.
            retryAfter = SystemClock.elapsedRealtime() + 30_000L
            Log.w("TVCloud", "Search index unavailable: ${error.javaClass.simpleName}")
            UNAVAILABLE
        }
    }
}

internal fun readSearchSnapshot(input: InputStream, awaitData: () -> Unit): String {
    fun read(size: Int): ByteArray {
        val bytes = ByteArray(size)
        var offset = 0
        while (offset < size) {
            awaitData()
            val count = input.read(bytes, offset, size - offset)
            check(count > 0) // Abrupt worker death must not publish a partial snapshot.
            offset += count
        }
        return bytes
    }
    val size = ByteBuffer.wrap(read(Int.SIZE_BYTES)).int
    check(size in 1..MAX_SNAPSHOT)
    return read(size).decodeToString()
}
