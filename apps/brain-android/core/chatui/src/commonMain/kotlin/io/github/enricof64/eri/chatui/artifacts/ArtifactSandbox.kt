// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.artifacts

/**
 * The whole security configuration of the artifact preview on iOS (SPEC §18.3), in one place and without any iOS type
 * so a unit test can assert it. It mirrors Android's `ArtifactWebViewPolicy`, switch by switch, and adds what only
 * WKWebView needs (link preview, data detectors, an isolated JavaScript world for the app's own calls).
 *
 * Artifacts are untrusted model output (an `html` artifact runs the model's own script). The server already locks the
 * document down (CSP `default-src 'none'`, `connect-src 'none'`, repeated as `<meta>`). The app adds its own layers,
 * so a bug on one side does not open the other:
 *
 * - the document is fetched by the app's HTTP client with the profile token in the Authorization header and handed
 *   over as a string: the token never goes into a URL, a cookie or the web view;
 * - it is loaded with `loadHTMLString` at an opaque, unresolvable origin ([BASE_URL]; `.invalid` is reserved by
 *   RFC 2606), in a NON-persistent website data store created for that one web view: no cookies, no storage that
 *   outlives the preview, nothing shared with another artifact or with the app;
 * - a content rule list ([CONTENT_RULES]) blocks every load that could leave the device (everything but `data:` and
 *   `blob:`); it is compiled BEFORE the document is loaded and, if it cannot be compiled, the page is not shown;
 * - the navigation delegate lets exactly ONE main-frame navigation through (the document itself, [NavigationGate])
 *   and cancels every later one: links, `location = …`, forms, redirects. A cancelled URL is only ever READ, and only
 *   by [ArtifactCardChannel] for a `ui` card;
 * - no script message handler (no JavaScript bridge), no popups, no JS dialogs, no camera/microphone/orientation
 *   permission (the app itself holds the camera and microphone permission for attachments and dictation, so this
 *   denial is what keeps an artifact from using it), no file access, no custom URL scheme handler.
 *
 * Links: all navigation is refused. Android does the same and the server renders Markdown links inert, so an
 * allow-list of «open in Safari» hosts would be dead code, and for an `html` artifact it would be a way to put data in
 * a URL. There is no allow-list on purpose.
 *
 * Known limit (same as Android): WebRTC cannot be switched off in a web view, so a hostile `html` artifact could try
 * to leak what it contains (its own content, nothing of the app's) through a STUN request. `map` artifacts (§102) get
 * no tiles on iOS: they need a request interceptor, which WKWebView only offers for custom schemes.
 */
object ArtifactSandbox {

    /** Opaque origin of the document; never resolvable, never contacted. */
    const val BASE_URL = "https://artifact.invalid/"
    const val ENCODING = "utf-8"

    /** Every web view switch the viewer sets, each mapped 1:1 in the iOS host (`IosArtifactWebView.kt`). */
    enum class Flag {
        /** `WKWebpagePreferences.allowsContentJavaScript`. */
        JAVASCRIPT,
        /** A persistent `WKWebsiteDataStore` (cookies, local storage, caches that survive). */
        PERSISTENT_DATA_STORE,
        /** `allowsLinkPreview`: a long press would load the link. */
        LINK_PREVIEW,
        /** Phone numbers, addresses, dates turned into links. */
        DATA_DETECTORS,
        /** `javaScriptCanOpenWindowsAutomatically`. */
        JS_OPENS_WINDOWS,
        /** Media starts only on a tap (`mediaTypesRequiringUserActionForPlayback = all`). */
        MEDIA_NEEDS_USER_ACTION,
        /** `allowsAirPlayForMediaPlayback`. */
        AIRPLAY,
        /** `allowsPictureInPictureMediaPlayback`. */
        PICTURE_IN_PICTURE,
        /** `allowsBackForwardNavigationGestures`. */
        BACK_FORWARD_GESTURES,
        /** `loadFileURL`, `allowFileAccessFromFileURLs`. */
        FILE_ACCESS,
        /** `isInspectable` (Safari Web Inspector). */
        INSPECTABLE,
        /** A script message handler: a JavaScript bridge to the app. */
        JS_BRIDGE,
        /** `WKURLSchemeHandler`: a custom URL scheme. */
        CUSTOM_URL_SCHEME,
        /** The app's own `evaluateJavaScript` runs in an isolated `WKContentWorld`, not the page's. */
        APP_CALLS_IN_OWN_WORLD,
    }

