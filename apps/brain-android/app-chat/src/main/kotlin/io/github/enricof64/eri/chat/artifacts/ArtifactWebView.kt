// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.artifacts

import io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel
import android.annotation.SuppressLint
import android.net.Uri
import android.os.Message
import android.webkit.CookieManager
import android.webkit.GeolocationPermissions
import android.webkit.JsPromptResult
import android.webkit.JsResult
import android.webkit.PermissionRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.viewinterop.AndroidView
import io.github.enricof64.eri.chat.artifacts.ArtifactWebViewPolicy.Flag
import java.io.ByteArrayInputStream

/**
 * The preview of an artifact: [html] (the server's viewer document, already
 * fetched with the token by the app) in a WebView locked down by
 * [ArtifactWebViewPolicy]. A new WebView for every document ([documentKey]), so
 * nothing (not even `window.name`) carries over from one artifact to the next.
 */
@Composable
fun ArtifactWebView(
    html: String,
    documentKey: Any,
    background: Color,
    onRendererGone: () -> Unit,
    modifier: Modifier = Modifier,
    /** #354: the messages of an OpenUI card ([ArtifactCardChannel]); null = none (every other type). */
    onCardMessage: ((ArtifactCardChannel.Message) -> Unit)? = null,
    artifactType: String = "",
    serverBaseUrl: String? = null,
) {
    val gone = rememberUpdatedState(onRendererGone)
    val card = rememberUpdatedState(onCardMessage)
    key(documentKey) {
        AndroidView(
            factory = { ctx ->
                WebView(ctx).apply {
                    applyArtifactPolicy({ gone.value() }, cardReader(html, artifactType) { m -> card.value?.invoke(m) }
                        .takeIf { onCardMessage != null && artifactType == "ui" },
                        mapNet = ArtifactMapNet(artifactType, serverBaseUrl).takeIf { artifactType == ArtifactMapNetPolicy.TYPE })
                    setBackgroundColor(background.toArgb())
                    loadDataWithBaseURL(ArtifactWebViewPolicy.BASE_URL, html, ArtifactWebViewPolicy.MIME, ArtifactWebViewPolicy.ENCODING, null)
                }
            },
            onRelease = { wv ->
                wv.stopLoading()
                wv.destroy()
            },
            modifier = modifier,
        )
    }
}

/** Applies every switch of [ArtifactWebViewPolicy] to this WebView, and its clients. */
// JavaScript is on by design (charts, diagrams and html artifacts need it); see ArtifactWebViewPolicy.
// The FILE_URL_* and DATABASE setters are deprecated but still honoured: they are set
// explicitly so the policy does not depend on platform defaults.
@SuppressLint("SetJavaScriptEnabled")
@Suppress("DEPRECATION")
fun WebView.applyArtifactPolicy(
    onRendererGone: () -> Unit,
    onRefusedNavigation: ((WebResourceRequest) -> Unit)? = null,
    /** The document finished loading (an inline card then measures itself, InlineCardView.kt). */
    onPageFinished: ((WebView) -> Unit)? = null,
    mapNet: ArtifactMapNet? = null,
) {
    val cookies = CookieManager.getInstance()
    for ((flag, on) in ArtifactWebViewPolicy.FLAGS) {
        when (flag) {
            Flag.JAVASCRIPT -> settings.javaScriptEnabled = on
            Flag.FILE_ACCESS -> settings.allowFileAccess = on
            Flag.CONTENT_ACCESS -> settings.allowContentAccess = on
            Flag.FILE_URL_FILE_ACCESS -> settings.allowFileAccessFromFileURLs = on
            Flag.FILE_URL_UNIVERSAL_ACCESS -> settings.allowUniversalAccessFromFileURLs = on
            Flag.DOM_STORAGE -> settings.domStorageEnabled = on
            Flag.DATABASE -> settings.databaseEnabled = on
            Flag.GEOLOCATION -> settings.setGeolocationEnabled(on)
            Flag.MULTIPLE_WINDOWS -> settings.setSupportMultipleWindows(on)
            Flag.JS_OPENS_WINDOWS -> settings.javaScriptCanOpenWindowsAutomatically = on
            Flag.MEDIA_NEEDS_USER_GESTURE -> settings.mediaPlaybackRequiresUserGesture = on
            Flag.SAFE_BROWSING -> settings.safeBrowsingEnabled = on
            Flag.BLOCK_NETWORK_LOADS -> settings.blockNetworkLoads = on
            Flag.BLOCK_NETWORK_IMAGES -> settings.blockNetworkImage = on
            // No WebView in this app needs cookies (its HTTP goes through OkHttp).
            Flag.ACCEPT_COOKIES -> cookies.setAcceptCookie(on)
            Flag.ACCEPT_THIRD_PARTY_COOKIES -> cookies.setAcceptThirdPartyCookies(this, on)
        }
    }
    settings.cacheMode = WebSettings.LOAD_NO_CACHE
    // No addJavascriptInterface anywhere (ArtifactWebViewPolicy.JS_INTERFACES is empty).
    webViewClient = ArtifactWebViewClient(onRendererGone, onRefusedNavigation, onPageFinished, mapNet)
    webChromeClient = ArtifactChromeClient()
}

