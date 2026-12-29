// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks

import android.Manifest
import android.app.Application
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import androidx.test.core.app.ApplicationProvider
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.tasks.push.TasksNotifLogic
import io.github.enricof64.eri.tasks.push.TasksNotifier
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

/**
 * ERI Task owns its notifications: its own channels, one group per shared list with a summary that names nobody and nothing,
 * a tap that stays in this app, and no exported component besides the launcher and the home-screen widget. Invented texts.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class TasksNotificationsTest {
    private val context: Context get() = ApplicationProvider.getApplicationContext()
    private val nm get() = context.getSystemService(NotificationManager::class.java)

    @Before fun grant() {
        shadowOf(context as Application).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        TasksNotifier.createChannels(context)
        nm.cancelAll()
    }

    @Test fun oneGroupPerListAndNeverTwoListsInTheSameStack() {
        val a = TasksNotifLogic.groupKey("brain://tasks/list/k1")
        assertEquals(a, TasksNotifLogic.groupKey("brain://tasks/list/k1/task/u-9"))
        assertNotEquals(a, TasksNotifLogic.groupKey("brain://tasks/list/k2"))
        assertEquals("eri.tasks.other", TasksNotifLogic.groupKey("brain://checkin/ck1"))
        assertEquals("eri.tasks.other", TasksNotifLogic.groupKey(null))
        assertNotEquals(TasksNotifLogic.summaryId(a), TasksNotifLogic.summaryId("eri.tasks.other"))
    }

    @Test fun aListNotificationJoinsItsGroupAndTheSummaryCarriesNoContent() {
        fun push(body: String) = PushMessage.parse("""{"type":"system","title":"Lista «Casa»","body":"$body","deep_link":"brain://tasks/list/k1","notification_id":"${body.hashCode()}"}""")!!
        TasksNotifier.show(context, push("Bob ha aggiunto «Latte»"), "p1", "Alice")
        TasksNotifier.show(context, push("Bob ha aggiunto «Pane»"), "p1", "Alice")
        val all = shadowOf(nm).allNotifications
        val children = all.filter { it.flags and Notification.FLAG_GROUP_SUMMARY == 0 }
        val summaries = all.filter { it.flags and Notification.FLAG_GROUP_SUMMARY != 0 }
        assertEquals(2, children.size)
        assertEquals(1, summaries.size, "one summary per group, replaced not repeated")
        assertTrue(children.all { it.group == summaries.single().group })
        val s = summaries.single()
        val text = listOf(s.extras.getCharSequence(Notification.EXTRA_TITLE), s.extras.getCharSequence(Notification.EXTRA_TEXT)).joinToString(" ")
        assertTrue(listOf("Latte", "Pane", "Bob", "Casa").none { text.contains(it) }, "the summary shows no personal content")
        assertEquals("shared_lists_v1", children.first().channelId)
        // the tap opens this app's own activity with the list link
        val intent = shadowOf(children.first().contentIntent).savedIntent
        assertEquals("brain://tasks/list/k1", intent.dataString)
        assertTrue(intent.component?.className?.endsWith("MainActivity") == true)
    }

    @Test fun onlyTheLauncherAndTheWidgetAreExported() {
        val info = context.packageManager.getPackageInfo(context.packageName,
            PackageManager.GET_ACTIVITIES or PackageManager.GET_SERVICES or PackageManager.GET_RECEIVERS or PackageManager.GET_PROVIDERS)
        val exported = (info.activities.orEmpty().toList() + info.services.orEmpty() + info.receivers.orEmpty() + info.providers.orEmpty())
            .filter { it.exported && !it.name.startsWith("androidx.") && !it.name.startsWith("org.unifiedpush.android.connector.") && !it.name.contains(".debug.") }
            .map { it.name }.toSet()
        assertEquals(setOf("io.github.enricof64.eri.tasks.MainActivity", "io.github.enricof64.eri.tasks.widget.TodayTasksWidgetReceiver"), exported)
        val manifest = File("src/main/AndroidManifest.xml").readText()
        val service = manifest.substringAfter("<service").substringBefore("</service>")
        assertTrue(service.contains("android:exported=\"false\"") && service.contains("org.unifiedpush.android.connector.PUSH_EVENT"))
        // the receivers for the buttons are ours only
        assertTrue(Regex("""CheckinActionReceiver"\s+android:exported="false"""").containsMatchIn(manifest))
    }
}
