// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.family

import io.github.enricof64.eri.shared.nav.ChatLink
import kotlin.test.Test
import kotlin.test.assertEquals

class ChatHandoffTest {
    @Test fun downloadPageIsTheChatReleases() {
        assertEquals(ChatLink.DOWNLOAD_URL, ChatHandoff.downloadPage())
        assertEquals("https://github.com/enricof64/eri/releases?q=chat-v", ChatHandoff.downloadPage())
    }
}
