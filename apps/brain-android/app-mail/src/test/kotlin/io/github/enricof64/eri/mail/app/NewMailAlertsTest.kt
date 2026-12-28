// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import io.github.enricof64.eri.mail.app.push.MailAlertLogic
import io.github.enricof64.eri.mail.app.sync.MailSyncPolicy
import io.github.enricof64.eri.mailui.MailAlertStatus
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The new-mail alert and the periodic check, JVM only: what the push may show, when the check runs, when it speaks. All data invented. */
class NewMailAlertsTest {
    private val day = 24L * 60 * 60 * 1000

    @Test fun onlyACountIsEverReadFromThePush() {
        assertEquals(1, MailAlertLogic.count("1 new mail"))
        assertEquals(12, MailAlertLogic.count("12 new mails"))
        // anything else (a text that names a sender, a subject, a mailbox, or no number at all) gives no number: the app shows its own generic line
        assertNull(MailAlertLogic.count("2 new mails in Home"))
        assertNull(MailAlertLogic.count("Nova: Lunch on Friday"))
        assertNull(MailAlertLogic.count("0 new mails"))
        assertNull(MailAlertLogic.count(""))
        assertNull(MailAlertLogic.count("123456 new mails"))
    }

    @Test fun theSwitchStatusFollowsTheRegistration() {
        fun s(enabled: Boolean = true, dist: Boolean = true, can: Boolean = true, err: String? = null, reg: Boolean = true) = MailAlertLogic.status(enabled, dist, can, err, reg)
        assertEquals(MailAlertStatus.NONE, s(enabled = false))
        assertEquals(MailAlertStatus.NO_DISTRIBUTOR, s(dist = false))
        assertEquals(MailAlertStatus.ERROR, s(err = "x"))
        assertEquals(MailAlertStatus.DENIED, s(can = false))
        assertEquals(MailAlertStatus.PENDING, s(reg = false))
        assertEquals(MailAlertStatus.OK, s())
    }

    @Test fun aRefusedNotificationPermissionKeepsTheSwitchOffAndExplains() {
        val on = MailAlertLogic.SwitchOn.ENABLE; val ask = MailAlertLogic.SwitchOn.ASK; val blocked = MailAlertLogic.SwitchOn.BLOCKED
        assertEquals(ask, MailAlertLogic.switchOn(sdk13 = true, hasPermission = false, notificationsEnabled = true))
        assertEquals(ask, MailAlertLogic.switchOn(sdk13 = true, hasPermission = false, notificationsEnabled = false))
        assertEquals(on, MailAlertLogic.switchOn(sdk13 = true, hasPermission = true, notificationsEnabled = true))
        // allowed by permission but switched off for the app in the system settings (also the only case before Android 13)
        assertEquals(blocked, MailAlertLogic.switchOn(sdk13 = true, hasPermission = true, notificationsEnabled = false))
        assertEquals(blocked, MailAlertLogic.switchOn(sdk13 = false, hasPermission = true, notificationsEnabled = false))
        assertEquals(on, MailAlertLogic.switchOn(sdk13 = false, hasPermission = true, notificationsEnabled = true))
        // the prompt's answer; an earlier refusal makes the system answer «denied» at once, which lands here too
        assertEquals(blocked, MailAlertLogic.afterAnswer(false))
        assertEquals(on, MailAlertLogic.afterAnswer(true))
    }

    @Test fun theCheckRunsOnlyWhileOnSignedInAndOpenedInTheLastSevenDays() {
        val now = 100 * day
        assertEquals(MailSyncPolicy.Decision.RUN, MailSyncPolicy.decide(true, now - 6 * day, now, true))
        assertEquals(MailSyncPolicy.Decision.RUN, MailSyncPolicy.decide(true, now - 7 * day, now, true))
        assertEquals(MailSyncPolicy.Decision.STOP, MailSyncPolicy.decide(true, now - 7 * day - 1, now, true))
        assertEquals(MailSyncPolicy.Decision.STOP, MailSyncPolicy.decide(false, now - day, now, true))
        assertEquals(MailSyncPolicy.Decision.STOP, MailSyncPolicy.decide(true, now - day, now, false))
        assertEquals(MailSyncPolicy.Decision.STOP, MailSyncPolicy.decide(true, 0L, now, true))
        assertEquals(MailSyncPolicy.Decision.STOP, MailSyncPolicy.decide(true, now + day, now, true)) // a clock that went backwards
        assertEquals(30L, MailSyncPolicy.INTERVAL_MINUTES)
    }

    @Test fun theCheckAnnouncesOnlyARiseAndNeverTwice() {
        assertNull(MailSyncPolicy.toAnnounce(null, 5, pushRegistered = false, canNotify = true), "the first check only remembers")
        assertEquals(3, MailSyncPolicy.toAnnounce(2, 5, pushRegistered = false, canNotify = true))
        assertNull(MailSyncPolicy.toAnnounce(5, 5, pushRegistered = false, canNotify = true))
        assertNull(MailSyncPolicy.toAnnounce(5, 2, pushRegistered = false, canNotify = true), "read elsewhere is not news")
        assertNull(MailSyncPolicy.toAnnounce(2, 5, pushRegistered = true, canNotify = true), "the push already announces it")
        assertNull(MailSyncPolicy.toAnnounce(2, 5, pushRegistered = false, canNotify = false))
    }

    @Test fun thePeriodicCheckIsOnlyAFallbackForPhonesWithoutPush() {
        assertTrue(MailSyncPolicy.effectiveSyncOn(null, pushRegistered = false))
        assertFalse(MailSyncPolicy.effectiveSyncOn(null, pushRegistered = true))
        assertTrue(MailSyncPolicy.effectiveSyncOn(true, pushRegistered = true))     // the person's own choice always wins
        assertFalse(MailSyncPolicy.effectiveSyncOn(false, pushRegistered = false))
    }

    @Test fun theUnreadCountIsReadFromTheCountsAnswer() {
        val body = """{"total":{"conversations":9,"unread":4,"starred":1,"snoozed":0,"views":{"needs_reply":2}},"accounts":{"m1":{"unread":3}}}"""
        assertEquals(4, MailSyncPolicy.unreadOf(body))
        assertNull(MailSyncPolicy.unreadOf("""{"accounts":{"m1":{"unread":3}}}"""))
        assertNull(MailSyncPolicy.unreadOf("not json"))
    }

    @Test fun englishAndItalianStringsMatch() {
        fun keys(dir: String) = Regex("""<(string|plurals) name="([^"]+)"""").findAll(File("src/main/res/$dir/strings.xml").readText()).map { it.groupValues[2] }.toSet()
        assertEquals(keys("values"), keys("values-it"))
        assertTrue(keys("values").isNotEmpty())
        assertFalse(File("src/main/res/values/strings.xml").readText().contains("app_name"), "the launcher name comes from the build, not from here")
    }
}
