// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.ios.artifacts

import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.viewinterop.UIKitInteropProperties
import androidx.compose.ui.viewinterop.UIKitView
import io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel
import io.github.enricof64.eri.chatui.artifacts.ArtifactSandbox
import io.github.enricof64.eri.chatui.artifacts.ArtifactSurfaceSpec
import io.github.enricof64.eri.chatui.artifacts.InlineCards
import io.github.enricof64.eri.chatui.artifacts.NavigationGate
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.ObjCAction
import platform.CoreGraphics.CGRectMake
import platform.Foundation.NSError
import platform.Foundation.NSNumber
import platform.Foundation.NSSelectorFromString
import platform.Foundation.NSURL
import platform.Foundation.NSURLAuthenticationChallenge
import platform.Foundation.NSURLSessionAuthChallengeCancelAuthenticationChallenge
import platform.Foundation.NSURLSessionAuthChallengeDisposition
import platform.Foundation.NSURLCredential
import platform.UIKit.UIColor
import platform.UIKit.UIGestureRecognizer
import platform.UIKit.UIGestureRecognizerDelegateProtocol
import platform.UIKit.UIGestureRecognizerStateBegan
import platform.UIKit.UILongPressGestureRecognizer
import platform.UIKit.UIView
import platform.WebKit.WKAudiovisualMediaTypeAll
import platform.WebKit.WKContentRuleList
import platform.WebKit.WKContentRuleListStore
import platform.WebKit.WKContentWorld
import platform.WebKit.WKDataDetectorTypeNone
import platform.WebKit.WKFrameInfo
import platform.WebKit.WKMediaCaptureType
import platform.WebKit.WKNavigation
import platform.WebKit.WKNavigationAction
import platform.WebKit.WKNavigationActionPolicy
import platform.WebKit.WKNavigationDelegateProtocol
import platform.WebKit.WKNavigationTypeLinkActivated
import platform.WebKit.WKPermissionDecision
import platform.WebKit.WKSecurityOrigin
import platform.WebKit.WKUIDelegateProtocol
import platform.WebKit.WKWebView
import platform.WebKit.WKWebViewConfiguration
import platform.WebKit.WKWebpagePreferences
import platform.WebKit.WKWebsiteDataStore
import platform.WebKit.WKWindowFeatures
import platform.darwin.NSObject
import platform.darwin.dispatch_after
import platform.darwin.dispatch_async
import platform.darwin.dispatch_get_main_queue
import platform.darwin.dispatch_time
import platform.darwin.DISPATCH_TIME_NOW

/**
 * The sandboxed artifact preview on iOS: a WKWebView configured by [ArtifactSandbox] (read that first: it is the
 * contract, and `ArtifactSandboxTest` is its test). One new web view per document key; nothing is shared between two.
 */
@Composable
internal fun IosArtifactWebView(spec: ArtifactSurfaceSpec, modifier: Modifier) {
    key(spec.documentKey) {
        val host = remember { ArtifactWebHost(spec) }
        UIKitView(
            factory = { host.create() },
            modifier = modifier,
            onRelease = { host.dispose() },
            properties = UIKitInteropProperties(isInteractive = true, isNativeAccessibilityEnabled = true),
        )
    }
}

