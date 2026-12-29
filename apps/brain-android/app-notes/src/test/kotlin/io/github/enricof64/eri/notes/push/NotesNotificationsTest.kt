// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.push

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import androidx.test.core.app.ApplicationProvider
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

/** ERI Note owns its notifications: a channel for reminders apart from the rest, an «In 1 h» button on a reminder, private receivers. Invented texts. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class NotesNotificationsTest {
    private val ctx: Context get() = ApplicationProvider.getApplicationContext()
    private val nm get() = ctx.getSystemService(NotificationManager::class.java)

    @Before fun setUp() {
        shadowOf(ctx as Application).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        NotesNotifier.createChannels(ctx)
        nm.cancelAll()
    }

    @Test fun reminderGoesToItsOwnChannelAndOtherNewsKeepsTheOldOne() {
        assertEquals(NotesPushChannel.REMINDERS, NotesPushChannel.forMessage("reminder"))
        assertEquals(NotesPushChannel.NOTES, NotesPushChannel.forMessage("assist"))
        assertEquals("notes_v1", NotesPushChannel.NOTES.id, "the shipped channel id never changes")
        assertEquals(setOf("notes_v1", "note_reminders_v1"), nm.notificationChannels.map { it.id }.toSet())
    }

    @Test fun aReminderOfOneNoteHasTheSnoozeButton() {
        val msg = PushMessage.parse("""{"type":"reminder","title":"Promemoria","body":"Plan the trip","deep_link":"brain://notes/note/42","notification_id":"n1"}""")!!
        NotesNotifier.show(ctx, msg, "p1", "Alice")
        val n = shadowOf(nm).allNotifications.single()
        assertEquals("note_reminders_v1", n.channelId)
        assertEquals(listOf("In 1 h"), n.actions.map { it.title.toString() })
        val i = shadowOf(n.actions[0].actionIntent).savedIntent
        assertTrue(i.component?.className?.endsWith("NoteSnoozeReceiver") == true)
        assertEquals(42L, i.getLongExtra("note_id", 0)); assertEquals("p1", i.getStringExtra("note_profile"))
    }

    @Test fun otherNewsHasNoButtons() {
        val msg = PushMessage.parse("""{"type":"assist","title":"Notes","body":"A note was summarised","deep_link":"brain://notes/note/42"}""")!!
        NotesNotifier.show(ctx, msg, "p1", null)
        val n = shadowOf(nm).allNotifications.single()
        assertEquals("notes_v1", n.channelId)
        assertEquals(0, n.actions?.size ?: 0)
    }

    @Test fun snoozeIsOneHourOnTheMinute() {
        assertEquals(3600L + 1_700_000_040L, NotesSnooze.at(1_700_000_040L))
        assertEquals(0L, NotesSnooze.at(1_700_000_075L) % 60)
    }

    @Test fun onlyTheLauncherAndTheWidgetAreExportedAndTheReceiversArePrivate() {
        val info = ctx.packageManager.getPackageInfo(ctx.packageName,
            PackageManager.GET_ACTIVITIES or PackageManager.GET_SERVICES or PackageManager.GET_RECEIVERS or PackageManager.GET_PROVIDERS)
        val all = info.activities.orEmpty().toList() + info.services.orEmpty() + info.receivers.orEmpty() + info.providers.orEmpty()
        val exported = all.filter { it.exported && !it.name.startsWith("androidx.") && !it.name.startsWith("org.unifiedpush.android.connector.") && !it.name.contains(".debug.") }.map { it.name }.toSet()
        assertEquals(setOf("io.github.enricof64.eri.notes.MainActivity", "io.github.enricof64.eri.notes.widget.NotesWidgetReceiver"), exported)
        listOf("NoteSnoozeReceiver", "NotesPushService").forEach { name ->
            assertFalse(all.single { it.name.endsWith(".$name") }.exported, "$name must not be exported")
        }
    }
}
