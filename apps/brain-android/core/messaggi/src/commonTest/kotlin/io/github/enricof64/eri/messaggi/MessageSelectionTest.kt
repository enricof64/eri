// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.MessageMenuEntry
import io.github.enricof64.eri.messaggi.domain.canSelectMessage
import io.github.enricof64.eri.messaggi.domain.messageMenuEntries
import io.github.enricof64.eri.messaggi.domain.selectedInOrder
import io.github.enricof64.eri.messaggi.domain.selectionCanDelete
import io.github.enricof64.eri.messaggi.domain.selectionText
import io.github.enricof64.eri.messaggi.domain.toggleSelection
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MessageSelectionTest {
    private fun msg(id: String, body: String, sender: String = "@a:x", name: String = "Anna", mine: Boolean = false, t: Long = 1L, type: String = "m.text", fromPhone: Boolean = false) =
        ChatMessage(id, "!r:x", sender, name, body, t, mine = mine, msgtype = type, fromPhone = fromPhone)

    private val fmt = { ms: Long -> "t$ms" }

    @Test fun toggleAddsAndRemoves() {
        assertEquals(listOf("a"), toggleSelection(emptyList(), "a"))
        assertEquals(listOf("a", "b"), toggleSelection(listOf("a"), "b"))
        assertEquals(listOf("b"), toggleSelection(listOf("a", "b"), "a"))
    }

    @Test fun selectedComeBackInChatOrderNotTapOrder() {
        val all = listOf(msg("1", "x"), msg("2", "y"), msg("3", "z"))
        assertEquals(listOf("1", "3"), selectedInOrder(all, listOf("3", "1")).map { it.eventId })
    }

    @Test fun oneSenderCopiesPlainLines() {
        val sel = listOf(msg("1", "ciao"), msg("2", "come va"))
        assertEquals("ciao\ncome va", selectionText(sel, "Me", fmt))
    }

    @Test fun severalPeopleGetNameAndTime() {
        val sel = listOf(msg("1", "ciao", t = 10), msg("2", "ehi", sender = "@me:x", name = "Io", mine = true, t = 20), msg("3", "ok", sender = "@b:x", name = "Bea", t = 30))
        assertEquals("Anna, t10: ciao\nMe, t20: ehi\nBea, t30: ok", selectionText(sel, "Me", fmt))
    }

    @Test fun mediaOnlyHasNoText() {
        assertNull(selectionText(listOf(msg("1", "IMG.jpg", type = "m.image")), "Me", fmt))
        assertEquals("solo testo", selectionText(listOf(msg("1", "IMG.jpg", type = "m.image"), msg("2", "solo testo")), "Me", fmt))
    }

    @Test fun noticesCannotBeSelected() {
        assertFalse(canSelectMessage(msg("1", "bridge says", type = "m.notice")))
        assertTrue(canSelectMessage(msg("1", "hi")))
    }

    @Test fun deleteNeedsChatSupportAndOnlyOwnRealMessages() {
        val own = msg("1", "a", sender = "@me:x", mine = true)
        val other = msg("2", "b")
        val phone = msg("3", "c", sender = "@me:x", mine = true, fromPhone = true)
        val pending = msg("local-sms-9", "d", sender = "@me:x", mine = true)
        assertTrue(selectionCanDelete(listOf(own), "@me:x", true, "local-sms-"))
        assertFalse(selectionCanDelete(listOf(own), "@me:x", false, "local-sms-"))
        assertFalse(selectionCanDelete(listOf(own, other), "@me:x", true, "local-sms-"))
        assertFalse(selectionCanDelete(listOf(phone), "@me:x", true, "local-sms-"))
        assertFalse(selectionCanDelete(listOf(pending), "@me:x", true, "local-sms-"))
        assertFalse(selectionCanDelete(listOf(own), null, true, "local-sms-"))
        assertFalse(selectionCanDelete(emptyList(), "@me:x", true, "local-sms-"))
    }

    @Test fun selectRowIsOptInAndLast() {
        assertEquals(emptyList(), messageMenuEntries(msg("1", "IMG", type = "m.image"), false, false, false, false))
        assertEquals(listOf(MessageMenuEntry.SELECT), messageMenuEntries(msg("1", "IMG", type = "m.image"), false, false, false, false, canSelect = true))
        assertEquals(MessageMenuEntry.SELECT, messageMenuEntries(msg("1", "hi"), false, false, true, true, canSelect = true).last())
    }
}
