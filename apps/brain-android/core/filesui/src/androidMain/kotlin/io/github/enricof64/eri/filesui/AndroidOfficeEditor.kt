// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.annotation.SuppressLint
import android.content.Context
import android.net.http.SslError
import android.os.Message
import android.view.ViewGroup
import android.webkit.ConsoleMessage
import android.webkit.CookieManager
import android.webkit.GeolocationPermissions
import android.webkit.PermissionRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import io.github.enricof64.eri.files.EditSession
import io.github.enricof64.eri.files.EditorLoad
import io.github.enricof64.eri.files.OfficeEditing

/**
 * The document editor in a WebView, for ONE screen. The page is the editor and nothing else:
 *  - JavaScript is on (the editor is a web app) and only here: the view is made when the screen opens and destroyed when it closes;
 *  - no file or content access, no JS bridge (`addJavascriptInterface` is never called), no mixed content, no geolocation, camera or
 *    microphone (every permission request is denied), no downloads, no extra windows, no file chooser;
 *  - top-level navigation stays on the editor's origin; a link to anywhere else is dropped;
 *  - third-party cookies stay off (the editor is the top page, its cookies are its own);
 *  - the screen stays on while editing; the console is swallowed (a page message could hold the token) and nothing is logged here.
 */
@SuppressLint("SetJavaScriptEnabled")
internal fun hardenEditorSettings(s: WebSettings) {
    s.javaScriptEnabled = true // the editor is a web app; this view is used for nothing else
    s.domStorageEnabled = true
    s.allowFileAccess = false
    s.allowContentAccess = false
    @Suppress("DEPRECATION") run {
        s.allowFileAccessFromFileURLs = false
        s.allowUniversalAccessFromFileURLs = false
        s.saveFormData = false
    }
    s.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
    s.setGeolocationEnabled(false)
    s.javaScriptCanOpenWindowsAutomatically = false
    s.setSupportMultipleWindows(false)
    s.mediaPlaybackRequiresUserGesture = true
    s.cacheMode = WebSettings.LOAD_NO_CACHE
}

/** The WebView client of the editor: [origin] is the one place it may go; failures of the main page go to [onFailed]. */
internal class EditorWebClient(private val origin: String, private val onLoaded: () -> Unit, private val onFailed: () -> Unit) : WebViewClient() {
    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
        !OfficeEditing.sameOrigin(request.url.toString(), origin) // true = handled (dropped)

    override fun onPageFinished(view: WebView, url: String?) { onLoaded() }

    override fun onReceivedError(view: WebView, request: WebResourceRequest, error: android.webkit.WebResourceError) {
        if (request.isForMainFrame) onFailed()
    }

    override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, errorResponse: android.webkit.WebResourceResponse) {
        if (request.isForMainFrame && errorResponse.statusCode >= 400) onFailed()
    }

    @SuppressLint("WebViewClientOnReceivedSslError")
    override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) { handler.cancel(); onFailed() } // never proceed

    override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean { onFailed(); return true }
}

/** Denies everything the editor could ask of the phone. */
internal class EditorChromeClient : WebChromeClient() {
    override fun onPermissionRequest(request: PermissionRequest) { request.deny() }
    override fun onGeolocationPermissionsShowPrompt(origin: String, callback: GeolocationPermissions.Callback) { callback.invoke(origin, false, false) }
    override fun onShowFileChooser(webView: WebView, filePathCallback: ValueCallback<Array<android.net.Uri>>, fileChooserParams: FileChooserParams): Boolean {
        filePathCallback.onReceiveValue(null); return true
    }
    override fun onCreateWindow(view: WebView, isDialog: Boolean, isUserGesture: Boolean, resultMsg: Message): Boolean = false
    override fun onConsoleMessage(consoleMessage: ConsoleMessage): Boolean = true // consumed: no logcat line from the page
}

internal fun newEditorWebView(context: Context, load: EditorLoad, onLoaded: () -> Unit, onFailed: () -> Unit): WebView {
    val w = WebView(context)
    w.layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
    hardenEditorSettings(w.settings)
    CookieManager.getInstance().setAcceptThirdPartyCookies(w, false)
    w.keepScreenOn = true
    w.webViewClient = EditorWebClient(load.origin, onLoaded, onFailed)
    w.webChromeClient = EditorChromeClient()
    w.setDownloadListener { _, _, _, _, _ -> } // downloads are blocked
    w.isLongClickable = true
    // the first load: the token travels in the POST body when the server gave a form (it stays out of the address and the logs)
    val body = load.postBody
    if (body != null) w.postUrl(load.url, body.toByteArray(Charsets.UTF_8)) else w.loadUrl(load.url)
    return w
}

@Composable
internal fun AndroidOfficeEditor(
    load: EditorLoad, renewed: EditSession?, renewCount: Int, saveTick: Int,
    onLoaded: () -> Unit, onFailed: () -> Unit, modifier: Modifier,
) {
    val loaded by rememberUpdatedState(onLoaded)
    val failed by rememberUpdatedState(onFailed)
    val view = remember(load) { arrayOfNulls<WebView>(1) }
    // handing over a renewed token / asking for a save: a message into the page, never a bridge
    LaunchedEffect(renewCount) { if (renewed != null && renewCount > 0) view[0]?.evaluateJavascript(OfficeEditing.tokenScript(renewed, load.origin), null) }
    LaunchedEffect(saveTick) { if (saveTick > 0) view[0]?.evaluateJavascript(OfficeEditing.saveScript(load.origin), null) }
    DisposableEffect(load) {
        onDispose {
            view[0]?.let { w ->
                w.stopLoading(); w.loadUrl("about:blank"); w.clearHistory(); w.clearCache(true)
                (w.parent as? ViewGroup)?.removeView(w); w.removeAllViews(); w.destroy()
            }
            view[0] = null
        }
    }
    AndroidView(factory = { ctx -> newEditorWebView(ctx, load, { loaded() }, { failed() }).also { view[0] = it } }, modifier = modifier)
}
