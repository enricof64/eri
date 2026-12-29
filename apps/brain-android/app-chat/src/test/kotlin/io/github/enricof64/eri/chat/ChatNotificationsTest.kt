// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import androidx.test.core.app.ApplicationProvider
import io.github.enricof64.eri.chat.push.ChatNotifier
import io.github.enricof64.eri.shared.push.PushMessage
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** ERI Chat owns its notifications: a conversation has Open and Mark read (no app opens for the latter), and the receivers stay private. Fictional ids. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class ChatNotificationsTest {
    private val cid = "0123456789abcdef0123456789abcdef"
    private lateinit var ctx: Context
    private val nm get() = ctx.getSystemService(NotificationManager::class.java)

    @Before fun setUp() {
        val app = ApplicationProvider.getApplicationContext<Application>()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        ctx = app
        ChatNotifier.createChannels(ctx)
    }

    private fun push(link: String?, turn: String) =
        ChatNotifier.show(ctx, PushMessage(type = "assist", title = "t", body = "b", deepLink = link, turnId = turn), "p1", null)

    @Test fun aConversationNotificationHasOpenAndMarkRead() {
        push("brain://chat/$cid", "tm1")
        val n = shadowOf(nm).allNotifications.single()
        assertEquals(listOf("Open", "Mark read"), n.actions.map { it.title.toString() })
        val read = shadowOf(n.actions[1].actionIntent).savedIntent
        assertTrue(read.component?.className?.endsWith("ChatMarkReadReceiver") == true, "a broadcast to our own receiver")
        assertEquals(cid, read.getStringExtra("conversation_id"))
        assertEquals("p1", read.getStringExtra("profile_id"))
        // the buttons are distinct PendingIntents (Android would merge two that differ only in extras)
        assertEquals(2, n.actions.map { it.actionIntent }.distinct().size)
    }

    @Test fun aCodeSessionOrAGeneralNotificationHasNoMarkRead() {
        push("brain://code/s1a2b3", "tm2")
        push("brain://chat", "tm3")
        assertTrue(shadowOf(nm).allNotifications.all { n -> n.actions?.none { it.title.toString() == "Mark read" } ?: true })
    }

    @Test fun theReceiversAndTheServiceAreNotExported() {
        val info = ctx.packageManager.getPackageInfo(ctx.packageName, PackageManager.GET_SERVICES or PackageManager.GET_RECEIVERS)
        val private = listOf("ChatMarkReadReceiver", "ChatApprovalDenyReceiver", "ChatPushService")
        val all = info.services.orEmpty().toList() + info.receivers.orEmpty()
        private.forEach { name ->
            val c = all.single { it.name.endsWith(".$name") }
            assertFalse(c.exported, "$name must not be exported")
        }
    }
}