/**
 * Owns one web view and its two delegates. WKWebView holds `navigationDelegate` and `UIDelegate` WEAKLY: a delegate the
 * Kotlin/Native GC collects would silently leave navigation at its default («allow»), so every live host is kept in
 * [live] until [dispose], whatever Compose does with its own reference.
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal class ArtifactWebHost(private val spec: ArtifactSurfaceSpec) : NSObject(), WKNavigationDelegateProtocol, WKUIDelegateProtocol {
    private val gate = NavigationGate()
    private var web: WKWebView? = null
    private var disposed = false
    private var lastTouchMs = 0L
    private val touchSpy = TouchSpy { lastTouchMs = nowMs() }

    // The card channel is read from refused navigations, exactly like Android (see ArtifactCardChannel).
    private val card = spec.onCardMessage?.takeIf { spec.artifactType == InlineCards.TYPE }
    private val followups = if (card != null) ArtifactCardChannel.followupsIn(spec.html) else emptyList()
    private val actions = if (card != null) ArtifactCardChannel.actionsIn(spec.html) else emptyList()
    private val limiter = ArtifactCardChannel.Limiter()

    fun create(): UIView {
        live.add(this)
        val cfg = WKWebViewConfiguration().apply {
            // no cookies, storage or cache that outlive this preview, none shared with the app or with another artifact
            websiteDataStore = WKWebsiteDataStore.nonPersistentDataStore()
            defaultWebpagePreferences = WKWebpagePreferences().apply { allowsContentJavaScript = ArtifactSandbox.FLAGS.getValue(ArtifactSandbox.Flag.JAVASCRIPT) }
            preferences.javaScriptCanOpenWindowsAutomatically = ArtifactSandbox.FLAGS.getValue(ArtifactSandbox.Flag.JS_OPENS_WINDOWS)
            mediaTypesRequiringUserActionForPlayback = if (ArtifactSandbox.FLAGS.getValue(ArtifactSandbox.Flag.MEDIA_NEEDS_USER_ACTION)) WKAudiovisualMediaTypeAll else 0uL
            allowsAirPlayForMediaPlayback = ArtifactSandbox.FLAGS.getValue(ArtifactSandbox.Flag.AIRPLAY)
            allowsPictureInPictureMediaPlayback = ArtifactSandbox.FLAGS.getValue(ArtifactSandbox.Flag.PICTURE_IN_PICTURE)
            allowsInlineMediaPlayback = true
            dataDetectorTypes = WKDataDetectorTypeNone
            // no WKScriptMessageHandler (no bridge) and no WKURLSchemeHandler (no custom scheme) are ever added
        }
        val w = WKWebView(frame = CGRectMake(0.0, 0.0, 0.0, 0.0), configuration = cfg)
        web = w
        w.navigationDelegate = this
        w.UIDelegate = this
        w.allowsLinkPreview = ArtifactSandbox.FLAGS.getValue(ArtifactSandbox.Flag.LINK_PREVIEW)
        w.allowsBackForwardNavigationGestures = ArtifactSandbox.FLAGS.getValue(ArtifactSandbox.Flag.BACK_FORWARD_GESTURES)
        val bg = spec.background.toArgb()
        val ui = UIColor(
            red = ((bg shr 16) and 0xFF) / 255.0, green = ((bg shr 8) and 0xFF) / 255.0, blue = (bg and 0xFF) / 255.0, alpha = 1.0,
        )
        w.opaque = false
        w.backgroundColor = ui
        w.scrollView.backgroundColor = ui
        if (spec.onContentHeight != null) { w.scrollView.scrollEnabled = false; w.scrollView.bounces = false }
        if (card != null) {
            // a tap in the last two seconds stands in for Android's `hasGesture()`: WKNavigationAction has no such flag
            val g = UILongPressGestureRecognizer(target = touchSpy, action = NSSelectorFromString("touched:"))
            g.minimumPressDuration = 0.0
            g.cancelsTouchesInView = false
            g.delegate = touchSpy
            w.addGestureRecognizer(g)
        }
        // The rule list is compiled FIRST; only then is the document loaded. If it cannot be compiled the page is not shown.
        val store = WKContentRuleListStore.defaultStore()
        if (store == null) {
            // fail closed: no rule list, no page (and the viewer says so)
            log("rule list store missing")
            dispatch_async(dispatch_get_main_queue()) { if (!disposed) spec.onSandboxFailed() }
            return w
        }
        store.compileContentRuleListForIdentifier(
            ArtifactSandbox.RULE_LIST_ID, encodedContentRuleList = ArtifactSandbox.CONTENT_RULES,
        ) { list: WKContentRuleList?, error: NSError? ->
            dispatch_async(dispatch_get_main_queue()) {
                val view = web
                if (disposed || view == null) return@dispatch_async
                if (list == null || error != null) { log("rule list NOT compiled: ${error?.localizedDescription}"); spec.onSandboxFailed(); return@dispatch_async }
                log("rule list compiled, loading the document (${spec.html.length} chars, ${spec.artifactType})")
                view.configuration.userContentController.addContentRuleList(list)
                view.loadHTMLString(spec.html, baseURL = NSURL(string = ArtifactSandbox.BASE_URL))
            }
        }
        return w
    }

    fun dispose() {
        disposed = true
        web?.let {
            it.stopLoading()
            it.navigationDelegate = null
            it.UIDelegate = null
            it.configuration.userContentController.removeAllContentRuleLists()
        }
        web = null
        live.remove(this)
    }

    // ── navigation: one document load, then nothing ─────────────────────────

    override fun webView(webView: WKWebView, decidePolicyForNavigationAction: WKNavigationAction, decisionHandler: (WKNavigationActionPolicy) -> Unit) {
        val url = decidePolicyForNavigationAction.request.URL?.absoluteString
        val main = decidePolicyForNavigationAction.targetFrame?.mainFrame ?: false
        val verdict = gate.allow(url, main)
        log("navigation main=$main url=${url?.take(160)} -> ${if (verdict) "ALLOW" else "CANCEL"}")
        if (verdict) { decisionHandler(WKNavigationActionPolicy.WKNavigationActionPolicyAllow); return }
        // refused; a `ui` card's follow-up is READ from the refused URL, never followed
        card?.let { onMessage ->
            val gesture = nowMs() - lastTouchMs < GESTURE_WINDOW_MS
            ArtifactCardChannel.parse(url, spec.artifactType, gesture, main, followups, actions)?.takeIf { limiter.allow() }?.let(onMessage)
        }
        decisionHandler(WKNavigationActionPolicy.WKNavigationActionPolicyCancel)
    }

    override fun webView(webView: WKWebView, didFinishNavigation: WKNavigation?) {
        val report = spec.onContentHeight ?: return
        // the renderer draws asynchronously: read the height a few times; the APP asks, in its own JavaScript world
        for (ms in MEASURE_AT) after(ms) {
            val view = web ?: return@after
            view.evaluateJavaScript(InlineCards.MEASURE_JS, inFrame = null, inContentWorld = WKContentWorld.defaultClientWorld) { result, _ ->
                report((result as? NSNumber)?.stringValue)
            }
        }
    }

    override fun webViewWebContentProcessDidTerminate(webView: WKWebView) {
        // drop the preview; never reload it by itself
        spec.onRendererGone()
    }

    override fun webView(webView: WKWebView, didReceiveAuthenticationChallenge: NSURLAuthenticationChallenge, completionHandler: (NSURLSessionAuthChallengeDisposition, NSURLCredential?) -> Unit) {
        completionHandler(NSURLSessionAuthChallengeCancelAuthenticationChallenge, null)
    }

    // ── UI: nothing the page asks for is granted ────────────────────────────

    override fun webView(webView: WKWebView, createWebViewWithConfiguration: WKWebViewConfiguration, forNavigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures): WKWebView? = null

    override fun webView(webView: WKWebView, runJavaScriptAlertPanelWithMessage: String, initiatedByFrame: WKFrameInfo, completionHandler: () -> Unit) = completionHandler()

    override fun webView(webView: WKWebView, runJavaScriptConfirmPanelWithMessage: String, initiatedByFrame: WKFrameInfo, completionHandler: (Boolean) -> Unit) = completionHandler(false)

    override fun webView(webView: WKWebView, runJavaScriptTextInputPanelWithPrompt: String, defaultText: String?, initiatedByFrame: WKFrameInfo, completionHandler: (String?) -> Unit) = completionHandler(null)

    /** Camera and microphone: the APP holds those permissions (attachments, dictation); an artifact must never ride on them. */
    override fun webView(webView: WKWebView, requestMediaCapturePermissionForOrigin: WKSecurityOrigin, initiatedByFrame: WKFrameInfo, type: WKMediaCaptureType, decisionHandler: (WKPermissionDecision) -> Unit) =
        decisionHandler(WKPermissionDecision.WKPermissionDecisionDeny)

    override fun webView(webView: WKWebView, requestDeviceOrientationAndMotionPermissionForOrigin: WKSecurityOrigin, initiatedByFrame: WKFrameInfo, decisionHandler: (WKPermissionDecision) -> Unit) =
        decisionHandler(WKPermissionDecision.WKPermissionDecisionDeny)

    private fun after(ms: Long, block: () -> Unit) {
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, ms * 1_000_000L), dispatch_get_main_queue()) { if (!disposed) block() }
    }
}

