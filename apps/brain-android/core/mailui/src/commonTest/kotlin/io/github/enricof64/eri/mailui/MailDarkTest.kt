// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.mail.MailAddress
import io.github.enricof64.eri.mail.SwipeAction
import io.github.enricof64.eri.mail.ThreadMessage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class MailDarkTest {
    @Test fun defaultFollowsTheThemeAndTheSwitchFlipsIt() {
        assertTrue(MailDark.useDark(themeDark = true, viewOriginal = false))
        assertFalse(MailDark.useDark(themeDark = true, viewOriginal = true))
        assertFalse(MailDark.useDark(themeDark = false, viewOriginal = false))
        assertFalse(MailDark.useDark(themeDark = false, viewOriginal = true))
        assertTrue(MailDark.canSwitch(true)); assertFalse(MailDark.canSwitch(false))
    }

    @Test fun lightLeavesTheHtmlUntouched() {
        val html = "<html><head></head><body>Hello Nova</body></html>"
        assertEquals(html, MailDark.apply(html, dark = false))
    }

    @Test fun darkInjectsOneStyleAtTheStartOfTheHead() {
        val out = MailDark.apply("<html><HEAD lang=\"en\"><title>x</title></HEAD><body>Hi Luna</body></html>", dark = true)
        assertTrue(out.contains("<HEAD lang=\"en\"><style data-eri=\"dark\">"))
        assertTrue(out.contains("filter:invert(1) hue-rotate(180deg)"))
        assertTrue(out.contains("<body>Hi Luna</body>"))
        assertEquals(1, Regex("data-eri=\"dark\"").findAll(out).count())
        assertEquals(out, MailDark.apply(out, dark = true))
    }

    @Test fun darkWithoutAHeadPrependsTheStyle() {
        val out = MailDark.apply("<p>Plain</p>", dark = true)
        assertTrue(out.startsWith("<style data-eri=\"dark\">"))
        assertTrue(out.endsWith("<p>Plain</p>"))
        assertFalse(out.contains("<script", ignoreCase = true))
    }

    @Test fun swipeTalkBackActionsAlwaysCoverArchiveAndTrash() {
        assertEquals(listOf(SwipeAction.ARCHIVE, SwipeAction.TRASH), MailPolish.a11yActions(false, SwipeAction.ARCHIVE, SwipeAction.TRASH, writable = true))
        assertEquals(listOf(SwipeAction.STAR, SwipeAction.SNOOZE, SwipeAction.ARCHIVE, SwipeAction.TRASH), MailPolish.a11yActions(false, SwipeAction.STAR, SwipeAction.SNOOZE, true))
        assertEquals(listOf(SwipeAction.ARCHIVE, SwipeAction.TRASH), MailPolish.a11yActions(false, SwipeAction.NONE, SwipeAction.NONE, true))
        assertEquals(listOf(SwipeAction.SNOOZE), MailPolish.a11yActions(false, SwipeAction.TRASH, SwipeAction.SNOOZE, writable = false))
        assertEquals(emptyList(), MailPolish.a11yActions(true, SwipeAction.ARCHIVE, SwipeAction.TRASH, true))
    }

    @Test fun spamActionOnlyWhereTheRowCanBeChanged() {
        assertTrue(MailPolish.offersSpam(selecting = false, writable = true))
        assertFalse(MailPolish.offersSpam(selecting = false, writable = false))
        assertFalse(MailPolish.offersSpam(selecting = true, writable = true))
    }

    @Test fun threadHeaderListsEachSenderOnceInOrder() {
        fun m(id: String, name: String, addr: String) = ThreadMessage(id = id, from = MailAddress(name = name, addr = addr))
        val who = ThreadHeader.senders(listOf(m("1", "Nova", "nova@example.org"), m("2", "Luna", "luna@example.org"), m("3", "Nova B", "NOVA@example.org"), m("4", "", "")))
        assertEquals(listOf("Nova", "Luna"), who)
    }
}
