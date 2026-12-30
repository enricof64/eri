// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.UIKitInteropProperties
import androidx.compose.ui.viewinterop.UIKitView
import io.github.enricof64.eri.files.EditSession
import io.github.enricof64.eri.files.EditorLoad
import io.github.enricof64.eri.files.OfficeEditing
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.ObjCSignatureOverride
import platform.CoreGraphics.CGRectMake
import platform.Foundation.NSError
import platform.Foundation.HTTPBody
import platform.Foundation.HTTPMethod
import platform.Foundation.NSHTTPURLResponse
import platform.Foundation.setValue
import platform.Foundation.NSMutableURLRequest
import platform.Foundation.NSURL
import platform.Foundation.NSURLAuthenticationChallenge
import platform.Foundation.NSURLCredential
import platform.Foundation.NSURLSessionAuthChallengeCancelAuthenticationChallenge
import platform.Foundation.NSURLSessionAuthChallengeDisposition
import platform.UIKit.UIApplication
import platform.UIKit.UIView
import platform.WebKit.WKFrameInfo
import platform.WebKit.WKMediaCaptureType
import platform.WebKit.WKNavigation
import platform.WebKit.WKNavigationAction
import platform.WebKit.WKNavigationActionPolicy
import platform.WebKit.WKNavigationDelegateProtocol
import platform.WebKit.WKNavigationResponse
import platform.WebKit.WKNavigationResponsePolicy
import platform.WebKit.WKPermissionDecision
import platform.WebKit.WKSecurityOrigin
import platform.WebKit.WKUIDelegateProtocol
import platform.WebKit.WKWebView
import platform.WebKit.WKWebViewConfiguration
import platform.WebKit.WKWebsiteDataStore
import platform.WebKit.WKWindowFeatures
import platform.WebKit.WKWebpagePreferences
import platform.darwin.NSObject

/**
 * The document editor in a WKWebView, for ONE screen (the iOS twin of Android's `AndroidOfficeEditor`, same contract):
 *  - JavaScript is on (the editor is a web app) and only in this view, which is made when the screen opens and released when it closes;
 *  - a non-persistent data store: no cookie or storage outlives the screen, none is shared with the app;
 *  - no script message handler (no bridge) and no custom URL scheme handler are ever added;
 *  - top-level navigation stays on the editor's origin, a link elsewhere is dropped; a new window is refused;
 *  - camera, microphone and motion requests are denied; a TLS challenge is cancelled, never accepted;
 *  - the screen stays awake while editing (idle timer off, restored on release).
 * The renewed token and the save request reach the page as a message to it ([OfficeEditing.tokenScript] / [OfficeEditing.saveScript]).
 */
@Composable
internal fun IosOfficeEditor(
    load: EditorLoad, renewed: EditSession?, renewCount: Int, saveTick: Int,
    onLoaded: () -> Unit, onFailed: () -> Unit, modifier: Modifier,
) {
    val loaded = rememberUpdatedState(onLoaded)
    val failed = rememberUpdatedState(onFailed)
    val host = remember(load) { EditorWebHost(load, { loaded.value() }, { failed.value() }) }
    LaunchedEffect(renewCount) { if (renewed != null && renewCount > 0) host.run(OfficeEditing.tokenScript(renewed, load.origin)) }
    LaunchedEffect(saveTick) { if (saveTick > 0) host.run(OfficeEditing.saveScript(load.origin)) }
    UIKitView(
        factory = { host.create() },
        modifier = modifier,
        onRelease = { host.dispose() },
        properties = UIKitInteropProperties(isInteractive = true, isNativeAccessibilityEnabled = true),
    )
}