    /** JavaScript is the only capability on: charts, diagrams and `html` artifacts need it. */
    val FLAGS: Map<Flag, Boolean> = mapOf(
        Flag.JAVASCRIPT to true,
        Flag.PERSISTENT_DATA_STORE to false,
        Flag.LINK_PREVIEW to false,
        Flag.DATA_DETECTORS to false,
        Flag.JS_OPENS_WINDOWS to false,
        Flag.MEDIA_NEEDS_USER_ACTION to true,
        Flag.AIRPLAY to false,
        Flag.PICTURE_IN_PICTURE to false,
        Flag.BACK_FORWARD_GESTURES to false,
        Flag.FILE_ACCESS to false,
        Flag.INSPECTABLE to false,
        Flag.JS_BRIDGE to false,
        Flag.CUSTOM_URL_SCHEME to false,
        Flag.APP_CALLS_IN_OWN_WORLD to true,
    )

    /** Names of script message handlers added to the page: none, ever. */
    val SCRIPT_MESSAGE_HANDLERS: List<String> = emptyList()

    /** Schemes that never leave the web view: the document itself and inline images. */
    val LOCAL_SCHEMES: Set<String> = setOf("data", "blob")

    /**
     * The content rule list (WebKit content-blocker JSON): block every load, then let `data:` and `blob:` through
     * (inline images, the viewer's own blobs). Nothing with a host passes, whatever the scheme: https, http, ws, wss,
     * ftp… The document itself needs no exception: `loadHTMLString` does not fetch it.
     */
    val CONTENT_RULES: String = """
        [
          {"trigger":{"url-filter":".*"},"action":{"type":"block"}},
          {"trigger":{"url-filter":"^data:"},"action":{"type":"ignore-previous-rules"}},
          {"trigger":{"url-filter":"^blob:"},"action":{"type":"ignore-previous-rules"}}
        ]
    """.trimIndent()

    /** Identifier the compiled rule list is stored under. */
    const val RULE_LIST_ID = "eri.artifact.sandbox.v1"

    /** Requests the page may make: only local `data:`/`blob:` ones. Anything with a host is blocked. */
    fun isAllowedRequest(url: String?): Boolean {
        val u = url?.trim() ?: return false
        if (!u.contains(':')) return false
        return u.substringBefore(':').lowercase() in LOCAL_SCHEMES
    }

    /** Navigations the page may make (links, `location = …`, forms): none. The one document load is [NavigationGate]'s. */
    @Suppress("UNUSED_PARAMETER", "FunctionOnlyReturningConstant")
    fun isAllowedNavigation(url: String?): Boolean = false

    /** Media capture (camera, microphone) the page may be given: never. */
    const val ALLOW_MEDIA_CAPTURE = false

    /** Device orientation / motion access: never. */
    const val ALLOW_MOTION = false

    /** JS `alert`/`confirm`/`prompt`: answered «cancel» without showing anything. */
    const val ALLOW_JS_DIALOGS = false

    /** `window.open` / target=_blank: no new web view is ever created. */
    const val ALLOW_NEW_WINDOWS = false

    /** File chooser (`<input type=file>`): never opened. */
    const val ALLOW_FILE_CHOOSER = false

    /** Each of the page's forbidden abilities, as the probe fixture checks them (`ArtifactFixtures.PROBE`). */
    val PROBED_ABILITIES: List<String> = listOf(
        "fetch", "xhr", "image", "websocket", "navigate", "window.open", "iframe", "form", "camera", "microphone",
    )
}

/**
 * Decides every main-frame/sub-frame navigation of ONE web view. The first main-frame navigation to [ArtifactSandbox.BASE_URL]
 * is the document being loaded (`loadHTMLString` goes through the navigation delegate too): allowed once. Everything
 * after is refused, so a script cannot replace its own document or take the view somewhere else. Sub-frames
 * (`<iframe>`) may only use local schemes.
 *
 * Delegates are held WEAKLY by WKWebView: the host keeps this and its delegate alive for the view's lifetime, or a
 * collected delegate would let every navigation through (the default is «allow»).
 */
class NavigationGate(private val baseUrl: String = ArtifactSandbox.BASE_URL) {
    private var documentLoaded = false

    /** True while the one allowed document load has not happened yet. */
    val awaitingDocument: Boolean get() = !documentLoaded

    fun allow(url: String?, mainFrame: Boolean): Boolean {
        if (mainFrame) {
            if (!documentLoaded && url == baseUrl) {
                documentLoaded = true
                return true
            }
            return false
        }
        return ArtifactSandbox.isAllowedRequest(url) || url == "about:blank" || url == "about:srcdoc"
    }
}
