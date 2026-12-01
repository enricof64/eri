// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import android.app.Notification
import android.app.PendingIntent
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.core.app.NotificationCompat
import androidx.core.app.Person
import androidx.test.core.app.ApplicationProvider
import io.github.enricof64.eri.messaggi.data.MatrixEvent
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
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
 * The «Copia codice» notification action, its lock-screen rule and the clipboard it writes. Every text and code here is
 * invented (123456 and friends). Robolectric runs the real framework classes; what it cannot tell us — how a particular
 * phone's lock screen or clipboard service behaves — is stated in the PR, not asserted here.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = android.app.Application::class)
class OtpNotificationTest {
    private val context: Context get() = ApplicationProvider.getApplicationContext()

    @org.junit.Before fun initWorkManager() {
        // OtpClipboard.copy schedules a WorkManager job; the app turns the auto-initialiser off, so start it by hand.
        runCatching { androidx.work.WorkManager.initialize(context, androidx.work.Configuration.Builder().build()) }
    }

    private fun textEvent(body: String, msgtype: String = "m.text") =
        MatrixEvent(type = "m.room.message", content = buildJsonObject { put("msgtype", msgtype); put("body", body) })

    private fun build(otp: MessaggiNotifier.OtpInfo?): Notification {
        val style = NotificationCompat.MessagingStyle(Person.Builder().setName("Tu").build())
        style.addMessage("hello", 1L, Person.Builder().setName("Example Sender").build())
        return MessaggiNotifier.buildNotification(
            context = context, roomId = "!room:example.test", lastEventId = "\$ev", title = "Example Sender", body = "hello",
            style = style, largeIcon = null, otp = otp,
        ).build()
    }

    // ───────────── detection wiring ─────────────

    @Test fun codeComesOnlyFromTextMessages() {
        assertEquals("123456", MessaggiNotifier.otpCodeFor(textEvent("Your verification code is 123456")))
        assertEquals("123456", MessaggiNotifier.otpCodeFor(textEvent("Your verification code is 123456", "m.notice")))
        assertNull(MessaggiNotifier.otpCodeFor(textEvent("Your verification code is 123456", "m.image")))
        assertNull(MessaggiNotifier.otpCodeFor(textEvent("see you at 18:30")))
        assertNull(MessaggiNotifier.otpCodeFor(MatrixEvent(type = "m.reaction", content = buildJsonObject { put("body", "code 123456") })))
        assertNull(MessaggiNotifier.otpCodeFor(null))
    }

    @Test fun aLaterMessageKeepsTheButtonForTenMinutesThenDropsIt() {
        val carried = MessaggiNotifier.OtpInfo("123456", atMs = 1_000L)
        val fresh = MessaggiNotifier.OtpInfo("654321", atMs = 5_000L)
        assertEquals(fresh, MessaggiNotifier.otpToShow(fresh, carried, now = 6_000L))
        assertEquals(carried, MessaggiNotifier.otpToShow(null, carried, now = 2_000L))
        assertEquals(carried, MessaggiNotifier.otpToShow(null, carried, now = 1_000L + MessaggiNotifier.OTP_KEEP_MS))
        assertNull(MessaggiNotifier.otpToShow(null, carried, now = 1_001L + MessaggiNotifier.OTP_KEEP_MS))
        assertNull(MessaggiNotifier.otpToShow(null, null, now = 1L))
        assertNull(MessaggiNotifier.otpToShow(null, MessaggiNotifier.OtpInfo("not a code!", 1_000L), now = 2_000L))
    }

    @Test fun theCodeNeverShowsInToString() {
        assertFalse(MessaggiNotifier.OtpInfo("123456", 1L).toString().contains("123456"))
        assertFalse(MessaggiNotifier.NotificationAction.CopyCode("!r:x", "123456").toString().contains("123456"))
    }

    @Test fun copyActionParsing() {
        val ok = MessaggiNotifier.notificationActionFrom(MessaggiNotifier.ACTION_COPY_CODE, "!r:x", null, null, code = "123456")
        assertEquals(MessaggiNotifier.NotificationAction.CopyCode("!r:x", "123456"), ok)
        assertNull(MessaggiNotifier.notificationActionFrom(MessaggiNotifier.ACTION_COPY_CODE, "!r:x", null, null, code = null))
        assertNull(MessaggiNotifier.notificationActionFrom(MessaggiNotifier.ACTION_COPY_CODE, "!r:x", null, null, code = "12"))
        assertNull(MessaggiNotifier.notificationActionFrom(MessaggiNotifier.ACTION_COPY_CODE, "!r:x", null, null, code = "hello world"))
        assertNull(MessaggiNotifier.notificationActionFrom(MessaggiNotifier.ACTION_COPY_CODE, " ", null, null, code = "123456"))
    }

    // ───────────── the notification ─────────────