/**
 * Owns one web view and its delegates. WKWebView holds `navigationDelegate` and `UIDelegate` WEAKLY: a delegate the Kotlin/Native GC
 * collects would silently leave navigation at its default (allow), so every live host is kept in [liveEditors] until [dispose].
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal class EditorWebHost(
    private val load: EditorLoad,
    private val onLoaded: () -> Unit,
    private val onFailed: () -> Unit,
) : NSObject(), WKNavigationDelegateProtocol, WKUIDelegateProtocol {
    private var web: WKWebView? = null
    private var disposed = false
    private var idleBefore: Boolean? = null

    fun create(): UIView {
        liveEditors.add(this)
        val cfg = WKWebViewConfiguration().apply {
            websiteDataStore = WKWebsiteDataStore.nonPersistentDataStore()
            defaultWebpagePreferences = WKWebpagePreferences().apply { allowsContentJavaScript = true }
            allowsInlineMediaPlayback = true
            // no WKScriptMessageHandler (no bridge) and no WKURLSchemeHandler are ever added
        }
        val w = WKWebView(frame = CGRectMake(0.0, 0.0, 0.0, 0.0), configuration = cfg)
        web = w
        w.navigationDelegate = this
        w.UIDelegate = this
        w.allowsLinkPreview = false
        w.allowsBackForwardNavigationGestures = false
        idleBefore = UIApplication.sharedApplication.idleTimerDisabled
        UIApplication.sharedApplication.idleTimerDisabled = true
        val url = NSURL(string = load.url)
        // the first load: the token travels in the POST body when the server gave a form (it stays out of the address)
        val req = NSMutableURLRequest(uRL = url)
        val body = load.postBody
        if (body != null) {
            req.HTTPMethod = "POST"
            req.setValue("application/x-www-form-urlencoded", forHTTPHeaderField = "Content-Type")
            req.HTTPBody = body.encodeToByteArray().toNSData()
        }
        w.loadRequest(req)
        return w
    }

    fun run(script: String) { web?.evaluateJavaScript(script, completionHandler = null) }

    fun dispose() {
        disposed = true
        web?.let {
            it.stopLoading()
            it.navigationDelegate = null
            it.UIDelegate = null
            it.loadHTMLString("", baseURL = null)
        }
        web = null
        idleBefore?.let { UIApplication.sharedApplication.idleTimerDisabled = it }
        liveEditors.remove(this)
    }

    // ---- navigation: the editor's origin only

    override fun webView(webView: WKWebView, decidePolicyForNavigationAction: WKNavigationAction, decisionHandler: (WKNavigationActionPolicy) -> Unit) {
        val url = decidePolicyForNavigationAction.request.URL?.absoluteString.orEmpty()
        val allowed = OfficeEditing.sameOrigin(url, load.origin) || url == "about:blank"
        decisionHandler(if (allowed) WKNavigationActionPolicy.WKNavigationActionPolicyAllow else WKNavigationActionPolicy.WKNavigationActionPolicyCancel)
    }

    /** An error answer for the page itself is a failure; a download (a response the view cannot show) is never started. */
    override fun webView(webView: WKWebView, decidePolicyForNavigationResponse: WKNavigationResponse, decisionHandler: (WKNavigationResponsePolicy) -> Unit) {
        val status = (decidePolicyForNavigationResponse.response as? NSHTTPURLResponse)?.statusCode ?: 200L
        if (decidePolicyForNavigationResponse.forMainFrame && status >= 400L && !disposed) { onFailed(); decisionHandler(WKNavigationResponsePolicy.WKNavigationResponsePolicyCancel); return }
        decisionHandler(if (decidePolicyForNavigationResponse.canShowMIMEType) WKNavigationResponsePolicy.WKNavigationResponsePolicyAllow else WKNavigationResponsePolicy.WKNavigationResponsePolicyCancel)
    }

    override fun webView(webView: WKWebView, didFinishNavigation: WKNavigation?) { if (!disposed) onLoaded() }
    @ObjCSignatureOverride
    override fun webView(webView: WKWebView, didFailNavigation: WKNavigation?, withError: NSError) { if (!disposed) onFailed() }
    @ObjCSignatureOverride
    override fun webView(webView: WKWebView, didFailProvisionalNavigation: WKNavigation?, withError: NSError) { if (!disposed) onFailed() }
    override fun webViewWebContentProcessDidTerminate(webView: WKWebView) { if (!disposed) onFailed() }

    /** A certificate that does not verify is never accepted: the page fails and the screen says so. */
    override fun webView(webView: WKWebView, didReceiveAuthenticationChallenge: NSURLAuthenticationChallenge, completionHandler: (NSURLSessionAuthChallengeDisposition, NSURLCredential?) -> Unit) {
        completionHandler(NSURLSessionAuthChallengeCancelAuthenticationChallenge, null)
    }

    // ---- UI: nothing the page asks for is granted

    override fun webView(webView: WKWebView, createWebViewWithConfiguration: WKWebViewConfiguration, forNavigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures): WKWebView? = null

    override fun webView(webView: WKWebView, runJavaScriptAlertPanelWithMessage: String, initiatedByFrame: WKFrameInfo, completionHandler: () -> Unit) = completionHandler()

    override fun webView(webView: WKWebView, runJavaScriptConfirmPanelWithMessage: String, initiatedByFrame: WKFrameInfo, completionHandler: (Boolean) -> Unit) = completionHandler(false)

    override fun webView(webView: WKWebView, runJavaScriptTextInputPanelWithPrompt: String, defaultText: String?, initiatedByFrame: WKFrameInfo, completionHandler: (String?) -> Unit) = completionHandler(null)

    override fun webView(webView: WKWebView, requestMediaCapturePermissionForOrigin: WKSecurityOrigin, initiatedByFrame: WKFrameInfo, type: WKMediaCaptureType, decisionHandler: (WKPermissionDecision) -> Unit) =
        decisionHandler(WKPermissionDecision.WKPermissionDecisionDeny)

    override fun webView(webView: WKWebView, requestDeviceOrientationAndMotionPermissionForOrigin: WKSecurityOrigin, initiatedByFrame: WKFrameInfo, decisionHandler: (WKPermissionDecision) -> Unit) =
        decisionHandler(WKPermissionDecision.WKPermissionDecisionDeny)
}

/** Strong references to every live host (see [EditorWebHost]). Top level: an ObjC subclass cannot hold fields in a companion. */
private val liveEditors = mutableSetOf<EditorWebHost>()
