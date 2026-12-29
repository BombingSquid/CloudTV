package com.nuvio.tv.cloud

import android.content.Context
import android.os.Process
import android.os.SystemClock
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import android.util.Log
import android.webkit.CookieManager
import androidx.annotation.Keep
import com.chaquo.python.PyException
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.security.KeyStore
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

internal object CloudEngine {
    private const val QUARK_DRIVE = "https://drive-pc.quark.cn/1/clouddrive/"
    private lateinit var context: Context
    private val generation = AtomicInteger()
    private val warming = AtomicBoolean()
    private val sessions by lazy { Sessions(context, generation) }

    fun initialize(app: Context) {
        context = app.applicationContext
        CloudDrivePreferences.initialize(context)
    }

    fun prepare() {
        if (!warming.compareAndSet(false, true)) return
        kotlin.concurrent.thread(isDaemon = true, name = "TVCloud prepare") {
            runCatching {
                Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)
                module.callAttr("warm_matcher")
            }.onFailure {
                Log.w("TVCloud", "Cloud preparation failed: ${it.javaClass.simpleName}")
                warming.set(false)
            }
        }
    }

    val python: Python by lazy {
        // Catalogs and detail prefetch already handle PyException. Include a missing
        // runtime and Chaquopy's "startup previously failed" state in that path.
        try {
            if (!Python.isStarted()) Python.start(AndroidPlatform(context))
            Python.getInstance()
        } catch (error: LinkageError) {
            throw PyException("当前设备无法加载网盘组件", error)
        } catch (error: RuntimeException) {
            throw PyException("网盘组件初始化失败", error)
        }
    }

    val catalogPython: Python by lazy {
        python.apply { getModule("search").callAttr("configure_network", sessions) }
    }

    internal val catalogPreferences by lazy { context.getSharedPreferences("catalog_pages", Context.MODE_PRIVATE) }

    private val engineModule = lazy {
        val start = SystemClock.elapsedRealtime()
        val state = File(context.noBackupFilesDir, "tvcloud").apply { mkdirs() }
        python.getModule("engine").apply {
            callAttr("init", state.absolutePath, sessions)
            Log.d("TVCloud", "Cloud engine ready in ${SystemClock.elapsedRealtime() - start} ms")
        }
    }
    val module: PyObject by engineModule

    enum class OpenSourceStage(val status: String) {
        CHECKING_ACCOUNT("正在检查网盘连接"),
        AUTHORIZING("正在等待网盘授权"),
        TRANSFERRING("正在转存到网盘"),
        MINTING_LINK("正在获取播放地址")
    }

    fun isPlaybackUrl(url: String?): Boolean = url != null && (
        url.startsWith("http://127.0.0.1:") && ("/tvcloud/" in url || "/video/" in url)
    )

    suspend fun openSource(
        context: Context,
        provider: String,
        ticket: String,
        resumeHint: String? = null,
        onStage: (OpenSourceStage) -> Unit = {}
    ): String? {
        require(provider in setOf("aliyun", "quark") && ticket.matches(Regex("[A-Za-z0-9_-]{32}")))
        suspend fun prepareSource() = coroutineScope {
            val observer = PlaybackPreparation(this, onStage)
            withContext(Dispatchers.IO) {
                try {
                    module.callAttr("open_playback", ticket, observer).toString()
                } finally {
                    observer.finishStage()
                }
            }
        }
        onStage(OpenSourceStage.CHECKING_ACCOUNT)
        var result = prepareSource()
        if (result == "auth") {
            onStage(OpenSourceStage.AUTHORIZING)
            if (!CloudLoginActivity.connect(context, provider, resumeHint)) return null
            result = prepareSource()
        }
        if (!isPlaybackUrl(result)) throw CloudPlaybackFailure(result)
        return result
    }

    fun isConnectedLocally(provider: String): Boolean =
        if (provider == "aliyun") hasAliWebSession() && sessions.aliTvConsent() && sessions.aliTvRefresh() != null
        else sessions.quarkVerified() && hasQuarkLoginCookie()

    fun hasAliWebSession() = sessions.aliRefresh() != null

    fun hasAliTvConsent() = sessions.aliTvConsent()
    fun acceptAliTvRelay() = sessions.acceptAliTvRelay()

    fun aliTvReady() = module.callAttr("ali_tv_ready").toBoolean()

    fun aliTvQr() = JSONObject(module.callAttr("ali_tv_qr").toString())

    fun aliTvPoll(sid: String) = module.callAttr("ali_tv_poll", sid).toString()

    fun hasQuarkLoginCookie(): Boolean =
        sessions.quarkCookie(QUARK_DRIVE).orEmpty().split(';').any { entry ->
            when (entry.substringBefore('=').trim()) {
                "__kps", "__pus", "__puus" -> entry.substringAfter('=', "").isNotBlank()
                else -> false
            }
        }

    fun generation() = generation.get()

    fun acceptAli(value: String): Boolean {
        val verified = module.callAttr("verify_ali", value).toString()
        sessions.saveAli(verified)
        module.callAttr("clear_search", "aliyun")
        invalidateMediaLinks()
        return true
    }

    suspend fun recover(context: Context, url: String): Boolean {
        val provider = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            module.callAttr("provider_for_playback", url).toString()
        }
        if (provider.isBlank() || !CloudLoginActivity.connect(context, provider, "恢复当前视频播放")) return false
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            module.callAttr("renew", url).toBoolean()
        }
    }

    fun clearAli() {
        sessions.clearAli()
        module.callAttr("clear_search", "aliyun")
        invalidateMediaLinks()
    }

    fun onQuarkChanged(connected: Boolean) {
        sessions.quarkVerified(connected)
        module.callAttr("clear_search", "quark")
        invalidateMediaLinks()
    }

    private fun invalidateMediaLinks() {
        if (engineModule.isInitialized()) module.callAttr("invalidate_media_links")
    }

    fun available(provider: String): Boolean = module.callAttr("is_connected", provider).toBoolean()
}

