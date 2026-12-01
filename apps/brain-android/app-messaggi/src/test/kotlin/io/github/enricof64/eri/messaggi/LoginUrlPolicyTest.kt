// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.LoginUrlPolicy
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Which pages the bridge sign-in WebViews may show (audit 2026-11-29). Invented hosts for the negative cases. */
class LoginUrlPolicyTest {
    private val ig = LoginUrlPolicy.INSTAGRAM

    @Test fun instagramAndFacebookHostsAreAccepted() {
        for (u in listOf("https://www.instagram.com/accounts/login/", "https://instagram.com/", "https://m.instagram.com/x?y=1",
            "https://accounts.instagram.com/", "https://www.facebook.com/login.php", "https://INSTAGRAM.com:443/"))
            assertTrue(LoginUrlPolicy.allows(u, ig), u)
    }

    @Test fun anythingElseIsRefused() {
        for (u in listOf("http://www.instagram.com/", "https://evil.example/", "https://instagram.com.evil.example/",
            "https://evilinstagram.com/", "https://user@www.instagram.com/", "https://www.instagram.com@evil.example/",
            "https://www.instagram.com:8443/", "javascript:alert(1)", "file:///etc/hosts", "https:///x", "", "https://www.instagram.com\\@evil.example"))
            assertFalse(LoginUrlPolicy.allows(u, ig), u)
        assertFalse(LoginUrlPolicy.allows(null, ig))
    }

    @Test fun googleOnlyAcceptsItsOwnAccountPages() {
        assertTrue(LoginUrlPolicy.allows("https://accounts.google.com/signin", LoginUrlPolicy.GOOGLE))
        assertTrue(LoginUrlPolicy.allows("https://messages.google.com/web/authentication", LoginUrlPolicy.GOOGLE))
        assertFalse(LoginUrlPolicy.allows("https://google.com.evil.example/", LoginUrlPolicy.GOOGLE))
        assertFalse(LoginUrlPolicy.allows("https://www.instagram.com/", LoginUrlPolicy.GOOGLE))
    }

    @Test fun theHostIsParsedWithoutAnyAndroidClass() {
        assertEquals("www.instagram.com", LoginUrlPolicy.httpsHost("https://www.instagram.com/a"))
        assertNull(LoginUrlPolicy.httpsHost("ftp://x"))
    }
}
