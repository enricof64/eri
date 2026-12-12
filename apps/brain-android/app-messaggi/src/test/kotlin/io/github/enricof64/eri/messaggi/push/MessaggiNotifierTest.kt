// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.push

import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.JoinedMember
import io.github.enricof64.eri.messaggi.data.MatrixEvent
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * [MessaggiNotifier.notificationBodyFor] — the msgtype-aware notification body (the fix for "solo
 * il nome della persona e niente d'altro" on a WhatsApp voice note/photo/etc.). Pure function of a
 * [MatrixEvent] with no `Context`/`R.string` lookup (see that function's own doc), so these run as
 * plain JVM tests, same as [io.github.enricof64.eri.messaggi.MediaBubblesTest] for the sibling
 * pure function this one reuses the taxonomy from.
 *
 * Fixtures use the same placeholder filenames the restyle PRs already established as privacy-safe
 * (a WhatsApp-shaped voice-note filename, a generic document name) — never a real contact name or
 * number.
 */
class MessaggiNotifierTest {
    private fun messageEvent(msgtype: String? = null, body: String? = null, extra: kotlinx.serialization.json.JsonObjectBuilder.() -> Unit = {}): MatrixEvent =
        MatrixEvent(
            type = "m.room.message",
            content = buildJsonObject {
                msgtype?.let { put("msgtype", it) }
                body?.let { put("body", it) }
                extra()
            },
        )

    /** The notification writes the key that `MainActivity` reads back (SPEC 769.5): a rename on one side must fail here. */
    @Test fun notificationRoomExtraIsTheKeyTheLaunchRouterReads() {
        assertEquals("room_id", MessaggiNotifier.EXTRA_ROOM_ID)
        assertEquals(
            io.github.enricof64.eri.messaggi.domain.LaunchTarget.OpenRoom("!r:s"),
            io.github.enricof64.eri.messaggi.domain.LaunchTarget.from("!r:s", null),
        )
    }

    @Test fun nullEventFallsBackToGenericBody() {
        assertEquals(NotificationBody.Text("Nuovo messaggio"), MessaggiNotifier.notificationBodyFor(null))
    }

    @Test fun nonMessageEventFallsBackToGenericBody() {
        // A reaction, membership change, etc. — never guessed at, same as before this fix.
        val event = MatrixEvent(type = "m.reaction", content = buildJsonObject { put("body", "should be ignored") })
        assertEquals(NotificationBody.Text("Nuovo messaggio"), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun stickerEventFallsBackToGenericBody() {
        // WhatsApp stickers arrive as a top-level `m.sticker` event, not `m.room.message` — same
        // generic fallback as any other non-message event, not a regression target (task item 7).
        val event = MatrixEvent(type = "m.sticker", content = buildJsonObject { put("body", "sticker") })
        assertEquals(NotificationBody.Text("Nuovo messaggio"), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun plainTextShowsTheLiteralBody() {
        val event = messageEvent(msgtype = "m.text", body = "ci vediamo alle 18?")
        assertEquals(NotificationBody.Text("ci vediamo alle 18?"), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun missingMsgtypeFallsBackToTheLiteralBodyLikeBefore() {
        val event = messageEvent(msgtype = null, body = "testo semplice")
        assertEquals(NotificationBody.Text("testo semplice"), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun noticeEventShowsItsLiteralBodyNotGeneric() {
        // `m.notice` is an `m.room.message` msgtype the taxonomy does not special-case — existing
        // behavior (literal body) is preserved exactly, not a regression target.
        val event = messageEvent(msgtype = "m.notice", body = "bridge system line")
        assertEquals(NotificationBody.Text("bridge system line"), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun unknownMsgtypeWithNoBodyFallsBackToGeneric() {
        val event = messageEvent(msgtype = "m.some.future.type", body = null)
        assertEquals(NotificationBody.Text("Nuovo messaggio"), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun textLongerThan200CharsIsTruncatedToExactly200() {
        val longBody = "a".repeat(250)
        val result = MessaggiNotifier.notificationBodyFor(messageEvent(msgtype = "m.text", body = longBody)) as NotificationBody.Text
        assertEquals(200, result.text.length)
        assertEquals("a".repeat(200), result.text)
    }

    @Test fun imageShowsThePhotoLabel() {
        val event = messageEvent(msgtype = "m.image", body = "IMG-20261110-WA0001.jpg")
        assertEquals(NotificationBody.Localized(R.string.media_photo), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun videoShowsTheVideoLabel() {
        val event = messageEvent(msgtype = "m.video", body = "VID-20261110-WA0001.mp4")
        assertEquals(NotificationBody.Localized(R.string.media_video), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun voiceNoteIsDistinguishedFromPlainAudio() {
        val event = messageEvent(msgtype = "m.audio", body = "PTT-20261110-WA0001.ogg") {
            putJsonObject("org.matrix.msc3245.voice") {}
        }
        assertEquals(NotificationBody.Localized(R.string.media_voice), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun plainAudioWithoutTheVoiceMarkerShowsTheAudioLabel() {
        val event = messageEvent(msgtype = "m.audio", body = "canzone.mp3")
        assertEquals(NotificationBody.Localized(R.string.media_audio), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun fileWithANonBlankBodyShowsTheFilename() {
        val event = messageEvent(msgtype = "m.file", body = "documento.pdf")
        assertEquals(NotificationBody.Text("📎 documento.pdf"), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun fileWithALongFilenameIsTruncated() {
        val longName = "a".repeat(250) + ".pdf"
        val result = MessaggiNotifier.notificationBodyFor(messageEvent(msgtype = "m.file", body = longName)) as NotificationBody.Text
        // "📎 " (2 chars + space) + 200 chars of the (truncated) filename.
        assertEquals("📎 " + "a".repeat(200), result.text)
    }

    @Test fun fileWithABlankBodyFallsBackToTheGenericFileLabel() {
        val event = messageEvent(msgtype = "m.file", body = "")
        assertEquals(NotificationBody.Localized(R.string.media_file), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun fileWithNoBodyFallsBackToTheGenericFileLabel() {
        val event = messageEvent(msgtype = "m.file", body = null)
        assertEquals(NotificationBody.Localized(R.string.media_file), MessaggiNotifier.notificationBodyFor(event))
    }

    // Bug fix: "📎 " with no name — same root cause as the file bubble showing plainly "File"
    // (see [io.github.enricof64.eri.messaggi.domain.ChatMessage.fileDisplayName]'s own doc): a
    // live bridge can leave `body` generic/blank while `content.filename` carries the real name.

    @Test fun filePrefersTheRealFilenameFieldOverABlankBody() {
        val event = messageEvent(msgtype = "m.file", body = "File") { put("filename", "fattura.pdf") }
        assertEquals(NotificationBody.Text("📎 fattura.pdf"), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun fileFallsBackToBodyWhenFilenameIsAbsent() {
        val event = messageEvent(msgtype = "m.file", body = "contratto.pdf")
        assertEquals(NotificationBody.Text("📎 contratto.pdf"), MessaggiNotifier.notificationBodyFor(event))
    }

    @Test fun locationShowsTheLocationLabel() {
        val event = messageEvent(msgtype = "m.location", body = "Location: 45.00000, 7.00000")
        assertEquals(NotificationBody.Localized(R.string.media_location), MessaggiNotifier.notificationBodyFor(event))
    }

    // ── formatName (bug fix: group notifications now resolve a per-sender name too, reusing this
    // same function rather than a second one — see MessaggiNotifier's own doc) ────────────────────

    @Test fun formatNameStripsTheBridgeSuffixAndKeepsANonPhoneNameAsIs() {
        assertEquals("Edo", MessaggiNotifier.formatName("Edo (WA)") { null })
    }

    @Test fun formatNameFallsBackToGenericTitleForABlankName() {
        assertEquals("ERI Message", MessaggiNotifier.formatName("   ") { null })
    }

    @Test fun formatNameResolvesAPhoneShapedNameThroughTheContactResolver() {
        // Placeholder number, same documentation-style fixture `PhoneNumbers.kt`'s own class doc uses.
        assertEquals("Edo", MessaggiNotifier.formatName("+33 6 39 98 00 01") { "Edo" })
    }

    @Test fun formatNameFallsBackToTheRawPhoneWhenTheResolverHasNothing() {
        val raw = "+33639980001"
        assertEquals(raw, MessaggiNotifier.formatName(raw) { null })
    }

    // ── resolveNotificationIdentity (bug fix: "mostra solo il nome del gruppo, non chi ha
    // scritto" — WhatsApp/Element show WHO sent a group message, this did not). Fictional
    // placeholder MXIDs/names only, same convention as this module's own Compose previews. ──────

    private val self = "@alex:matrix.example.org"
    private val edo = "@edo:matrix.example.org"
    private val fra = "@fra:matrix.example.org"

    @Test fun groupRoomResolvesTheActualSenderNameAndAvatarFromTheMemberList() {
        val members = mapOf(
            self to JoinedMember(displayName = "Alex"),
            edo to JoinedMember(displayName = "Edo", avatarUrl = "mxc://matrix.example.org/edoAvatar"),
            fra to JoinedMember(displayName = "Fra"),
        )
        val identity = MessaggiNotifier.resolveNotificationIdentity(
            roomName = "Regali", members = members, selfUserId = self, senderMxid = edo, resolveContact = { null },
        )
        assertEquals("Regali", identity.title)
        assertTrue(identity.isGroup)
        assertEquals("Edo", identity.senderName)
        assertEquals("mxc://matrix.example.org/edoAvatar", identity.senderAvatarMxc)
    }

    @Test fun oneOnOneRoomHasNoSeparateConversationTitleAndTheSenderIsTheRoomTitle() {
        // No `m.room.name` (this app's two bridges are not expected to set one for a 1:1 portal —
        // see the function's own doc): the sender IS the room's "other DM member" title, same string.
        val members = mapOf(
            self to JoinedMember(displayName = "Alex"),
            edo to JoinedMember(displayName = "Edo", avatarUrl = "mxc://matrix.example.org/edoAvatar"),
        )
        val identity = MessaggiNotifier.resolveNotificationIdentity(
            roomName = null, members = members, selfUserId = self, senderMxid = edo, resolveContact = { null },
        )
        assertEquals("Edo", identity.title)
        assertFalse(identity.isGroup)
        assertEquals(identity.title, identity.senderName)
        assertEquals("mxc://matrix.example.org/edoAvatar", identity.senderAvatarMxc)
    }

    @Test fun aNamedDmPortalIsNotMislabelledAsAGroup() {
        // Defends against a bridge ever naming a 1:1 portal after its own contact (e.g.
        // mautrix's `private_chat_portal_meta`) — without this guard, a plain `roomName != null`
        // check would double-label a 1:1 as "Edo: Edo" instead of just "Edo".
        val members = mapOf(
            self to JoinedMember(displayName = "Alex"),
            edo to JoinedMember(displayName = "Edo (WA)", avatarUrl = "mxc://matrix.example.org/edoAvatar"),
        )
        val identity = MessaggiNotifier.resolveNotificationIdentity(
            roomName = "Edo (WA)", members = members, selfUserId = self, senderMxid = edo, resolveContact = { null },
        )
        assertEquals("Edo", identity.title)
        assertFalse(identity.isGroup)
        assertEquals("Edo", identity.senderName)
    }

    @Test fun aBridgeBotJoinedBeforeTheRealContactDoesNotCorruptTheSenderName() {
        // The pre-existing "other DM member" fallback (unchanged by this fix) is a plain
        // `firstOrNull`, so it can pick whichever member is listed first — bot or ghost included.
        // [senderName] does NOT inherit that risk: it looks the ACTUAL sender up directly by
        // MXID, never by position in the map.
        val members = mapOf(
            "@whatsappbot:matrix.example.org" to JoinedMember(displayName = "WhatsApp bridge bot"),
            self to JoinedMember(displayName = "Alex"),
            edo to JoinedMember(displayName = "Edo", avatarUrl = "mxc://matrix.example.org/edoAvatar"),
        )
        val identity = MessaggiNotifier.resolveNotificationIdentity(
            roomName = null, members = members, selfUserId = self, senderMxid = edo, resolveContact = { null },
        )
        assertEquals("Edo", identity.senderName)
        assertFalse(identity.isGroup)
    }

    @Test fun unknownSenderGracefullyFallsBackToTheTitleWithNoAvatarToTry() {
        // A race/bridge quirk: the pushed event's sender isn't (yet) in the joined-members
        // snapshot — never crash, never show a raw MXID, just degrade to the room's own title.
        // `isGroup` also falls back to `false` here: with no resolved sender to compare against
        // the title, there is no positive evidence of a second person to show separately — the
        // notification still reads fine (sender name == title), just without the
        // conversationTitle/sender-prefix group layout.
        val members = mapOf(self to JoinedMember(displayName = "Alex"), edo to JoinedMember(displayName = "Edo"))
        val identity = MessaggiNotifier.resolveNotificationIdentity(
            roomName = "Regali", members = members, selfUserId = self, senderMxid = "@ghost:matrix.example.org", resolveContact = { null },
        )
        assertEquals("Regali", identity.senderName)
        assertFalse(identity.isGroup)
        assertNull(identity.senderAvatarMxc)
    }

    @Test fun noMemberDataAtAllStillFallsBackToTheGenericTitleNotACrash() {
        // Both `roomName()` and `joinedMembers()` failed/returned nothing (see `show()`'s own
        // `runCatching` around each) — the generic title/sender, never a crash.
        val identity = MessaggiNotifier.resolveNotificationIdentity(
            roomName = null, members = emptyMap(), selfUserId = self, senderMxid = null, resolveContact = { null },
        )
        assertEquals("ERI Message", identity.title)
        assertFalse(identity.isGroup)
        assertEquals("ERI Message", identity.senderName)
        assertNull(identity.senderAvatarMxc)
    }

    // ── circularAlphaMask (round-avatar round: Element shows a perfectly circular photo, some
    // OEMs — this app's own Fold test device included — don't auto-crop a square large icon for
    // us). Kept entirely free of `android.graphics.Bitmap` so this runs as a plain JVM test with
    // no Robolectric (this module deliberately has none — see MessaggiNotifier's own class doc):
    // a bare `IntArray` in Bitmap.getPixels/setPixels' own row-major layout, pixel-sampled at the
    // four corners and the exact center rather than a full image diff. ──────────────────────────

    @Test fun circularMaskKeepsTheExactCenterPixelFullyOpaque() {
        val side = 5 // odd: one unambiguous center pixel, index (2,2).
        val opaqueWhite = 0xFFFFFFFF.toInt()
        val pixels = IntArray(side * side) { opaqueWhite }
        val masked = MessaggiNotifier.circularAlphaMask(pixels, side)
        val centerIndex = 2 * side + 2
        assertEquals(opaqueWhite, masked[centerIndex])
    }

    @Test fun circularMaskZeroesAlphaAtAllFourCorners() {
        val side = 5
        val opaqueWhite = 0xFFFFFFFF.toInt()
        val pixels = IntArray(side * side) { opaqueWhite }
        val masked = MessaggiNotifier.circularAlphaMask(pixels, side)
        val corners = listOf(0, side - 1, (side - 1) * side, side * side - 1) // TL, TR, BL, BR.
        for (corner in corners) {
            assertEquals(0, masked[corner] and 0xFF000000.toInt(), "corner index $corner should be fully transparent")
        }
    }

    @Test fun circularMaskNeverTouchesTheColorChannelsOfAKeptPixel() {
        // Only alpha changes — RGB of a pixel the mask keeps must survive byte for byte.
        val side = 5
        val distinctiveColor = 0xFF123456.toInt()
        val pixels = IntArray(side * side) { distinctiveColor }
        val masked = MessaggiNotifier.circularAlphaMask(pixels, side)
        val centerIndex = 2 * side + 2
        assertEquals(distinctiveColor, masked[centerIndex])
    }

    @Test fun circularMaskIsANoOpForANonPositiveSide() {
        // Defensive only ([MessaggiNotifier] never calls this with one) — must not crash/divide
        // by zero on a malformed call.
        val pixels = intArrayOf(0xFFFFFFFF.toInt())
        assertEquals(pixels.toList(), MessaggiNotifier.circularAlphaMask(pixels, 0).toList())
    }

    // ── findActive (history round's pure seam for "is there already an active notification for
    // this room" — tested with a fake id-bearing item instead of a real `StatusBarNotification`,
    // same Robolectric-free reasoning as circularAlphaMask above). ───────────────────────────────

    private data class FakeActive(val id: Int, val label: String)

    @Test fun findActiveReturnsTheMatchingItemById() {
        val active = listOf(FakeActive(5, "a"), FakeActive(6, "b"))
        assertEquals(FakeActive(5, "a"), MessaggiNotifier.findActive(5, active) { it.id })
    }

    @Test fun findActiveReturnsNullWhenNothingMatches() {
        val active = listOf(FakeActive(5, "a"))
        assertNull(MessaggiNotifier.findActive(9, active, FakeActive::id))
    }

    @Test fun findActiveReturnsNullForAnEmptyList() {
        assertNull(MessaggiNotifier.findActive<FakeActive>(5, emptyList()) { it.id })
    }

    // ── notificationActionFrom (actions round: "Segna come letto" / "Risposta rapida" — the pure
    // core [MessaggiNotificationActionReceiver] hands plain extras off to, see its own doc).
    // Fictional placeholder room/event ids only. ──────────────────────────────────────────────────

    @Test fun markReadActionCarriesTheRoomAndEventId() {
        val action = MessaggiNotifier.notificationActionFrom(
            action = MessaggiNotifier.ACTION_MARK_READ, roomId = "!room:example.org", lastEventId = "\$event1", replyText = null,
        )
        assertEquals(MessaggiNotifier.NotificationAction.MarkRead("!room:example.org", "\$event1"), action)
    }

    @Test fun markReadActionWithNoEventIdStillResolves() {
        // Pre-existing notifications (posted before this round shipped) never had the event-id
        // extra at all — "mark as read" must still clear them (see MessaggiNotificationActionReceiver.handleMarkRead).
        val action = MessaggiNotifier.notificationActionFrom(
            action = MessaggiNotifier.ACTION_MARK_READ, roomId = "!room:example.org", lastEventId = null, replyText = null,
        )
        assertEquals(MessaggiNotifier.NotificationAction.MarkRead("!room:example.org", null), action)
    }

    @Test fun markReadActionWithABlankRoomIdResolvesToNull() {
        assertNull(MessaggiNotifier.notificationActionFrom(MessaggiNotifier.ACTION_MARK_READ, "   ", null, null))
    }

    @Test fun markReadActionWithNoRoomIdResolvesToNull() {
        assertNull(MessaggiNotifier.notificationActionFrom(MessaggiNotifier.ACTION_MARK_READ, null, "\$event1", null))
    }

    @Test fun quickReplyActionCarriesTheTrimmedReplyText() {
        val action = MessaggiNotifier.notificationActionFrom(
            action = MessaggiNotifier.ACTION_QUICK_REPLY, roomId = "!room:example.org", lastEventId = null, replyText = "  ci vediamo alle 18?  ",
        )
        assertEquals(MessaggiNotifier.NotificationAction.QuickReply("!room:example.org", "ci vediamo alle 18?", null), action)
    }

    @Test fun quickReplyActionAlsoCarriesTheLastEventId() {
        // So a FAILED send can still re-attach "mark as read" to the last known incoming event on
        // the re-posted notification — FLAG_UPDATE_CURRENT replaces a PendingIntent's extras
        // wholesale rather than merging them, so this has to ride along explicitly (see
        // NotificationAction.QuickReply's own doc).
        val action = MessaggiNotifier.notificationActionFrom(
            action = MessaggiNotifier.ACTION_QUICK_REPLY, roomId = "!room:example.org", lastEventId = "\$event1", replyText = "ok",
        )
        assertEquals(MessaggiNotifier.NotificationAction.QuickReply("!room:example.org", "ok", "\$event1"), action)
    }

    @Test fun quickReplyActionWithBlankTextResolvesToNull() {
        // Nothing useful was typed — the receiver should do nothing, not send an empty message.
        assertNull(MessaggiNotifier.notificationActionFrom(MessaggiNotifier.ACTION_QUICK_REPLY, "!room:example.org", null, "   "))
    }

    @Test fun quickReplyActionWithNoReplyTextResolvesToNull() {
        assertNull(MessaggiNotifier.notificationActionFrom(MessaggiNotifier.ACTION_QUICK_REPLY, "!room:example.org", null, null))
    }

    @Test fun unknownActionStringResolvesToNull() {
        // A stale/foreign PendingIntent somehow reaching this receiver — never guess at it.
        assertNull(MessaggiNotifier.notificationActionFrom("some.other.action", "!room:example.org", null, "hello"))
    }

    @Test fun nullActionStringResolvesToNull() {
        assertNull(MessaggiNotifier.notificationActionFrom(null, "!room:example.org", null, "hello"))
    }

    // ── extendOrStart (history round's "extract vs fresh" branching, factored out of
    // messagingStyleFor/updateAfterReply so it is testable with plain fakes instead of a real
    // StatusBarNotification/MessagingStyle — same Robolectric-free reasoning as above). ──────────

    @Test fun extendOrStartUsesFreshWhenThereIsNoActiveItem() {
        var freshCalls = 0
        val result = MessaggiNotifier.extendOrStart<String, String>(null, { "extracted" }) { freshCalls++; "fresh" }
        assertEquals("fresh", result)
        assertEquals(1, freshCalls)
    }

    @Test fun extendOrStartUsesFreshWhenExtractionItselfReturnsNull() {
        // The active item exists but extraction from it found nothing usable (e.g. a notification
        // that was never built with a MessagingStyle) — still must fall back, not crash/return null.
        var freshCalls = 0
        val result = MessaggiNotifier.extendOrStart<String, String>("active", { null }) { freshCalls++; "fresh" }
        assertEquals("fresh", result)
        assertEquals(1, freshCalls)
    }

    @Test fun extendOrStartReturnsTheExtractedInstanceWhenThereIsOne() {
        var freshCalls = 0
        val extracted = "extracted-style"
        val result = MessaggiNotifier.extendOrStart<String, String>("active", { extracted }) { freshCalls++; "fresh" }
        assertEquals(extracted, result)
        assertEquals(0, freshCalls)
    }

    // ── dispatch (actions round: wires a decided NotificationAction to the right handler with
    // the right arguments — tested with fake recording lambdas instead of a real receiver). ─────

    @Test fun dispatchRunsOnlyTheMarkReadHandlerForAMarkReadAction() = runTest {
        var markReadCall: Pair<String, String?>? = null
        var replyCalled = false
        MessaggiNotifier.dispatch(
            MessaggiNotifier.NotificationAction.MarkRead("!room:example.org", "\$event1"),
            onMarkRead = { roomId, lastEventId -> markReadCall = roomId to lastEventId },
            onReply = { _, _, _ -> replyCalled = true },
        )
        assertEquals("!room:example.org" to "\$event1", markReadCall)
        assertFalse(replyCalled)
    }

    @Test fun dispatchRunsOnlyTheReplyHandlerForAQuickReplyAction() = runTest {
        var replyCall: Triple<String, String, String?>? = null
        var markReadCalled = false
        MessaggiNotifier.dispatch(
            MessaggiNotifier.NotificationAction.QuickReply("!room:example.org", "ciao", "\$event1"),
            onMarkRead = { _, _ -> markReadCalled = true },
            onReply = { roomId, text, lastEventId -> replyCall = Triple(roomId, text, lastEventId) },
        )
        assertEquals(Triple("!room:example.org", "ciao", "\$event1"), replyCall)
        assertFalse(markReadCalled)
    }

    // ── sendQuickReply (actions round's pure-ish core of the quick-reply network call — a fake
    // `send` lambda stands in for the real MatrixApi.sendText call, no Context/network needed).──

    @Test fun sendQuickReplyFailsImmediatelyWithNoSendLambdaAtAll() = runTest {
        // "not signed in" (no session/token) — must never be mistaken for success.
        val outcome = MessaggiNotifier.sendQuickReply(send = null, timeoutMs = 1_000L)
        assertEquals(MessaggiNotifier.ReplyOutcome.Failed, outcome)
    }

    @Test fun sendQuickReplyReturnsSentWithTheNewEventIdOnSuccess() = runTest {
        val outcome = MessaggiNotifier.sendQuickReply(send = { "\$newEvent" }, timeoutMs = 1_000L)
        assertEquals(MessaggiNotifier.ReplyOutcome.Sent("\$newEvent"), outcome)
    }

    @Test fun sendQuickReplyFailsWhenTheSendLambdaThrows() = runTest {
        val outcome = MessaggiNotifier.sendQuickReply(send = { error("offline") }, timeoutMs = 1_000L)
        assertEquals(MessaggiNotifier.ReplyOutcome.Failed, outcome)
    }

    @Test fun sendQuickReplyFailsOnTimeout() = runTest {
        // Virtual time (runTest): the send lambda never finishes within the given timeout.
        val outcome = MessaggiNotifier.sendQuickReply(send = { delay(10_000L); "\$neverGetsHere" }, timeoutMs = 1_000L)
        assertEquals(MessaggiNotifier.ReplyOutcome.Failed, outcome)
    }
}
