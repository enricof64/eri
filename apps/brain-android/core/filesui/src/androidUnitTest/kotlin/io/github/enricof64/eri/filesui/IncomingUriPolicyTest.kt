// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** What the share sheet may hand to ERI Files: content streams of other apps only (pure, JVM). */
class IncomingUriPolicyTest {
    private val own = "io.github.enricof64.eri.files"

    @Test fun contentStreamsOfOtherAppsAreAccepted() {
        assertTrue(IncomingUriPolicy.accepts("content", "com.android.providers.media.documents", own))
        assertTrue(IncomingUriPolicy.accepts("CONTENT", "com.example.mail.attachments", own))
        // a name that merely starts like ours is another app
        assertTrue(IncomingUriPolicy.accepts("content", "io.github.enricof64.eri.filesx", own))
    }

    @Test fun fileUrisAndOtherSchemesAreRefused() {
        assertFalse(IncomingUriPolicy.accepts("file", "", own))
        assertFalse(IncomingUriPolicy.accepts("file", null, own))
        assertFalse(IncomingUriPolicy.accepts("http", "example.test", own))
        assertFalse(IncomingUriPolicy.accepts("android.resource", own, own))
        assertFalse(IncomingUriPolicy.accepts(null, "com.example", own))
    }

    @Test fun ourOwnProviderAndAnEmptyAuthorityAreRefused() {
        assertFalse(IncomingUriPolicy.accepts("content", own, own))
        assertFalse(IncomingUriPolicy.accepts("content", "$own.fileprovider", own))
        assertFalse(IncomingUriPolicy.accepts("content", "IO.GITHUB.ENRICOF64.ERI.FILES.fileprovider", own))
        assertFalse(IncomingUriPolicy.accepts("content", "", own))
        assertFalse(IncomingUriPolicy.accepts("content", null, own))
    }
}
