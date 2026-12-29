// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import androidx.test.core.app.ApplicationProvider
import io.github.enricof64.eri.phone.push.PhoneNotifier
import io.github.enricof64.eri.shared.push.PushMessage
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The notes of processed calls are ERI Phone's own notifications: own channel, tap stays in this app, nothing shown for data-only pushes. Invented texts. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class PhoneNotificationsTest {
    private val ctx: Context get() = ApplicationProvider.getApplicationContext()
    private val nm get() = ctx.getSystemService(NotificationManager::class.java)

    @Before fun setUp() {
        shadowOf(ctx as Application).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        PhoneNotifier.createChannels(ctx)
        nm.cancelAll()
    }

    @Test fun aCallNoteHasItsOwnChannelAndOpensTheRecents() {
        val msg = PushMessage.parse("""{"type":"assist","title":"Call with Nova saved","body":"Plan agreed.","deep_link":"brain://calls/c1","notification_id":"n1"}""")!!
        PhoneNotifier.show(ctx, msg, "Alice")
        val n = shadowOf(nm).allNotifications.single()
        assertEquals("call_notes_v1", n.channelId)
        assertTrue(nm.notificationChannels.any { it.id == "call_notes_v1" })
        val i = shadowOf(n.contentIntent).savedIntent
        assertTrue(i.component?.className?.endsWith("MainActivity") == true)
        assertEquals(MainActivity.ACTION_RECENTS, i.action)
    }

    @Test fun anEmptyPushShowsNothing() {
        PhoneNotifier.show(ctx, PushMessage(type = "assist", title = "", body = ""), null)
        assertEquals(0, shadowOf(nm).allNotifications.size)
    }

    @Test fun thePushServiceIsPrivateAndTheManifestKeepsItsFilterToTheDistributorEvent() {
        val info = ctx.packageManager.getPackageInfo(ctx.packageName, PackageManager.GET_SERVICES)
        assertFalse(info.services.orEmpty().single { it.name.endsWith(".push.PhonePushService") }.exported)
        val m = File("src/main/AndroidManifest.xml").readText()
        val svc = m.substring(m.indexOf(".push.PhonePushService"), m.indexOf("</service>", m.indexOf(".push.PhonePushService")))
        assertEquals(1, Regex("<action ").findAll(svc).count())
        assertTrue(svc.contains("org.unifiedpush.android.connector.PUSH_EVENT"))
    }
}
