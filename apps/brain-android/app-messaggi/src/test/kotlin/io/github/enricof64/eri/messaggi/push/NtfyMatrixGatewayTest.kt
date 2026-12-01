// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class NtfyMatrixGatewayTest {
    @Test fun derivesTheNotifyUrlFromAPlainEndpoint() {
        assertEquals(
            "https://example.org/_matrix/push/v1/notify",
            NtfyMatrixGateway.from("https://example.org/up-abc123"),
        )
    }

    @Test fun keepsAnExplicitPort() {
        assertEquals(
            "http://example.org:8080/_matrix/push/v1/notify",
            NtfyMatrixGateway.from("http://example.org:8080/up-abc123"),
        )
    }

    @Test fun ignoresTheQueryString() {
        assertEquals(
            "https://example.org/_matrix/push/v1/notify",
            NtfyMatrixGateway.from("https://example.org/up-abc123?up=1&poll_request=1"),
        )
    }

    @Test fun rejectsANonHttpScheme() {
        assertNull(NtfyMatrixGateway.from("fcm://token"))
    }

    @Test fun rejectsUnreadableInput() {
        assertNull(NtfyMatrixGateway.from("not a url"))
        assertNull(NtfyMatrixGateway.from(""))
    }
}
