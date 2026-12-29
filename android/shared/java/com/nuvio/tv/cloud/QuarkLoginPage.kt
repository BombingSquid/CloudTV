package com.nuvio.tv.cloud

/** Page navigation and rendering the sign-in widget have separate failure modes.
 * Don't put a deadline on the user while the QR or phone form is visible. */
internal class QuarkLoginPage(private val startedAt: Long) {
    enum class Stage { OPENING, RENDERING, READY, PAGE_TIMEOUT, WIDGET_TIMEOUT, EXPIRED }

    private var loadedAt: Long? = null

    fun pageFinished(now: Long) {
        // Redirects and repeated callbacks cannot extend the wait indefinitely.
        if (loadedAt == null) loadedAt = now
    }

    fun observe(widget: String, now: Long): Stage {
        if (widget == "expired") return Stage.EXPIRED
        if (widget == "ready") {
            loadedAt = now
            return Stage.READY
        }
        val loaded = loadedAt ?: return if (now - startedAt >= 20_000L) Stage.PAGE_TIMEOUT else Stage.OPENING
        return if (now - loaded >= 15_000L) Stage.WIDGET_TIMEOUT else Stage.RENDERING
    }
}