/**
 * Reads the refused navigations of a `ui` card ([ArtifactCardChannel]): the
 * follow-ups frozen in [html], a tap on the main frame, the rate limit. One
 * per WebView: an inline card's reader knows only ITS page's lists.
 */
internal fun cardReader(html: String, type: String, onMessage: (ArtifactCardChannel.Message) -> Unit): (WebResourceRequest) -> Unit {
    val followups = ArtifactCardChannel.followupsIn(html)
    val actions = ArtifactCardChannel.actionsIn(html)
    val limiter = ArtifactCardChannel.Limiter()
    return { req ->
        ArtifactCardChannel.parse(req.url?.toString(), type, req.hasGesture(), req.isForMainFrame, followups, actions)
            ?.takeIf { limiter.allow() }
            ?.let(onMessage)
    }
}

private class ArtifactWebViewClient(
    private val onRendererGone: () -> Unit,
    private val onRefusedNavigation: ((WebResourceRequest) -> Unit)? = null,
    private val onPageFinished: ((WebView) -> Unit)? = null,
    private val mapNet: ArtifactMapNet? = null,
) : WebViewClient() {

    override fun onPageFinished(view: WebView?, url: String?) {
        if (view != null) onPageFinished?.invoke(view)
    }

    /** Every request that could leave the WebView gets an empty local 403 (only data:/blob: pass, see the policy). SPEC §102: a `map` artifact's pinned library and tiles, fetched by the app (ArtifactMapNetPolicy). */
    override fun shouldInterceptRequest(view: WebView?, request: WebResourceRequest?): WebResourceResponse? {
        if (ArtifactWebViewPolicy.isAllowedRequest(request?.url?.toString())) return null
        mapNet?.intercept(request)?.let { return it }
        return blocked()
    }

    /** Every navigation (link, `location = …`, form) is refused; a `ui` card's are read first (#354). */
    override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
        if (request != null) onRefusedNavigation?.invoke(request)
        return !ArtifactWebViewPolicy.isAllowedNavigation(request?.url?.toString())
    }

    /** A renderer crash (or kill) must not take the app down: drop this preview. */
    override fun onRenderProcessGone(view: WebView?, detail: RenderProcessGoneDetail?): Boolean {
        onRendererGone()
        return true
    }

    private fun blocked() = WebResourceResponse(
        ArtifactWebViewPolicy.BLOCKED_MIME,
        ArtifactWebViewPolicy.ENCODING,
        ArtifactWebViewPolicy.BLOCKED_STATUS,
        ArtifactWebViewPolicy.BLOCKED_REASON,
        emptyMap(),
        ByteArrayInputStream(ByteArray(0)),
    )
}

private class ArtifactChromeClient : WebChromeClient() {

    override fun onPermissionRequest(request: PermissionRequest?) {
        val grant = ArtifactWebViewPolicy.grantedPermissions(request?.resources?.toList().orEmpty())
        if (grant.isEmpty()) request?.deny() else request?.grant(grant.toTypedArray())
    }

    override fun onGeolocationPermissionsShowPrompt(origin: String?, callback: GeolocationPermissions.Callback?) {
        callback?.invoke(origin, ArtifactWebViewPolicy.ALLOW_GEOLOCATION, false)
    }

    override fun onShowFileChooser(view: WebView?, callback: ValueCallback<Array<Uri>>?, params: FileChooserParams?): Boolean {
        if (ArtifactWebViewPolicy.ALLOW_FILE_CHOOSER) return false
        callback?.onReceiveValue(null)
        return true
    }

    override fun onCreateWindow(view: WebView?, isDialog: Boolean, isUserGesture: Boolean, resultMsg: Message?): Boolean = false

    override fun onJsAlert(view: WebView?, url: String?, message: String?, result: JsResult?): Boolean = cancel(result)
    override fun onJsConfirm(view: WebView?, url: String?, message: String?, result: JsResult?): Boolean = cancel(result)
    override fun onJsPrompt(view: WebView?, url: String?, message: String?, defaultValue: String?, result: JsPromptResult?): Boolean = cancel(result)
    override fun onJsBeforeUnload(view: WebView?, url: String?, message: String?, result: JsResult?): Boolean = cancel(result)

    private fun cancel(result: JsResult?): Boolean {
        if (!ArtifactWebViewPolicy.ALLOW_JS_DIALOGS) result?.cancel()
        return !ArtifactWebViewPolicy.ALLOW_JS_DIALOGS
    }
}
