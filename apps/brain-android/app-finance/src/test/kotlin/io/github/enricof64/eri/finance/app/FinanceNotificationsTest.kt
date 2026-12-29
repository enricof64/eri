// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import io.github.enricof64.eri.finance.app.push.FinanceAlertKind
import io.github.enricof64.eri.finance.app.push.FinanceNotifier
import io.github.enricof64.eri.shared.push.PushMessage
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.File
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** ERI Finance's alerts: a kind and a count from the server, the sentence from the phone, one channel per kind, no way around the lock. Invented values. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = Application::class)
class FinanceNotificationsTest {
    private val ctx: Context get() = RuntimeEnvironment.getApplication()
    private val nm get() = ctx.getSystemService(NotificationManager::class.java)

    @Before fun setUp() {
        shadowOf(ctx as Application).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        FinanceNotifier.createChannels(ctx)
        nm.cancelAll()
    }

    @Test fun linksAndCounts() {
        assertEquals(FinanceAlertKind.BUDGET, FinanceAlertKind.of("brain://finance/budget"))
        assertEquals(FinanceAlertKind.TAX, FinanceAlertKind.of("brain://finance/tax?x=1"))
        assertEquals(FinanceAlertKind.SYNC, FinanceAlertKind.of("brain://finance/sync/"))
        assertNull(FinanceAlertKind.of("brain://finance"))
        assertNull(FinanceAlertKind.of("brain://finance/budget/42"))
        assertNull(FinanceAlertKind.of("brain://tasks/list/x"))
        assertNull(FinanceAlertKind.of(null))
        assertEquals(3, FinanceAlertKind.count(" 3 "))
        assertNull(FinanceAlertKind.count("1250.00 EUR"))
        assertNull(FinanceAlertKind.count("0"))
        assertNull(FinanceAlertKind.count("Account Nova: 12"))
    }

    @Test fun oneChannelPerKind() {
        assertEquals(setOf("budget_alerts_v1", "tax_deadlines_v1", "sync_issues_v1"), nm.notificationChannels.map { it.id }.toSet())
    }

    @Test fun theNotificationIsWrittenHereAndNeverShowsServerText() {
        val msg = PushMessage.parse("""{"type":"system","title":"Balance 1250.00 EUR","body":"2","deep_link":"brain://finance/budget"}""")!!
        FinanceNotifier.show(ctx, msg)
        val n = shadowOf(nm).allNotifications.single()
        assertEquals("budget_alerts_v1", n.channelId)
        val text = n.extras.getCharSequence(android.app.Notification.EXTRA_TITLE).toString() + " " + n.extras.getCharSequence(android.app.Notification.EXTRA_TEXT)
        assertFalse(text.contains("1250"), "no figure from the server is shown")
        assertEquals("Budget 2 items need a look", text)
        // the tap opens the app (which asks for the lock first): no data, no extra to carry anything past it
        val i = shadowOf(n.contentIntent).savedIntent
        assertTrue(i.component?.className?.endsWith("MainActivity") == true)
        assertNull(i.data); assertNull(i.extras)
    }

    @Test fun aPushWithoutAKnownKindShowsNothing() {
        FinanceNotifier.show(ctx, PushMessage.parse("""{"type":"system","title":"x","body":"1","deep_link":"brain://finance"}""")!!)
        FinanceNotifier.show(ctx, PushMessage.parse("""{"type":"system","title":"x","body":"1"}""")!!)
        assertEquals(0, shadowOf(nm).allNotifications.size)
    }

    @Test fun theServiceIsNotExported() {
        val info = ctx.packageManager.getPackageInfo(ctx.packageName, PackageManager.GET_SERVICES)
        assertFalse(info.services.orEmpty().single { it.name.endsWith(".push.FinancePushService") }.exported)
        val svc = File("src/main/AndroidManifest.xml").readText().substringAfter("<service").substringBefore("</service>")
        assertEquals(1, Regex("<action ").findAll(svc).count())
        assertTrue(svc.contains("org.unifiedpush.android.connector.PUSH_EVENT"))
    }
}
