// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import android.Manifest
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import androidx.test.core.app.ApplicationProvider
import io.github.enricof64.eri.chat.push.ChatNotifier
import io.github.enricof64.eri.shared.model.ApprovalPush
import io.github.enricof64.eri.shared.push.PushMessage
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * SPEC §769: ERI Chat's notifications are private on the lock screen with a generic public version, and the
 * real text only once the phone is unlocked. Robolectric runs the framework's Notification classes; whether a
 * given phone shows the public or the full version on its locked screen is that phone's setting («Lock screen
 * → Notifications»), which no unit test can see: it is stated in the PR, not asserted here. Invented texts.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class ChatLockScreenTest {
    private val context: Context get() = ApplicationProvider.getApplicationContext()
    private val nm get() = context.getSystemService(NotificationManager::class.java)

    @Before fun grant() {
        shadowOf(context as Application).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        ChatNotifier.createChannels(context)
        nm.cancelAll()
    }

    private fun posted(): Notification = shadowOf(nm).allNotifications.single()

    private fun text(n: Notification, key: String) = n.extras.getCharSequence(key)?.toString().orEmpty()

    private val answer = PushMessage(type = "assist", title = "Titolo riservato", body = "Corpo riservato 4242", deepLink = "brain://chat/c1")

    @Test fun anAnswerIsPrivateWithAGenericPublicVersion() {
        ChatNotifier.show(context, answer, "p1", "Alice")
        val n = posted()
        assertEquals(Notification.VISIBILITY_PRIVATE, n.visibility)
        // the real notification still carries the text: it is what you see once unlocked
        assertTrue(text(n, Notification.EXTRA_TITLE).startsWith("Titolo riservato"))
        val pub = assertNotNull(n.publicVersion)
        val everythingPublic = buildString {
            append(text(pub, Notification.EXTRA_TITLE)).append(text(pub, Notification.EXTRA_TEXT)).append(text(pub, Notification.EXTRA_SUB_TEXT))
            pub.actions?.forEach { append(it.title) }
        }
        assertEquals("New notification", text(pub, Notification.EXTRA_TEXT))
        assertFalse(everythingPublic.contains("riservato") || everythingPublic.contains("4242") || everythingPublic.contains("Alice"))
        // the public version still opens the same place as a tap on the real one
        assertNotNull(pub.contentIntent)
    }

    @Test fun theServerCanAskForTheFullTextOnTheLockScreen() {
        ChatNotifier.show(context, answer.copy(lock = "public"), "p1", "Alice")
        val n = posted()
        assertEquals(Notification.VISIBILITY_PUBLIC, n.visibility)
        assertNull(n.publicVersion)
    }

    @Test fun anApprovalRequestSaysOnlyThatApprovalIsNeeded() {
        val a = ApprovalPush(id = "a".repeat(32), nonce = "b".repeat(32), verb = "docker", arg = "restart",
            text = "riavviare il contenitore", requester = "ERI", expires = System.currentTimeMillis() / 1000 + 600)
        ChatNotifier.show(context, PushMessage(type = "approval", title = "ERI vuole riavviare", body = "Corpo riservato 4242",
            deepLink = "brain://approvals/x", approval = a), "p1", "Alice")
        val n = posted()
        assertEquals(Notification.VISIBILITY_PRIVATE, n.visibility)
        val pub = assertNotNull(n.publicVersion)
        assertEquals("Approval needed", text(pub, Notification.EXTRA_TEXT))
        assertFalse(text(pub, Notification.EXTRA_TITLE).contains("riavviare"))
    }
}
