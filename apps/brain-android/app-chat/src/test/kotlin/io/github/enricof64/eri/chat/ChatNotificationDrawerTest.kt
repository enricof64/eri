// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.content.Context
import androidx.core.app.NotificationCompat
import androidx.test.core.app.ApplicationProvider
import io.github.enricof64.eri.chat.push.ChatNotifier
import io.github.enricof64.eri.core.push.AppNotifications
import io.github.enricof64.eri.shared.push.PushMessage
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import kotlin.test.assertEquals

/**
 * What stays in the notification drawer: the launcher badge (Samsung One UI) counts it, whatever the app thinks is unread.
 * Fictional ids only.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class ChatNotificationDrawerTest {
    private val cid = "0123456789abcdef0123456789abcdef"
    private val cid2 = "fedcba9876543210fedcba9876543210"
    private lateinit var ctx: Context
    private val nm get() = ctx.getSystemService(NotificationManager::class.java)

    @Before fun setUp() {
        val app = ApplicationProvider.getApplicationContext<Application>()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        ctx = app
        ChatNotifier.createChannels(ctx)
    }

    private companion object { var seq = 0 }
    // ChatNotifier drops a repeated delivery (same turn id) for the life of the process: every push gets a fresh one
    private fun push(link: String?, turn: String, archive: String? = null) =
        ChatNotifier.show(ctx, PushMessage(type = "assist", title = "t", body = "b", deepLink = link, turnId = "$turn-${seq++}", notificationId = archive?.let { "$it-$seq" }), null, null)

    private fun count() = nm.activeNotifications.size

    @Test fun theRobolectricShadowListsWhatWasPosted() {
        push("brain://chat/$cid", "t1")
        assertEquals(1, count())
    }

    @Test fun aConversationThatTheListShowsAsReadLeavesTheDrawer() {
        push("brain://chat/$cid", "t1")
        push("brain://chat/$cid2", "t2")
        // the list knows both, and only the second is still unread
        ChatNotifier.clearRead(ctx, known = setOf(cid, cid2), unread = setOf(cid2))
        assertEquals(1, count())
        assertEquals(cid2, AppNotifications.posted(ctx).single().key)
    }

    @Test fun aConversationNotInTheListIsLeftAlone() {
        push("brain://chat/$cid", "t1")
        ChatNotifier.clearRead(ctx, known = setOf(cid2), unread = emptySet())
        assertEquals(1, count())
    }

    @Test fun everyRunOfACodeSessionReplacesTheNotificationAndOpeningItClearsIt() {
        repeat(5) { push("brain://code/s1a2b3", "turn$it") }
        assertEquals(1, count(), "five runs used to leave five notifications")
        ChatNotifier.clearKey(ctx, "code:s1a2b3")
        assertEquals(0, count())
    }

    @Test fun notificationsAboutNoConversationGoWhenTheAppIsOpenedButNeverAForeignOne() {
        push("brain://today", "t1", archive = "n1")
        push("brain://today", "t2", archive = "n2")
        nm.notify(77, NotificationCompat.Builder(ctx, "chat_other_v1").setSmallIcon(android.R.drawable.ic_dialog_info).setContentTitle("service").build())
        assertEquals(3, count())
        ChatNotifier.clearGeneral(ctx)
        assertEquals(listOf(77), nm.activeNotifications.map { it.id }, "only the stamped ones are ours to clear")
    }

    @Test fun anApprovalAnswerNeverLeavesAnOutcomeStandingForEver() {
        ChatNotifier.showOutcome(ctx, "ap1", "Done", "ok", null)
        val n = nm.activeNotifications.single().notification
        assert(n.timeoutAfter > 0) { "an outcome without a timeout stays in the drawer until tapped" }
    }
}