internal class CloudPlaybackFailure(code: String) : Exception() {
    val refreshSources = code == "source"
    val userMessage = when (code) {
        "source" -> "片源已失效或文件不可用，请刷新片源或换源"
        "pending" -> "网盘仍在确认转存，请稍后重试或换源"
        "transfer" -> "网盘转存失败，请检查剩余空间或换源"
        "link" -> "无法获取播放地址，请重试或换源"
        "auth" -> "网盘授权已失效，请重新连接网盘或换源"
        "limited" -> "网盘请求过于频繁，请稍后重试或换源"
        "network" -> "网盘连接失败，请检查网络后重试或换源"
        "stream" -> "未能读取网盘视频数据，请重试或换源"
        else -> "未能打开片源，请重试或换源"
    }
}

@Keep
internal class PlaybackPreparation(
    private val scope: CoroutineScope,
    private val onStage: (CloudEngine.OpenSourceStage) -> Unit
) {
    private var phase: String? = null
    private var started = 0L

    fun active() = scope.isActive

    fun stage(name: String) {
        val status = when (name) {
            "transfer" -> CloudEngine.OpenSourceStage.TRANSFERRING
            "link" -> CloudEngine.OpenSourceStage.MINTING_LINK
            else -> return
        }
        finishStage()
        phase = name
        started = SystemClock.elapsedRealtime()
        scope.launch(Dispatchers.Main.immediate) { onStage(status) }
    }

    fun finishStage() {
        phase?.let { Log.d("TVCloudPlayback", "stage=$it elapsedMs=${SystemClock.elapsedRealtime() - started}") }
    }
}

@Keep
internal class Sessions(context: Context, private val generation: AtomicInteger) {
    private val prefs = context.getSharedPreferences("tvcloud_provider_sessions", Context.MODE_PRIVATE)
    private val index = CloudIndex(context)
    private val onnxMatcher by lazy { OnnxMatcher(context, File(context.noBackupFilesDir, "tvcloud")) }
    private val aliTokens = mutableMapOf<String, String>()

    fun pansou(title: String): String = index.query(title, cachedOnly = false)
    fun pansouSnapshot(title: String): String = index.query(title, cachedOnly = true)

    fun matcherAssetDir(): String = runCatching { onnxMatcher.ensureAssetsDir() }.getOrDefault("")
    fun matcherRunBatch(
        modelPath: String,
        batchSize: Int,
        inputIds: ByteArray,
        attentionMask: ByteArray,
        tokenTypeIds: ByteArray,
        evidence: ByteArray
    ): FloatArray = onnxMatcher.runBatch(modelPath, batchSize, inputIds, attentionMask, tokenTypeIds, evidence)

    fun searchStats(report: String) { Log.d("TVCloudSearch", report) }
    fun onlyDrive(): String? = CloudDrivePreferences.selection.value.onlyKey
    fun playbackStats(report: String) { Log.d("TVCloudPlayback", report) }

    @JvmOverloads
    fun searchRequest(url: String, body: String?, headers: String, timeoutMillis: Int, observer: CloudCandidateObserver? = null): String {
        val values = JSONObject(headers)
        val call = CloudSearchHttp.request(url, body, values.keys().asSequence().associateWith(values::getString), timeoutMillis)
        observer?.register(call)
        try {
            return call.execute().use { response ->
                JSONObject().put("status", response.code).put("body", response.body.string())
                    .put("headers", JSONObject().apply {
                        response.headers.names().forEach { name -> put(name, response.header(name)) }
                    }).toString()
            }
        } catch (error: java.io.InterruptedIOException) {
            if (observer?.isCancelled() == true) throw error
            return JSONObject().put("timeout", true).toString()
        } finally {
            observer?.finished(call)
        }
    }

