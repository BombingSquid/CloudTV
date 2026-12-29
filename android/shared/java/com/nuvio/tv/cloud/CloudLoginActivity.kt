package com.nuvio.tv.cloud

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.text.TextUtils
import android.util.StateSet
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONTokener
import kotlin.coroutines.resume

class CloudLoginActivity : ComponentActivity() {
    private lateinit var web: WebView
    private lateinit var status: TextView
    private var stepBadge: TextView? = null
    private lateinit var provider: String
    private var finishRequest: CompletableDeferred<Boolean>? = null
    private lateinit var webSlot: FrameLayout
    private var webReleased = false
    private var loginJob: Job? = null
    private var quarkPage: QuarkLoginPage? = null
    private var aliWebReady = false
    private var aliTvSid: String? = null
    private var aliTvExpires = 0L
    private val quark get() = provider == "quark"
    private val tv get() = packageName.startsWith("app.tvcloud.tv")
    private val label get() = if (quark) "夸克网盘" else "阿里云盘"
    private val loginHint get() = if (tv) "请用${label} App 扫码并确认" else "请在下方登录${label}"

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private fun styledButton(labelText: String, accent: Boolean = false, onClick: () -> Unit): Button = Button(this).apply {
        text = labelText
        isAllCaps = false
        textSize = if (tv) 16f else 13.5f
        setTextColor(if (accent) 0xFF0B0B0D.toInt() else 0xFFF5F5F7.toInt())
        val baseFill = if (tv) 0xFF292A2E.toInt() else if (accent) 0xFFFFFFFF.toInt() else 0xFF2C2C2E.toInt()
        val focusFill = if (tv) 0xFFF5F5F7.toInt() else if (accent) 0xFFF5F5F7.toInt() else 0xFF2C2C2E.toInt()
        val radius = dp(24).toFloat()
        val normalBg = GradientDrawable().apply {
            setColor(baseFill)
            cornerRadius = radius
            if (!accent) setStroke(dp(1), if (tv) 0xFF404146.toInt() else 0xFF48484A.toInt())
        }
        val focusBg = GradientDrawable().apply {
            setColor(focusFill)
            cornerRadius = radius
            setStroke(dp(2), 0xFFFFFFFF.toInt())
        }
        background = StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_focused), focusBg)
            addState(intArrayOf(android.R.attr.state_pressed), focusBg)
            addState(StateSet.WILD_CARD, normalBg)
        }
        if (tv) setTextColor(android.content.res.ColorStateList(
            arrayOf(intArrayOf(android.R.attr.state_focused), intArrayOf(android.R.attr.state_pressed), StateSet.WILD_CARD),
            intArrayOf(0xFF17181B.toInt(), 0xFF17181B.toInt(), 0xFFF5F5F7.toInt())
        ))
        setPadding(dp(16), dp(8), dp(16), dp(8))
        minimumHeight = dp(40)
        setOnClickListener { onClick() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        provider = intent.getStringExtra("provider") ?: return finish()
        if (provider != "quark" && provider != "aliyun") return finish()
        finishRequest = pending?.takeIf { intent.getBooleanExtra("pending", false) }
        val managing = finishRequest == null && CloudEngine.isConnectedLocally(provider)
        val canvasColor = if (tv) 0xFF101114.toInt() else 0xFF0B0B0D.toInt()
        status = TextView(this).apply {
            setTextColor(0xFFF5F5F7.toInt())
            textSize = if (tv) 20f else 15f
            text = when {
                managing -> "已连接${label}"
                quark -> "正在打开夸克网盘登录页…"
                else -> loginHint
            }
        }
        stepBadge = if (!managing) TextView(this).apply {
            text = if (quark) "步骤 1 / 1 · 夸克网盘网页授权" else "步骤 1 / 2 · 网页账号登录"
            textSize = if (tv) 14f else 11.5f
            setTextColor(if (tv) 0xFFD5D7DE.toInt() else 0xFFF5F5F7.toInt())
            background = GradientDrawable().apply {
                setColor(if (tv) 0x18FFFFFF else 0x24FFFFFF)
                cornerRadius = dp(6).toFloat()
                if (!tv) setStroke(dp(1), 0x70FFFFFF)
            }
            setPadding(dp(9), dp(3), dp(9), dp(3))
        } else null
        val resumeHint = intent.getStringExtra(EXTRA_RESUME_HINT)?.takeIf { !managing && it.isNotBlank() }
        val resumeView = resumeHint?.let { hint ->
            TextView(this).apply {
                text = "授权完成后将自动续接：$hint"
                textSize = if (tv) 13f else 12.5f
                setTextColor(0xFFD1D1D6.toInt())
                setPadding(0, dp(3), 0, 0)
            }
        }

        val close = styledButton("返回", accent = false) { finish() }
        val clear = if (managing || !quark && CloudEngine.hasAliWebSession()) styledButton("断开连接", accent = false) {} else null
        clear?.setOnClickListener { btn ->
            btn.isEnabled = false
            lifecycleScope.launch {
                try {
                    disconnect()
                } catch (error: CancellationException) {
                    throw error
                } catch (_: Exception) {
                    status.text = "暂时无法断开${label}，请稍后重试"
                    btn.isEnabled = true
                } catch (_: LinkageError) {
                    status.text = "请更新系统 WebView 后再断开连接"
                }
            }
        }
        webSlot = FrameLayout(this)
        val narrow = !tv && resources.configuration.screenWidthDp < 600
        val gutter = dp(14)
        val headerCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                setColor(if (tv) 0xFF1C1D21.toInt() else 0xFF1C1C1E.toInt())
                cornerRadius = dp(12).toFloat()
                setStroke(dp(1), if (tv) 0xFF35363A.toInt() else 0xFF37373B.toInt())
            }
            setPadding(dp(14), dp(11), dp(14), dp(11))
            stepBadge?.let { badge ->
                addView(badge, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                    bottomMargin = dp(6)
                })
            }
            if (narrow) {
                addView(status, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                resumeView?.let { addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)) }
                addView(LinearLayout(this@CloudLoginActivity).apply {
                    setPadding(0, dp(10), 0, 0)
                    for ((idx, action) in listOfNotNull(close, clear).withIndex()) {
                        addView(action, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                            if (idx > 0) marginStart = dp(8)
                        })
                    }
                })
            } else {
                addView(LinearLayout(this@CloudLoginActivity).apply {
                    gravity = Gravity.CENTER_VERTICAL
                    addView(LinearLayout(this@CloudLoginActivity).apply {
                        orientation = LinearLayout.VERTICAL
                        addView(status, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                        resumeView?.let { addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)) }
                    }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
                    clear?.let {
                        addView(it, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                            marginEnd = dp(8)
                        })
                    }
                    addView(close)
                })
            }
        }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(canvasColor)
            val webParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f).apply {
                topMargin = dp(10)
            }
            if (narrow) {
                addView(headerCard, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                ViewCompat.setOnApplyWindowInsetsListener(this) { view, insets ->
                    val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
                    view.setPadding(gutter + bars.left, gutter + bars.top, gutter + bars.right, bars.bottom)
                    insets
                }
            } else {
                setPadding(dp(22), dp(14), dp(22), dp(16))
                addView(headerCard, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            }
            addView(webSlot, webParams)
        }
        setContentView(root)
        if (tv) close.requestFocus()
        webSlot.post {
            if (isDestroyed || isFinishing) return@post
            try {
                openPage(canvasColor, managing)
            } catch (_: RuntimeException) {
                showLoginFailure("系统网页组件无法启动")
                return@post
            } catch (_: LinkageError) {
                showLoginFailure("系统网页组件不可用")
                return@post
            }
            if (!managing && !webReleased) loginJob = lifecycleScope.launch {
                repeatOnLifecycle(Lifecycle.State.STARTED) {
                    try {
                        if (quark) awaitQuarkLogin() else awaitAliLogin()
                    } catch (error: CancellationException) {
                        throw error
                    } catch (_: Exception) {
                        showLoginFailure("无法完成${label}授权，请重新登录")
                    }
                }
            }
        }
    }

    private fun openPage(canvasColor: Int, managing: Boolean) {
        web = WebView(this)
        if (quark && !managing) quarkPage = QuarkLoginPage(SystemClock.elapsedRealtime())
        with(web) {
            setBackgroundColor(canvasColor)
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = tv || !quark
            // Quark sends mobile browsers to its app download page.
            if (tv || quark) {
                settings.userAgentString = settings.userAgentString
                    .replace(Regex("""\(Linux; Android [^)]*\)"""), "(X11; Linux x86_64)")
                    .replace(" Version/4.0", "")
                    .replace(" Mobile Safari/", " Safari/")
            }
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
                    request.isForMainFrame && !trusted(request.url, forToken = false)

                override fun onPageFinished(view: WebView, url: String) {
                    if (!webReleased && trusted(Uri.parse(url), forToken = false)) {
                        quarkPage?.pageFinished(SystemClock.elapsedRealtime())
                    }
                }

                override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                    if (quark && request.isForMainFrame) showLoginFailure("无法打开夸克网盘网页，请检查网络")
                }

                override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
                    if (quark && request.isForMainFrame) showLoginFailure("夸克网盘网页暂时不可用（HTTP ${response.statusCode}）")
                }

                override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                    showLoginFailure("系统网页组件已停止运行")
                    return true
                }
            }
        }
        webSlot.addView(web)
        web.loadUrl(when {
            quark -> "https://pan.quark.cn/list#/list/all"
            tv && !managing -> "https://www.alipan.com/sign/in?ad__pass__q__loginType=qrcode&back=https%3A%2F%2Fwww.alipan.com%2Fdrive"
            else -> "https://www.alipan.com/drive"
        })
    }

    private fun releaseWeb() {
        if (webReleased) return
        webReleased = true
        loginJob?.cancel()
        if (::web.isInitialized) {
            webSlot.removeView(web)
            web.destroy()
        }
    }

    private fun showLoginFailure(reason: String, webViewHelp: Boolean = true) {
        if (webReleased || isFinishing || isDestroyed) return
        releaseWeb()
        status.text = reason
        val version = if (webViewHelp && Build.VERSION.SDK_INT >= 26) {
            runCatching { WebView.getCurrentWebViewPackage()?.versionName }.getOrNull()
        } else null
        // Recreate the WebView as well as the page after a renderer crash. The
        // pending activity result stays open until the user returns or signs in.
        val retry = styledButton("重新加载") { recreate() }
        webSlot.addView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            addView(TextView(context).apply {
                text = if (webViewHelp) {
                    version?.let { "系统 WebView $it\n" }.orEmpty() +
                        "请检查网络。如果仍无法显示，请更新系统 WebView 或 Chrome 后重试。"
                } else "请重新授权，也可以返回继续浏览。"
                gravity = Gravity.CENTER
                textSize = if (tv) 16f else 14f
                setTextColor(0xFFD1D1D6.toInt())
                setPadding(dp(12), 0, dp(12), dp(16))
            })
            addView(retry)
        })
        if (tv) retry.requestFocus()
    }

    private fun trusted(uri: Uri, forToken: Boolean): Boolean {
        if (uri.scheme != "https" || uri.userInfo != null || uri.port !in setOf(-1, 443)) return false
        val host = uri.host ?: return false
        if (forToken) return host == "www.alipan.com" || host == "www.aliyundrive.com"
        val roots = if (quark) listOf("quark.cn", "uc.cn") else listOf("alipan.com", "aliyundrive.com", "aliyun.com")
        return roots.any { host == it || host.endsWith(".$it") }
    }

    private suspend fun awaitQuarkLogin() {
        val page = checkNotNull(quarkPage)
        var verificationFailures = 0
        while (!isFinishing && !webReleased) {
            val stage = page.observe(selectQuarkLogin(), SystemClock.elapsedRealtime())
            // An old cookie may survive sign-out. Let the user complete the visible
            // sign-in instead of repeatedly checking the same rejected session.
            if ((stage != QuarkLoginPage.Stage.READY || verificationFailures == 0) && CloudEngine.hasQuarkLoginCookie()) {
                status.text = "正在检查夸克网盘连接…"
                val valid = withContext(Dispatchers.IO) {
                    CloudEngine.available(provider).also {
                        if (it) {
                            ensureActive()
                            CookieManager.getInstance().flush()
                            CloudEngine.onQuarkChanged(true)
                        }
                    }
                }
                if (valid) return finishLogin()
                if (++verificationFailures >= 2 && stage != QuarkLoginPage.Stage.READY) {
                    return showLoginFailure("夸克授权未生效，请检查网络并重新登录", webViewHelp = false)
                }
                status.text = "正在确认夸克网盘授权…"
                delay(2_000)
                continue
            }
            status.text = when (stage) {
                QuarkLoginPage.Stage.OPENING -> "正在打开夸克网盘登录页…"
                QuarkLoginPage.Stage.RENDERING -> if (tv) "正在加载夸克登录二维码…" else "正在加载夸克登录表单…"
                QuarkLoginPage.Stage.READY -> loginHint
                QuarkLoginPage.Stage.PAGE_TIMEOUT -> return showLoginFailure("打开夸克网盘登录页超时")
                QuarkLoginPage.Stage.WIDGET_TIMEOUT -> return showLoginFailure(
                    if (tv) "网页已打开，但未显示登录二维码" else "网页已打开，但未显示登录表单"
                )
                QuarkLoginPage.Stage.EXPIRED -> return showLoginFailure("夸克登录授权已失效", webViewHelp = false)
            }
            delay(1_000)
        }
    }

    private suspend fun awaitAliLogin() {
        if (aliWebReady || CloudEngine.hasAliWebSession() && withContext(Dispatchers.IO) {
                CloudEngine.available(provider)
            }) {
            aliWebReady = true
            awaitAliTv()
            return
        }
        while (!isFinishing && !webReleased) {
            val refresh = aliRefresh()
            if (refresh != null) {
                status.text = "正在检查${label}连接…"
                val valid = withContext(Dispatchers.IO) {
                    runCatching { CloudEngine.acceptAli(refresh) }.getOrDefault(false)
                }
                if (isFinishing) return
                if (valid) {
                    aliWebReady = true
                    awaitAliTv()
                    return
                }
                status.text = "暂时无法连接${label}，正在重试…"
                delay(4_000)
            } else {
                status.text = loginHint
                delay(1_000)
            }
        }
    }

    private suspend fun awaitAliTv() {
        try {
            stepBadge?.text = "步骤 2 / 2 · TV 原画扫码授权"
            if (!CloudEngine.hasAliTvConsent()) {
                val accepted = suspendCancellableCoroutine<Boolean> { result ->
                    val dialog = android.app.AlertDialog.Builder(this)
                        .setTitle("使用第三方阿里 TV 授权服务？")
                        .setMessage("原画播放通过第三方 api.extscreen.com 申请二维码。扫码后，该服务会收到授权码，并在续期时收到刷新令牌，可获取账号基本信息及读取全部文件的权限。断开阿里云盘连接会停止本机续期。")
                        .setPositiveButton("同意并继续") { _, _ -> result.resume(true) }
                        .setNegativeButton("取消") { _, _ -> result.resume(false) }
                        .setOnCancelListener { result.resume(false) }.show()
                    result.invokeOnCancellation { dialog.dismiss() }
                }
                if (!accepted) { finish(); return }
                CloudEngine.acceptAliTvRelay()
            }
            status.text = "正在检查阿里 TV 播放授权…"
            if (withContext(Dispatchers.IO) { CloudEngine.aliTvReady() }) {
                finishLogin()
                return
            }
            status.text = "请用同一账号的阿里云盘 App 扫码，授权原画播放"
            if (aliTvSid == null || SystemClock.elapsedRealtime() >= aliTvExpires) {
                val qr = withContext(Dispatchers.IO) { CloudEngine.aliTvQr() }
                val image = qr.getString("image")
                val uri = Uri.parse(image)
                val providerImage = uri.scheme == "https" && uri.userInfo == null && uri.port in setOf(-1, 443) &&
                    (trusted(uri, forToken = false) || uri.host == "api.extscreen.com" ||
                        uri.host?.endsWith(".alicdn.com") == true)
                val inlineImage = image.length <= 1_000_000 && Regex("data:image/(png|jpeg);base64,[A-Za-z0-9+/=]+").matches(image)
                require(providerImage || inlineImage)
                web.stopLoading()
                web.settings.javaScriptEnabled = false
                val bgColor = if (tv) "#101114" else "#0B0B0D"
                web.loadDataWithBaseURL(null, """<meta name="viewport" content="width=device-width,initial-scale=1"><body style="background:$bgColor;color:#F5F5F7;font-family:sans-serif;display:grid;place-items:center;margin:0;height:100vh"><div style="background:$bgColor;border:1px solid rgba(255,255,255,.16);border-radius:18px;padding:24px;display:flex;align-items:center;gap:24px;flex-wrap:wrap;justify-content:center;max-width:92vw"><div style="background:#F7F4EE;padding:12px;border-radius:12px"><img alt="阿里 TV 扫码授权" style="width:min(58vw,220px);max-height:58vh;display:block;object-fit:contain" src="${TextUtils.htmlEncode(image)}"></div><div style="max-width:260px;line-height:1.65;font-size:14px;color:#D1D1D6"><div style="color:#F5F5F7;font-weight:700;font-size:20px;margin-bottom:6px">授权原画播放</div>请使用与刚才登录相同的阿里云盘 App 扫码确认。</div></div></body>""", "text/html", "UTF-8", null)
                aliTvSid = qr.getString("sid")
                aliTvExpires = SystemClock.elapsedRealtime() + 180_000
            }
            val sid = checkNotNull(aliTvSid)
            while (!isFinishing && SystemClock.elapsedRealtime() < aliTvExpires) {
                val state = withContext(Dispatchers.IO) { CloudEngine.aliTvPoll(sid) }
                if (state == "LoginSuccess") {
                    finishLogin()
                    return
                }
                if (state in setOf("QRCodeExpired", "LoginExpired", "LoginCanceled", "LoginFailed")) break
                delay(2_000)
            }
            status.text = "二维码已失效，请返回后重试"
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            status.text = when {
                error.message?.contains("429") == true -> "阿里 TV 授权请求受限，请稍后重试"
                error.message?.contains("账号不同") == true -> "扫码账号与网页登录账号不同，请返回后用同一账号扫码"
                else -> "暂时无法连接阿里 TV 授权，请返回后重试"
            }
        }
    }

    private fun finishLogin() {
        if (isFinishing) return
        setResult(Activity.RESULT_OK)
        finish()
        finishRequest?.complete(true)
    }

    private suspend fun selectQuarkLogin(): String {
        if (web.url?.let(Uri::parse)?.host != "pan.quark.cn") return ""
        val currentMode = if (tv) ".qrcode-display" else "iframe.mobile-container"
        val switchLabel = if (tv) "扫码登录" else "手机登录"
        // The QR container is present before the canvas is drawn. Read only
        // visibility and expiry, never the QR payload or the form contents.
        return evaluate(
            """(() => {
                if (location.origin !== 'https://pan.quark.cn') return '';
                const panel = document.querySelector('.qrcode-container');
                if (panel && /已失效|已过期|已取消/.test(panel.innerText)) return 'expired';
                const current = document.querySelector('$currentMode');
                if (current) {
                    const widget = $tv ? current.querySelector('canvas,img,svg') : current;
                    if (!widget || !widget.clientWidth || !widget.clientHeight ||
                        (widget.tagName === 'IMG' && !widget.naturalWidth) ||
                        getComputedStyle(widget).visibility !== 'visible') return '';
                    if (!$tv && document.activeElement !== current) {
                        current.scrollIntoView({block: 'nearest', inline: 'center'});
                    }
                    return 'ready';
                }
                const choice = Array.from(document.querySelectorAll('[class*="other-mode-item"]'))
                    .find(item => item.textContent.trim() === '$switchLabel' && item.getClientRects().length);
                if (choice) choice.click();
                return '';
            })()"""
        ).trim('"')
    }

    private suspend fun aliRefresh(): String? {
        val location = web.url?.let(Uri::parse) ?: return null
        if (!trusted(location, forToken = true)) return null
        val value = evaluate(
            """(() => {
                if (!['https://www.alipan.com', 'https://www.aliyundrive.com'].includes(location.origin)) return null;
                if (!/^\/drive(?:\/|$)/.test(location.pathname)) return null;
                try { return JSON.parse(localStorage.getItem('token') || '{}').refresh_token || null; }
                catch (_) { return null; }
            })()"""
        )
        return runCatching { JSONTokener(value).nextValue() as? String }
            .getOrNull()?.takeIf { it.length in 16..4096 }
    }

    private suspend fun evaluate(script: String): String = withTimeoutOrNull(2_000) {
        suspendCancellableCoroutine { continuation ->
            web.evaluateJavascript(script) {
                if (continuation.isActive) continuation.resume(it ?: "null")
            }
        }
    } ?: "null"

    private suspend fun disconnect() {
        val cookies = CookieManager.getInstance()
        val hosts = if (quark) listOf("pan.quark.cn", "drive.quark.cn", "drive-pc.quark.cn")
                    else listOf("www.alipan.com", "www.aliyundrive.com")
        if (!quark && !webReleased) evaluate(
            """if (['https://www.alipan.com','https://www.aliyundrive.com'].includes(location.origin)) localStorage.removeItem('token');"""
        )
        for (host in hosts) {
            val url = "https://$host/"
            cookies.getCookie(url).orEmpty().split(';').map { it.substringBefore('=').trim() }.filter { it.isNotEmpty() }.forEach {
                val expiry = "$it=; Max-Age=0; Path=/; Secure"
                cookies.setCookie(url, expiry)
                cookies.setCookie(url, "$expiry; Domain=$host")
                cookies.setCookie(url, "$expiry; Domain=${host.substringAfter('.')}")
            }
        }
        cookies.flush()
        if (quark) CloudEngine.onQuarkChanged(false) else CloudEngine.clearAli()
        finish()
    }

    override fun onDestroy() {
        if (isFinishing) finishRequest?.complete(false)
        releaseWeb()
        super.onDestroy()
    }

    companion object {
        private const val EXTRA_RESUME_HINT = "resumeHint"
        private val promptLock = Mutex()
        private var pending: CompletableDeferred<Boolean>? = null

        internal fun open(context: Context, provider: String, await: Boolean = false, resumeHint: String? = null) {
            context.startActivity(Intent(context, CloudLoginActivity::class.java)
                .putExtra("provider", provider)
                .putExtra("pending", await)
                .apply {
                    if (!resumeHint.isNullOrBlank()) putExtra(EXTRA_RESUME_HINT, resumeHint)
                    if (context !is Activity) addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                })
        }

        internal suspend fun connect(context: Context, provider: String, resumeHint: String? = null): Boolean = withContext(Dispatchers.Main) {
            promptLock.withLock {
                val result = CompletableDeferred<Boolean>()
                pending = result
                try {
                    open(context, provider, await = true, resumeHint = resumeHint)
                    result.await()
                } finally {
                    pending = null
                }
            }
        }
    }
}
