// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.push

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.content.Context
import androidx.test.core.app.ApplicationProvider
import io.github.enricof64.eri.shared.push.PushMessage
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import kotlin.test.assertEquals

/**
 * The launcher badge (Samsung One UI) counts the notifications still in the drawer: reading a row in the app must take its
 * notification out. Fictional ids only.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class NotifierDrawerTest {
    private lateinit var ctx: Context
    private val nm get() = ctx.getSystemService(NotificationManager::class.java)
    private companion object { var seq = 0 }

    @Before fun setUp() {
        val app = ApplicationProvider.getApplicationContext<Application>()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        ctx = app
        Notifier.createChannels(ctx)
    }

    private fun push(row: String) = Notifier.show(
        ctx, PushMessage(type = "system", title = "t", body = "b", deepLink = "brain://today", turnId = "turn-${seq++}", notificationId = row), null,
    )

    @Test fun markingOneRowReadTakesOnlyItsNotificationOut() {
        push("row-a"); push("row-b"); push("row-c")
        assertEquals(3, nm.activeNotifications.size)
        Notifier.clearArchive(ctx, setOf("row-b"), cutoff = Long.MAX_VALUE)
        assertEquals(2, nm.activeNotifications.size)
    }

    @Test fun markAllReadEmptiesTheDrawerButNotWhatCameAfterTheRequest() {
        push("row-d"); push("row-e")
        Notifier.clearArchive(ctx, null, cutoff = 0L)
        assertEquals(2, nm.activeNotifications.size, "posted after the cutoff: it is news, not read")
        Notifier.clearArchive(ctx, null, cutoff = Long.MAX_VALUE)
        assertEquals(0, nm.activeNotifications.size)
    }

    @Test fun theServersUnreadListJudgesWhatIsLeft() {
        push("row-f"); push("row-g")
        Notifier.clearAgainstUnread(ctx, unreadIds = setOf("row-g"), complete = true, cutoff = Long.MAX_VALUE)
        assertEquals(1, nm.activeNotifications.size)
        Notifier.clearAgainstUnread(ctx, unreadIds = emptySet(), complete = true, cutoff = Long.MAX_VALUE)
        assertEquals(0, nm.activeNotifications.size)
    }
}
