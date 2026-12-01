// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.artifacts.ArtifactWebViewPolicy
import io.github.enricof64.eri.chat.artifacts.ArtifactWebViewPolicy.Flag
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The preview WebView's lock-down (SPEC §18.3): if someone loosens a switch, this test says so. */
class ArtifactWebViewPolicyTest {

    @Test fun everyFlagHasAnExplicitValue() {
        assertEquals(Flag.entries.toSet(), ArtifactWebViewPolicy.FLAGS.keys)
    }

    @Test fun onlyJavaScriptIsOn() {
        val f = ArtifactWebViewPolicy.FLAGS
        assertEquals(true, f[Flag.JAVASCRIPT])
        for (off in listOf(
            Flag.FILE_ACCESS, Flag.CONTENT_ACCESS, Flag.FILE_URL_FILE_ACCESS, Flag.FILE_URL_UNIVERSAL_ACCESS,
            Flag.DOM_STORAGE, Flag.DATABASE, Flag.GEOLOCATION, Flag.MULTIPLE_WINDOWS, Flag.JS_OPENS_WINDOWS,
            Flag.ACCEPT_COOKIES, Flag.ACCEPT_THIRD_PARTY_COOKIES,
        )) assertEquals(false, f[off], "$off must be off")
    }

    @Test fun protectionsAreOn() {
        val f = ArtifactWebViewPolicy.FLAGS
        for (on in listOf(Flag.MEDIA_NEEDS_USER_GESTURE, Flag.SAFE_BROWSING, Flag.BLOCK_NETWORK_LOADS, Flag.BLOCK_NETWORK_IMAGES)) {
            assertEquals(true, f[on], "$on must be on")
        }
    }

    @Test fun everyRequestThatCouldLeaveIsBlockedAndEveryNavigation() {
        val remote = listOf(
            null, "", "data", "https://artifact.invalid/", "https://artifact.invalid/x.js", "https://example.com/leak?d=secret",
            "http://192.0.2.1/", "HTTPS://EXAMPLE.COM/", "wss://example.com/s", "file:///data/data/x", "content://io.example/files/a",
            "javascript:alert(1)", "intent://scan#Intent;end", "about:blank", "https://example.com/?u=data:x",
        )
        for (u in remote) assertFalse(ArtifactWebViewPolicy.isAllowedRequest(u), "request $u")
        // the document itself arrives as a data: main-frame request; inline images are data:/blob:
        val local = listOf("data:text/html;charset=utf-8;base64,PHA+eDwvcD4=", "DATA:image/svg+xml;base64,AA==", "blob:https://artifact.invalid/1-2")
        for (u in local) assertTrue(ArtifactWebViewPolicy.isAllowedRequest(u), "local $u")
        for (u in remote + local) assertFalse(ArtifactWebViewPolicy.isAllowedNavigation(u), "navigation $u")
        assertEquals(403, ArtifactWebViewPolicy.BLOCKED_STATUS)
    }

    @Test fun noBridgeNoPermissionsNoDialogs() {
        assertTrue(ArtifactWebViewPolicy.JS_INTERFACES.isEmpty())
        assertTrue(ArtifactWebViewPolicy.grantedPermissions(listOf("android.webkit.resource.VIDEO_CAPTURE", "android.webkit.resource.AUDIO_CAPTURE")).isEmpty())
        assertFalse(ArtifactWebViewPolicy.ALLOW_FILE_CHOOSER)
        assertFalse(ArtifactWebViewPolicy.ALLOW_JS_DIALOGS)
        assertFalse(ArtifactWebViewPolicy.ALLOW_GEOLOCATION)
    }

    @Test fun opaqueBaseUrlIsUnresolvable() {
        // RFC 2606: `.invalid` never resolves, so even a missed request could not reach a host.
        assertTrue(ArtifactWebViewPolicy.BASE_URL.startsWith("https://"))
        assertTrue(ArtifactWebViewPolicy.BASE_URL.removePrefix("https://").substringBefore('/').endsWith(".invalid"))
    }
}
