package io.github.enricof64.eri.messaggi.push

import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.JoinedMember
import io.github.enricof64.eri.messaggi.data.MatrixEvent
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
        assertEquals("ERI Messaggi", MessaggiNotifier.formatName("   ") { null })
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

    private val self = "@enrico:matrix.example.org"
    private val edo = "@edo:matrix.example.org"
    private val fra = "@fra:matrix.example.org"

    @Test fun groupRoomResolvesTheActualSenderNameAndAvatarFromTheMemberList() {
        val members = mapOf(
            self to JoinedMember(displayName = "Enrico"),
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
            self to JoinedMember(displayName = "Enrico"),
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
            self to JoinedMember(displayName = "Enrico"),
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
            self to JoinedMember(displayName = "Enrico"),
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
        val members = mapOf(self to JoinedMember(displayName = "Enrico"), edo to JoinedMember(displayName = "Edo"))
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
        assertEquals("ERI Messaggi", identity.title)
        assertFalse(identity.isGroup)
        assertEquals("ERI Messaggi", identity.senderName)
        assertNull(identity.senderAvatarMxc)
    }
}
