// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks

import android.Manifest
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import androidx.test.core.app.ApplicationProvider
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.tasks.push.TasksNotifier
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * SPEC §775: a check-in notification in ERI Task has «Sì» and «Rimanda» as buttons that answer from the
 * notification (a broadcast to our own receiver), not an «Apri». Robolectric runs the framework classes; the answer
 * going to the server is covered by the BrainApi test, a real phone's heads-up by the PR's checklist. Invented texts.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class CheckinNotificationTest {
    private val context: Context get() = ApplicationProvider.getApplicationContext()
    private val nm get() = context.getSystemService(NotificationManager::class.java)

    @Before fun grant() {
        shadowOf(context as Application).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        TasksNotifier.createChannels(context)
        nm.cancelAll()
    }

    @Test fun aCheckinHasItsTwoAnswerButtonsAndTheyAreBroadcasts() {
        val msg = PushMessage.parse(
            """{"type":"reminder","title":"Promemoria","body":"Prendi la pastiglia","deep_link":"brain://checkin/ck1","notification_id":"n1","checkin":{"id":"ck1","actions":[{"id":"yes","label":"Sì"},{"id":"snooze","label":"Rimanda 15 min"}]}}""",
        )!!
        TasksNotifier.show(context, msg, "p1", "Alice")
        val n = shadowOf(nm).allNotifications.single { it.flags and Notification.FLAG_GROUP_SUMMARY == 0 }
        assertEquals(listOf("Sì", "Rimanda 15 min"), n.actions.map { it.title.toString() })
        val intents = n.actions.map { shadowOf(it.actionIntent).savedIntent }
        assertTrue(intents.all { it.component?.className?.endsWith("CheckinActionReceiver") == true })
        assertEquals(listOf("yes", "snooze"), intents.map { it.getStringExtra("checkin_answer") })
        assertTrue(intents.all { it.getStringExtra("checkin_id") == "ck1" && it.getStringExtra("checkin_profile") == "p1" })
        // distinct PendingIntents (Android would merge two that differ only in extras)
        assertEquals(2, n.actions.map { it.actionIntent }.distinct().size)
    }

    @Test fun aPlainSharedListNotificationHasNoButtons() {
        val msg = PushMessage.parse("""{"type":"system","title":"Lista «Casa»","body":"Bob ha aggiunto «Latte»","deep_link":"brain://tasks/list/k1"}""")!!
        TasksNotifier.show(context, msg, "p1", "Alice")
        assertEquals(0, shadowOf(nm).allNotifications.single { it.flags and Notification.FLAG_GROUP_SUMMARY == 0 }.actions?.size ?: 0)
    }
}