    @Test fun aCodeAddsOneCopyActionNextToMarkReadAndReply() {
        val n = build(MessaggiNotifier.OtpInfo("123456", 1L))
        val titles = n.actions.map { it.title.toString() }
        assertEquals(listOf("Copy code 123456", "Mark as read", "Reply"), titles)
        // every action is a broadcast; the copy one is immutable (no RemoteInput to fill in)
        val copy = n.actions.first()
        val saved = shadowOf(copy.actionIntent)
        assertTrue(saved.isBroadcastIntent)
        assertEquals(MessaggiNotifier.ACTION_COPY_CODE, saved.savedIntent.action)
        assertEquals("123456", saved.savedIntent.getStringExtra(MessaggiNotifier.EXTRA_OTP_CODE))
        assertTrue(saved.flags and PendingIntent.FLAG_IMMUTABLE != 0)
        assertEquals("123456", n.extras.getString(MessaggiNotifier.EXTRA_OTP_CODE))
    }

    @Test fun noCodeNoCopyAction() {
        val n = build(null)
        assertEquals(listOf("Mark as read", "Reply"), n.actions.map { it.title.toString() })
        assertNull(n.publicVersion)
        assertNull(n.extras.getString(MessaggiNotifier.EXTRA_OTP_CODE))
    }

    @Test fun rebuildingNeverStacksASecondCopyAction() {
        val otp = MessaggiNotifier.OtpInfo("123456", 1L)
        repeat(3) { build(otp) }
        assertEquals(1, build(otp).actions.count { shadowOf(it.actionIntent).savedIntent.action == MessaggiNotifier.ACTION_COPY_CODE })
    }

    @Test fun lockScreenGetsAGenericPublicVersionWithoutTheDigits() {
        val n = build(MessaggiNotifier.OtpInfo("123456", 1L))
        assertEquals(Notification.VISIBILITY_PRIVATE, n.visibility)
        val pub = assertNotNull(n.publicVersion)
        assertEquals("Verification code", pub.extras.getCharSequence(Notification.EXTRA_TEXT)?.toString())
        val everythingPublic = buildString {
            append(pub.extras.getCharSequence(Notification.EXTRA_TITLE)).append(pub.extras.getCharSequence(Notification.EXTRA_TEXT))
            pub.actions?.forEach { append(it.title) }
        }
        assertFalse(everythingPublic.contains("123456"), "the public version must not carry the digits")
        // the copy button is still there, and it asks for the unlock
        val publicCopy = assertNotNull(pub.actions).single()
        assertEquals("Copy code", publicCopy.title.toString())
        assertTrue(publicCopy.isAuthenticationRequired)
        assertFalse(n.actions.first().isAuthenticationRequired)
    }

    // ───────────── the clipboard ─────────────

    private val clipboard: ClipboardManager get() = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager

    @Test fun copyWritesTheCodeMarkedSensitive() {
        OtpClipboard.copy(context, "123456")
        val clip = assertNotNull(clipboard.primaryClip)
        assertEquals("123456", clip.getItemAt(0).text.toString())
        assertTrue(clip.description.extras?.getBoolean(android.content.ClipDescription.EXTRA_IS_SENSITIVE) == true)
    }

    @Test fun clearOnlyWhenTheClipboardIsStillOurClip() {
        OtpClipboard.copy(context, "123456")
        val stamp = clipboard.primaryClipDescription!!.timestamp
        // the person copied something else in the meantime: leave it alone
        shadowOf(android.os.Looper.getMainLooper()).idle()
        clipboard.setPrimaryClip(ClipData.newPlainText("note", "grocery list"))
        assertFalse(OtpClipboard.clearIfStillOurs(context, stamp, "123456"))
        assertEquals("grocery list", clipboard.primaryClip!!.getItemAt(0).text.toString())
        // our clip again: it goes
        OtpClipboard.copy(context, "123456")
        val ours = clipboard.primaryClipDescription!!.timestamp
        assertTrue(OtpClipboard.clearIfStillOurs(context, ours, "123456"))
        assertTrue(clipboard.primaryClip == null || clipboard.primaryClip!!.itemCount == 0 || clipboard.primaryClip!!.getItemAt(0).text.isNullOrEmpty())
    }

    @Test fun clearDecisionIsPure() {
        val stamp = 42L
        assertTrue(OtpClipboard.shouldClear(OtpClipboard.ClipSnapshot(stamp, "123456"), stamp, "123456"))
        assertTrue(OtpClipboard.shouldClear(OtpClipboard.ClipSnapshot(stamp, null), stamp, "123456")) // unreadable text, same clip
        assertFalse(OtpClipboard.shouldClear(OtpClipboard.ClipSnapshot(stamp + 1, "123456"), stamp, "123456"))
        assertFalse(OtpClipboard.shouldClear(OtpClipboard.ClipSnapshot(stamp, "something else"), stamp, "123456"))
        assertFalse(OtpClipboard.shouldClear(null, stamp, "123456"))
    }
}
