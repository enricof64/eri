// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.MessageMenuEntry
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.forwardTargets
import io.github.enricof64.eri.messaggi.domain.messageActionText
import io.github.enricof64.eri.messaggi.domain.messageMenuEntries
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class MessageActionsTest {
    private fun msg(body: String, type: String = "m.text", fromPhone: Boolean = false, mine: Boolean = false, replyTo: String? = null) =
        ChatMessage("\$e", "!r:x", "@a:x", "A", body, 1L, mine = mine, msgtype = type, fromPhone = fromPhone, replyToEventId = replyTo)

    @Test fun receivedSmsWithNoPermissionsStillGetsCopyForwardShare() {
        val entries = messageMenuEntries(msg("ciao", fromPhone = true), canReact = false, canReply = false, canEdit = false, forwardAvailable = true)
        assertEquals(listOf(MessageMenuEntry.COPY, MessageMenuEntry.FORWARD, MessageMenuEntry.SHARE), entries)
    }

    @Test fun existingEntriesKeptAndOrdered() {
        val entries = messageMenuEntries(msg("x", mine = true), canReact = true, canReply = true, canEdit = true, forwardAvailable = true)
        assertEquals(
            listOf(MessageMenuEntry.REACT, MessageMenuEntry.REPLY, MessageMenuEntry.COPY, MessageMenuEntry.FORWARD, MessageMenuEntry.SHARE, MessageMenuEntry.EDIT),
            entries,
        )
    }

    @Test fun forwardHiddenWithoutTargets() {
        val entries = messageMenuEntries(msg("x"), false, false, false, forwardAvailable = false)
        assertEquals(listOf(MessageMenuEntry.COPY, MessageMenuEntry.SHARE), entries)
    }

    @Test fun mediaOnlyHasNoTextEntries() {
        for (t in listOf("m.image", "m.video", "m.audio", "m.file", "m.location")) {
            assertNull(messageActionText(msg("IMG_001.jpg", type = t)))
            assertEquals(emptyList(), messageMenuEntries(msg("IMG_001.jpg", type = t), false, false, false, true))
        }
    }

    @Test fun mediaStillKeepsReactAndReply() {
        val entries = messageMenuEntries(msg("f.pdf", type = "m.file"), canReact = true, canReply = true, canEdit = false, forwardAvailable = true)
        assertEquals(listOf(MessageMenuEntry.REACT, MessageMenuEntry.REPLY), entries)
    }

    @Test fun blankTextHasNoActions() {
        assertNull(messageActionText(msg("   ")))
    }

    @Test fun replyMessageCopiesOnlyItsOwnBodyNotTheQuote() {
        // The quote is a separate ReplyQuote; body is what the person typed.
        assertEquals("sì, arrivo", messageActionText(msg("sì, arrivo", replyTo = "\$orig")))
    }

    @Test fun formattedTextIsCopiedAsPlainBody() {
        assertEquals("**bold** line\nsecond", messageActionText(msg("**bold** line\nsecond")))
    }

    @Test fun forwardTargetsSkipArchivedAndFilterByName() {
        val rooms = listOf(
            ChatRoom("!1", "Chiara", RoomSource.WHATSAPP),
            ChatRoom("!2", "Chiara vecchia", RoomSource.WHATSAPP, archived = true),
            ChatRoom("!3", "Mamma", RoomSource.SMS_RCS),
        )
        assertEquals(listOf("!1", "!3"), forwardTargets(rooms, "").map { it.roomId })
        assertEquals(listOf("!1"), forwardTargets(rooms, " chia ").map { it.roomId })
    }
}
