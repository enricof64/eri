// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.family

import kotlin.test.Test
import kotlin.test.assertEquals

class ChatHandoffTest {
    @Test fun downloadPageIsUnderTheServer() {
        assertEquals("https://brain.example/app/eri-chat/", ChatHandoff.downloadPage(" https://brain.example/ "))
        assertEquals("https://brain.example/app/eri-chat/", ChatHandoff.downloadPage("https://brain.example"))
    }
}
