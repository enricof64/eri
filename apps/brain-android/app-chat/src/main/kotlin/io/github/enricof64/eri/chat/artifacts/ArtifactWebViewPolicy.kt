// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.artifacts

import io.github.enricof64.eri.chatui.artifacts.ArtifactSandbox

/**
 * The whole security configuration of the artifact preview WebView, in one
 * place and without Android types so that unit tests can assert it (SPEC §18.3).
 *
 * Artifacts are untrusted model output (an `html` artifact runs the model's own
 * script). The server already locks the document down (CSP `default-src 'none'`,
 * `connect-src 'none'`, repeated as `<meta>` because `loadDataWithBaseURL` has no
 * headers). The app adds its own layers, so that a policy bug on one side does
 * not open the other:
 *
 * - the document is fetched by the app's HTTP client with the profile token in
 *   the Authorization header and handed over as a string: the token never goes
 *   into a URL, a cookie or the WebView;
 * - it is loaded at an opaque, unresolvable origin ([BASE_URL], `.invalid` is
 *   reserved by RFC 2606), with no storage, no cookies, no file/content access;
 * - every request that could leave the device (any scheme but `data:`/`blob:`)
 *   is answered locally with an empty [BLOCKED_STATUS] and network loads are
 *   blocked as well; EVERY navigation is refused. `data:`/`blob:` must pass:
 *   `loadDataWithBaseURL` delivers the document itself as a `data:` main-frame
 *   request through `shouldInterceptRequest` (measured on API 35: blocking it
 *   gives "Webpage not available", ERR_HTTP_RESPONSE_CODE_FAILURE), and they
 *   only carry bytes the page already has — nothing can be sent with them;
 * - no JavaScript bridge, no popups, no permission or file-chooser grants, no
 *   JS dialogs; a crash of the renderer is contained (the preview is dropped,
 *   the app keeps running).
 *
 * Separate process: NOT used, on purpose. The viewer lives inside the chat
 * window (a side pane next to the conversation on unfolded/wide screens), and
 * an `android:process=":artifact"` Activity cannot be a pane of another
 * process's window. What a separate process would add is limited here: since
 * Android 8 the WebView renderer already runs in its own isolated, sandboxed
 * process (minSdk is 31), and the only state shared with the app's process is
 * the WebView data directory, which this app does not use for anything else —
 * its HTTP goes through OkHttp, so there are no WebView cookies or credentials
 * to read, and storage is off here anyway.
 *
 * Known limit: Chromium does not let an embedder disable WebRTC, and CSP does
 * not cover it, so a hostile `html` artifact could still try to leak what it
 * contains (its own content, nothing of the app's) through a STUN request.
 *
 * What both viewers share (the opaque origin, the encoding, which requests may
 * pass, that no navigation does, no JS dialogs, no file chooser) is NOT said
 * twice: it is read from the shared [ArtifactSandbox] (`:core:chatui`, the iOS
 * contract), so a change there changes both. Only the WebView's own switches
 * ([Flag], the 403 answer, permissions, geolocation) are written here.
 */
object ArtifactWebViewPolicy {

    /** Opaque origin of the document; never resolvable, never contacted. */
    const val BASE_URL = ArtifactSandbox.BASE_URL
    const val MIME = "text/html"
    const val ENCODING = ArtifactSandbox.ENCODING

    /** Status of the local answer to every request the document makes. */
    const val BLOCKED_STATUS = 403
    const val BLOCKED_REASON = "Forbidden"
    const val BLOCKED_MIME = "text/plain"

    /** Every WebView switch the viewer sets, each one mapped 1:1 in `ArtifactWebView.kt`. */
    enum class Flag {
        JAVASCRIPT,
        FILE_ACCESS,
        CONTENT_ACCESS,
        FILE_URL_FILE_ACCESS,
        FILE_URL_UNIVERSAL_ACCESS,
        DOM_STORAGE,
        DATABASE,
        GEOLOCATION,
        MULTIPLE_WINDOWS,
        JS_OPENS_WINDOWS,
        MEDIA_NEEDS_USER_GESTURE,
        SAFE_BROWSING,
        BLOCK_NETWORK_LOADS,
        BLOCK_NETWORK_IMAGES,
        ACCEPT_COOKIES,
        ACCEPT_THIRD_PARTY_COOKIES,
    }

    /** JavaScript is the only capability on: charts, diagrams and `html` artifacts need it. */
    val FLAGS: Map<Flag, Boolean> = mapOf(
        Flag.JAVASCRIPT to true,
        Flag.FILE_ACCESS to false,
        Flag.CONTENT_ACCESS to false,
        Flag.FILE_URL_FILE_ACCESS to false,
        Flag.FILE_URL_UNIVERSAL_ACCESS to false,
        Flag.DOM_STORAGE to false,
        Flag.DATABASE to false,
        Flag.GEOLOCATION to false,
        Flag.MULTIPLE_WINDOWS to false,
        Flag.JS_OPENS_WINDOWS to false,
        Flag.MEDIA_NEEDS_USER_GESTURE to true,
        Flag.SAFE_BROWSING to true,
        Flag.BLOCK_NETWORK_LOADS to true,
        Flag.BLOCK_NETWORK_IMAGES to true,
        Flag.ACCEPT_COOKIES to false,
        Flag.ACCEPT_THIRD_PARTY_COOKIES to false,
    )

    /** Names of JavaScript interfaces exposed to the page: none, ever. */
    val JS_INTERFACES: List<String> = emptyList()

    /** Navigations the page may make (links, `location = …`, forms): none. */
    fun isAllowedNavigation(url: String?): Boolean = ArtifactSandbox.isAllowedNavigation(url)

    /** Schemes that never leave the WebView: the document itself and inline images. */
    val LOCAL_SCHEMES: Set<String> = ArtifactSandbox.LOCAL_SCHEMES

    /**
     * Requests the page may make: only local `data:`/`blob:` ones (the document is
     * fully inline). Anything with a host — https, http, ws, file, content,
     * intent… — is answered with an empty 403.
     */
    fun isAllowedRequest(url: String?): Boolean = ArtifactSandbox.isAllowedRequest(url)

    /** Permissions (camera, microphone, MIDI, protected media…) granted on request: none. */
    @Suppress("UNUSED_PARAMETER")
    fun grantedPermissions(requested: List<String>): List<String> = emptyList()

    /** File chooser (`<input type=file>`): never opened. */
    const val ALLOW_FILE_CHOOSER = ArtifactSandbox.ALLOW_FILE_CHOOSER

    /** JS `alert`/`confirm`/`prompt`: answered "cancel" without showing anything. */
    const val ALLOW_JS_DIALOGS = ArtifactSandbox.ALLOW_JS_DIALOGS

    /** Geolocation prompt: denied, not remembered. */
    const val ALLOW_GEOLOCATION = false
}