    @Synchronized
    fun encryptSecret(text: String): String {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, aliKey()) }
        return Base64.encodeToString(cipher.iv + cipher.doFinal(text.toByteArray()), Base64.NO_WRAP)
    }

    @Synchronized
    fun decryptSecret(text: String): String {
        val bytes = Base64.decode(text, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply {
            init(Cipher.DECRYPT_MODE, aliKey(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
        }
        return cipher.doFinal(bytes, 12, bytes.size - 12).decodeToString()
    }

    @Synchronized
    fun aliRefresh(): String? = readAliToken("ali")

    @Synchronized
    fun aliTvRefresh(): String? = readAliToken("ali_tv")

    fun aliTvConsent() = prefs.getBoolean("ali_tv_relay_consent", false)

    fun acceptAliTvRelay() = check(prefs.edit().putBoolean("ali_tv_relay_consent", true).commit())

    private fun readAliToken(name: String): String? = runCatching {
        aliTokens[name]?.let { return it }
        val saved = prefs.getString(name, null) ?: return null
        decryptSecret(saved).also { aliTokens[name] = it }
    }.getOrNull()

    @Synchronized
    fun rotateAliRefresh(expected: String, updated: String): Boolean {
        if (aliRefresh() != expected) return false
        saveAli(updated, changed = false)
        return true
    }

    @Synchronized
    fun rotateAliTvRefresh(expected: String, updated: String): Boolean {
        if (aliTvRefresh() != expected) return false
        saveAliToken("ali_tv", updated, changed = false)
        return true
    }

    @Synchronized
    fun saveAli(value: String, changed: Boolean = true) {
        if (changed && value != aliRefresh()) clearAli()
        saveAliToken("ali", value, changed)
    }

    @Synchronized
    fun saveAliTv(value: String) = saveAliToken("ali_tv", value, changed = true)

    private fun saveAliToken(name: String, value: String, changed: Boolean) {
        aliTokens.remove(name)
        check(prefs.edit().putString(name, encryptSecret(value)).commit())
        aliTokens[name] = value
        if (changed) generation.incrementAndGet()
    }

    @Synchronized
    fun clearAli() {
        aliTokens.clear()
        check(prefs.edit().remove("ali").remove("ali_tv").remove("ali_tv_relay_consent").commit())
        generation.incrementAndGet()
    }

    @Synchronized
    fun aliTvDevice(): String = prefs.getString("ali_tv_device", null) ?: UUID.randomUUID().toString().replace("-", "").also {
        check(prefs.edit().putString("ali_tv_device", it).commit())
    }

    fun aliTvEncrypt(key: String, iv: String, plaintext: String): String = Base64.encodeToString(
        aliTvCipher(Cipher.ENCRYPT_MODE, key, iv.toByteArray()).doFinal(plaintext.toByteArray()), Base64.NO_WRAP
    )

    fun aliTvDecrypt(key: String, iv: String, ciphertext: String): String {
        val bytes = iv.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
        return aliTvCipher(Cipher.DECRYPT_MODE, key, bytes).doFinal(Base64.decode(ciphertext, Base64.NO_WRAP)).decodeToString()
    }

    private fun aliTvCipher(mode: Int, key: String, iv: ByteArray): Cipher =
        Cipher.getInstance("AES/CBC/PKCS5Padding").apply {
            init(mode, SecretKeySpec(key.toByteArray(), "AES"), IvParameterSpec(iv))
        }

    fun quarkVerified() = prefs.getBoolean("quark_verified", false)

    fun quarkVerified(connected: Boolean) {
        prefs.edit().putBoolean("quark_verified", connected).apply()
        generation.incrementAndGet()
    }

    fun quarkCookie(url: String): String? {
        val uri = java.net.URI(url)
        val host = uri.host ?: return null
        if (uri.scheme != "https" || uri.userInfo != null || !(host == "quark.cn" || host.endsWith(".quark.cn"))) return null
        // Settings can read the connection status before the login Activity opens.
        // A missing or disabled WebView must not prevent access to that screen.
        return try {
            CookieManager.getInstance().getCookie(url)
        } catch (_: RuntimeException) {
            null
        } catch (_: LinkageError) {
            null
        }
    }

    fun updateQuarkCookie(url: String, value: String) {
        val host = java.net.URI(url).host ?: return
        if (host == "drive.quark.cn" || host == "drive-pc.quark.cn") {
            CookieManager.getInstance().apply { setCookie(url, value); flush() }
        }
    }

    private fun aliKey(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val alias = "tvcloud-ali-session"
        (store.getKey(alias, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            generateKey()
        }
    }
}