/** Strong references to every live host (see [ArtifactWebHost]). Top level: an ObjC subclass cannot hold fields in a companion. */
private val live = mutableSetOf<ArtifactWebHost>()
private const val GESTURE_WINDOW_MS = 2000L
private val MEASURE_AT = listOf(200L, 700L, 1600L, 3200L)
/** Debug builds only: what the gate saw (the simulator run reads it with `log show`). Never prints page content. */
@OptIn(kotlin.experimental.ExperimentalNativeApi::class)
private fun log(line: String) { if (kotlin.native.Platform.isDebugBinary) platform.Foundation.NSLog("ERIArtifact: " + line.replace("%", "%%")) }
private fun nowMs(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()

/** Notes when a finger is on the card (it never takes the touch: `cancelsTouchesInView = false`, simultaneous recognition). */
@OptIn(BetaInteropApi::class)
private class TouchSpy(private val onTouch: () -> Unit) : NSObject(), UIGestureRecognizerDelegateProtocol {
    @ObjCAction
    fun touched(g: UIGestureRecognizer) {
        if (g.state == UIGestureRecognizerStateBegan) onTouch()
    }

    override fun gestureRecognizer(gestureRecognizer: UIGestureRecognizer, shouldRecognizeSimultaneouslyWithGestureRecognizer: UIGestureRecognizer): Boolean = true
}
