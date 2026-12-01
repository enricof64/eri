// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.isBridgeDisconnected
import io.github.enricof64.eri.shared.model.BridgeStatus
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The banner shows ONLY for a confirmed `disconnected`: a false alarm would train the owner to ignore it. */
class BridgeBannerTest {
    @Test fun onlyAConfirmedDisconnectedRaisesTheBanner() {
        assertTrue(isBridgeDisconnected(BridgeStatus(status = "disconnected", canRelink = true)))
        assertFalse(isBridgeDisconnected(BridgeStatus(status = "connected")))
        assertFalse(isBridgeDisconnected(BridgeStatus(status = "unknown")))
        assertFalse(isBridgeDisconnected(null))
    }

    @Test fun anUnrecognisedFutureStatusIsNotAnAlarm() {
        assertFalse(isBridgeDisconnected(BridgeStatus(status = "something-new")))
    }

    @Test fun decodesTheServerShapeAndToleratesMissingFields() {
        val json = kotlinx.serialization.json.Json { ignoreUnknownKeys = true }
        val s = json.decodeFromString(BridgeStatus.serializer(), """{"status":"disconnected","reason":"gm-not-logged-in-can-reauth","can_relink":true,"extra":1}""")
        assertEquals("disconnected", s.status)
        assertTrue(s.canRelink)
        assertEquals("unknown", json.decodeFromString(BridgeStatus.serializer(), "{}").status)
    }
}
