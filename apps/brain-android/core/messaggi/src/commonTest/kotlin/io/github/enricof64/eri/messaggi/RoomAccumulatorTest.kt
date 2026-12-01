// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.JoinedRoom
import io.github.enricof64.eri.messaggi.data.MatrixEvent
import io.github.enricof64.eri.messaggi.data.SyncResponse
import io.github.enricof64.eri.messaggi.data.SyncRooms
import io.github.enricof64.eri.messaggi.data.Timeline
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.MessageReaction
import io.github.enricof64.eri.messaggi.domain.RoomAccumulator
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * Shapes below are synthetic, modelled on the real `/sync` wire format that a
 * mautrix-whatsapp/mautrix-gmessages bridge on a Matrix homeserver sends (no
 * real room ids, names or numbers — those never leave the server, see the
 * repo's privacy rules). The facts that matter and were verified against a
 * live server (2026-11-09):
 * - a bridged *portal* room carries an `m.bridge` state event with a
 *   `protocol.id`; a bridge's own 1:1 management room never does;
 * - an account's own space ALSO carries `m.bridge` with that same
 *   `protocol.id` — its `com.beeper.room_type(.v2)` is
 *   `"personal_filtering_space"`, which a WhatsApp *community* space never has
 *   (that one is just `"space"`);
 * - a community is its own independent top-level space, never nested under
 *   the account space via `m.space.child` (checked directly in Postgres).
 */
class RoomAccumulatorTest {
    private val me = "@example-me:example.org"

    @Test fun excludesManagementRoomsWithNoBridgeStateEvent() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val rooms = acc.rooms()
        assertEquals(1, rooms.size)
        assertEquals("!portal:example.org", rooms.first().roomId)
    }

    @Test fun readsSourceFromBridgeProtocolId() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WHATSAPP_AND_GMESSAGES))
        val bySource = acc.rooms().associateBy { it.source }
        assertEquals(RoomSource.WHATSAPP, acc.rooms().first { it.roomId == "!wa:example.org" }.source)
        assertEquals(RoomSource.SMS_RCS, acc.rooms().first { it.roomId == "!sms:example.org" }.source)
        assertTrue(bySource.containsKey(RoomSource.WHATSAPP))
        assertTrue(bySource.containsKey(RoomSource.SMS_RCS))
    }

    @Test fun sortsRoomsNewestFirstAcrossSources() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WHATSAPP_AND_GMESSAGES))
        val order = acc.rooms().map { it.roomId }
        assertEquals(listOf("!sms:example.org", "!wa:example.org"), order)
    }

    @Test fun incrementalSyncMergesIntoExistingRoom() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_INCREMENTAL_NEW_MESSAGE))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals("how are you?", room.lastMessage?.body)
        assertEquals(2, acc.messagesFor("!portal:example.org").size)
    }

    @Test fun myOwnMessageIsMarkedMine() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val first = acc.messagesFor("!portal:example.org").first()
        assertTrue(first.mine)
    }

    @Test fun duplicateEventAcrossOverlappingSyncsIsNotDoubled() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        // The same batch applied twice (e.g. a retried request): no duplicate message.
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        assertEquals(1, acc.messagesFor("!portal:example.org").size)
    }

    @Test fun unknownProtocolFallsBackToOther() {
        assertEquals(RoomSource.OTHER, RoomSource.fromProtocolId("telegram"))
        assertEquals(RoomSource.OTHER, RoomSource.fromProtocolId(null))
    }

    @Test fun editFoldsIntoOriginalMessageInstedOfAppendingAnother() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_EDIT_OF_FIRST_MESSAGE))
        val messages = acc.messagesFor("!portal:example.org")
        assertEquals(1, messages.size)
        assertEquals("corrected text", messages.first().body)
        assertTrue(messages.first().edited)
    }

    @Test fun imageMessageCarriesUrlAndDimensions() {
        // P1 (media round): shapes below are modelled on a real `m.image` sampled live from this
        // homeserver, 2026-11-09 (sanitized: fake mxc id, no real filename/content) —
        // `{"h":582,"mimetype":"image/jpeg","size":102146,"w":932}`.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val image = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$img1", originServerTs = 2000,
            content = buildJsonObject {
                put("msgtype", "m.image")
                put("body", "image.jpg")
                put("url", "mxc://example.org/fakeMediaId1")
                putJsonObject("info") { put("mimetype", "image/jpeg"); put("size", 102146L); put("w", 932); put("h", 582) }
            },
        )
        acc.prependHistory("!portal:example.org", listOf(image), nextToken = null, acc.generationOf("!portal:example.org"))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$img1" }
        assertEquals("mxc://example.org/fakeMediaId1", msg.mediaUrl)
        assertEquals("image/jpeg", msg.mediaMimeType)
        assertEquals(102146L, msg.mediaSizeBytes)
        assertEquals(932, msg.mediaWidth)
        assertEquals(582, msg.mediaHeight)
    }

    @Test fun fileMessageCarriesFilenameMimetypeAndSize() {
        // Restyle stage 3, Part B point 3: before this round, incoming `m.file` was never
        // individually verified — it turns out [RoomAccumulator.addOrEditMessage] already read
        // `msgtype`/`url`/`info` generically for ANY message, so this is a regression test
        // locking that in, not a new code path. [ChatMessage.body] doubles as the filename, same
        // as `mediaMessageContent` sets on the way out (see that function's own doc).
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val file = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$file1", originServerTs = 2000,
            content = buildJsonObject {
                put("msgtype", "m.file")
                put("body", "contratto.pdf")
                put("filename", "contratto.pdf")
                put("url", "mxc://example.org/fakeMediaId9")
                putJsonObject("info") { put("mimetype", "application/pdf"); put("size", 204800L) }
            },
        )
        acc.prependHistory("!portal:example.org", listOf(file), nextToken = null, acc.generationOf("!portal:example.org"))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$file1" }
        assertEquals("m.file", msg.msgtype)
        assertEquals("contratto.pdf", msg.body)
        assertEquals("mxc://example.org/fakeMediaId9", msg.mediaUrl)
        assertEquals("application/pdf", msg.mediaMimeType)
        assertEquals(204800L, msg.mediaSizeBytes)
    }

    @Test fun voiceMessageCarriesDurationAndTheVoiceMarker() {
        // Modelled on a real voice-note `m.audio` on this homeserver (the `m.new_content` of an
        // edit, which is how the bridge finalizes an upload — see RoomAccumulator's own doc on
        // why the edit path copies these same fields).
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val audio = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$aud1", originServerTs = 2000,
            content = buildJsonObject {
                put("msgtype", "m.audio")
                put("body", "")
                put("url", "mxc://example.org/fakeMediaId2")
                putJsonObject("info") { put("mimetype", "audio/ogg; codecs=opus"); put("size", 68431L); put("duration", 27000L) }
                putJsonObject("org.matrix.msc3245.voice") {}
            },
        )
        acc.prependHistory("!portal:example.org", listOf(audio), nextToken = null, acc.generationOf("!portal:example.org"))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$aud1" }
        assertEquals(27000L, msg.mediaDurationMillis)
        assertTrue(msg.mediaIsVoice)
    }

    @Test fun locationMessageCarriesGeoUri() {
        // Modelled on the SHAPE of a real incoming WhatsApp location on this homeserver (the
        // coordinates below are placeholders, never the real ones): `geo_uri` is exactly what
        // `MatrixSyncEngine.sendLocation`/`locationMessageContent` build on the way out too.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val location = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$loc1", originServerTs = 2000,
            content = buildJsonObject {
                put("msgtype", "m.location")
                put("body", "Location: 45.12345, 7.65432") // privacy-guard: allow (invented coordinates)
                put("geo_uri", "geo:45.12345,7.65432") // privacy-guard: allow (invented coordinates)
            },
        )
        acc.prependHistory("!portal:example.org", listOf(location), nextToken = null, acc.generationOf("!portal:example.org"))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$loc1" }
        assertEquals("geo:45.12345,7.65432", msg.geoUri) // privacy-guard: allow (invented coordinates)
    }

    @Test fun editOfAVoiceNotePreservesMediaFieldsNotRepeatedInTheEdit() {
        // The edit path must `?:` onto the existing media fields, never flatly overwrite them: a
        // hypothetical caption-only edit carries no `url`/`info` at all, and must not blank out
        // the original media — see RoomAccumulator.addOrEditMessage's own doc.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val audio = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$aud2", originServerTs = 2000,
            content = buildJsonObject {
                put("msgtype", "m.audio")
                put("body", "")
                put("url", "mxc://example.org/fakeMediaId3")
                putJsonObject("info") { put("mimetype", "audio/ogg; codecs=opus"); put("duration", 5000L) }
                putJsonObject("org.matrix.msc3245.voice") {}
            },
        )
        acc.prependHistory("!portal:example.org", listOf(audio), nextToken = null, acc.generationOf("!portal:example.org"))
        val captionOnlyEdit = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$edit2", originServerTs = 2500,
            content = buildJsonObject {
                put("msgtype", "m.text")
                put("body", "* edited caption")
                put("m.new_content", buildJsonObject { put("msgtype", "m.text"); put("body", "edited caption") })
                put("m.relates_to", buildJsonObject { put("rel_type", "m.replace"); put("event_id", "\$aud2") })
            },
        )
        acc.prependHistory("!portal:example.org", listOf(captionOnlyEdit), nextToken = null, acc.generationOf("!portal:example.org"))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$aud2" }
        assertEquals("edited caption", msg.body)
        assertEquals("mxc://example.org/fakeMediaId3", msg.mediaUrl)
        assertEquals(5000L, msg.mediaDurationMillis)
        assertTrue(msg.mediaIsVoice)
    }

    @Test fun redactionRemovesTheTargetMessage() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_REDACTS_FIRST_MESSAGE))
        assertEquals(0, acc.messagesFor("!portal:example.org").size)
    }

    private fun reactionEvent(eventId: String, targetEventId: String, key: String, sender: String = "@example-me:example.org", ts: Long = 1200) =
        MatrixEvent(
            type = "m.reaction", sender = sender, eventId = eventId, originServerTs = ts,
            content = buildJsonObject {
                putJsonObject("m.relates_to") {
                    put("rel_type", "m.annotation")
                    put("event_id", targetEventId)
                    put("key", key)
                }
            },
        )

    private fun syncWithTimelineEvents(roomId: String, nextBatch: String, events: List<MatrixEvent>) =
        SyncResponse(nextBatch = nextBatch, rooms = SyncRooms(join = mapOf(roomId to JoinedRoom(timeline = Timeline(events = events)))))

    // Feature request: `m.reaction` support — the aggregation [RoomAccumulator.messagesFor] folds
    // `RoomState.reactions` into on every read (see [MessageReaction]'s own doc).
    @Test fun reactionAggregatesWithSenderCountAndMineFlag() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(syncWithTimelineEvents("!portal:example.org", "s2", listOf(reactionEvent("\$r1", "\$1", "👍"))))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$1" }
        assertEquals(listOf(MessageReaction("👍", 1, mine = true)), msg.reactions)
    }

    @Test fun duplicateReactionEventAcrossOverlappingSyncsIsNotDoubleCounted() {
        // Same reasoning as [duplicateEventAcrossOverlappingSyncsIsNotDoubled] for a plain
        // message, just for a reaction: a retried/replayed batch carrying the exact same
        // `m.reaction` event id must not inflate [MessageReaction.count].
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val sync = syncWithTimelineEvents("!portal:example.org", "s2", listOf(reactionEvent("\$r1", "\$1", "👍")))
        acc.applySync(sync)
        acc.applySync(sync)
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$1" }
        assertEquals(listOf(MessageReaction("👍", 1, mine = true)), msg.reactions)
    }

    @Test fun retractingAReactionByRedactingItRemovesItFromTheAggregation() {
        // Matrix retracts a reaction by redacting the ORIGINAL `m.reaction` event, never by
        // sending a new one — see [MessageReaction]'s own doc.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(syncWithTimelineEvents("!portal:example.org", "s2", listOf(reactionEvent("\$r1", "\$1", "👍"))))
        val redaction = MatrixEvent(type = "m.room.redaction", sender = me, eventId = "\$r1-redact", originServerTs = 1300, redacts = "\$r1", content = buildJsonObject {})
        acc.applySync(syncWithTimelineEvents("!portal:example.org", "s3", listOf(redaction)))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$1" }
        assertTrue(msg.reactions.isEmpty())
    }

    @Test fun aReactionOnAMessageNotYetKnownLocallyStillAggregatesOnceThatMessageArrivesViaBackfill() {
        // The realistic ordering for an older message: its reaction can arrive over `/sync`
        // BEFORE the message itself is ever backfilled (`loadOlder`/`prependHistory`) — the
        // aggregation must not be gated on the target already being a known message (see
        // [RoomAccumulator.putReaction]'s own doc).
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(syncWithTimelineEvents("!portal:example.org", "s2", listOf(reactionEvent("\$r2", "\$old", "❤"))))
        assertTrue(acc.messagesFor("!portal:example.org").none { it.eventId == "\$old" })

        val oldMessage = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$old", originServerTs = 100,
            content = buildJsonObject { put("msgtype", "m.text"); put("body", "an older message") },
        )
        acc.prependHistory("!portal:example.org", listOf(oldMessage), nextToken = null, acc.generationOf("!portal:example.org"))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$old" }
        assertEquals(listOf(MessageReaction("❤", 1, mine = true)), msg.reactions)
    }

    @Test fun myReactionEventIdFindsTheExactEventToRetractAndForgetsItAfterRetracting() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.addReactionLocally("!portal:example.org", "\$1", "👍", me, "\$local-r1")
        assertEquals("\$local-r1", acc.myReactionEventId("!portal:example.org", "\$1", "👍"))
        acc.removeReactionLocally("!portal:example.org", "\$1", "👍", me)
        assertNull(acc.myReactionEventId("!portal:example.org", "\$1", "👍"))
    }

    @Test fun reactionSurvivesDrainDirtyAndRestoreAndCanStillBeRetractedAfterwards() {
        // The only thing that proves `reactionIndex` (not just `RoomState.reactions`) is correctly
        // rebuilt in `restore`: a toggle-off after a process restart has to find the right event
        // id to redact from state that was never replayed through `putReaction` live.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.addReactionLocally("!portal:example.org", "\$1", "👍", me, "\$local-r2")
        val exported = acc.drainDirty()

        val restored = RoomAccumulator(me)
        restored.restore(exported)
        val msg = restored.messagesFor("!portal:example.org").first { it.eventId == "\$1" }
        assertEquals(listOf(MessageReaction("👍", 1, mine = true)), msg.reactions)

        restored.removeReactionLocally("!portal:example.org", "\$1", "👍", me)
        val msgAfterRetract = restored.messagesFor("!portal:example.org").first { it.eventId == "\$1" }
        assertTrue(msgAfterRetract.reactions.isEmpty())
    }

    @Test fun categoriesAreDiscoveredFromAccountSpaceChildRelations() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_ACCOUNT_SPACE))
        assertEquals(listOf(ChatCategory("WhatsApp (+00 account)", "+00 account", RoomSource.WHATSAPP)), acc.categories())
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals(setOf(ChatCategory("WhatsApp (+00 account)", "+00 account", RoomSource.WHATSAPP)), room.categories)
    }

    @Test fun aSpaceNeverShowsUpAsAFakeChatRow() {
        // P3 fix: every space (account AND community) carries `m.bridge` with a `protocol.id`
        // too, which the old `isPortal` check alone could not tell apart from a real portal.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_ACCOUNT_SPACE))
        val ids = acc.rooms().map { it.roomId }
        assertFalse(ids.contains("!space:example.org"))
        assertEquals(listOf("!portal:example.org"), ids)
    }

    @Test fun aCommunitySpaceNeverBecomesAFilterCategory() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_ACCOUNT_SPACE))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_COMMUNITY_SPACE))
        val categoryIds = acc.categories().map { it.id }
        assertFalse(categoryIds.contains("Example Community"))
        // the account space discovered earlier is still the only one.
        assertEquals(listOf("WhatsApp (+00 account)"), categoryIds)
        // the community's own chat is not a fake chat row either, and has no category.
        val communityChat = acc.rooms().first { it.roomId == "!community-chat:example.org" }
        assertTrue(communityChat.categories.isEmpty())
    }

    @Test fun everySmsRcsLoginCollapsesOntoOneSharedCategory() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_TWO_SMS_RCS_LOGINS))
        val smsRcs = acc.categories().filter { it.source == RoomSource.SMS_RCS }
        assertEquals(1, smsRcs.size)
        assertEquals("SMS/RCS", smsRcs.first().label)
    }

    @Test fun displayNameFallsBackToOtherMemberWhenNoRoomNameIsSet() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_NO_ROOM_NAME))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals("Contact display name", room.displayName)
    }

    @Test fun displayNameNeverFallsBackToARawMxidOrTheRoomId() {
        // A portal the bridge marked but never named and never sent membership for yet (a real,
        // if rare, race between a brand-new room's `m.bridge` event and its member list) — must
        // never show "!portal:example.org" nor any "@..." MXID (P3 punch list point 7).
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PORTAL_WITH_NO_MEMBERS))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertFalse(room.displayName.startsWith("!"))
        assertFalse(room.displayName.startsWith("@"))
    }

    @Test fun ownWhatsappGhostMessageIsDisplayedAsMine() {
        // P3 feedback bug: a handful of portals still land the owner's own WhatsApp-sent messages on
        // a ghost of his own number instead of double-puppeting them as `me` — see
        // RoomAccumulator.isOwnGhost's doc. The own number is discovered from the account space's
        // `fi.mau.receiver` (never hardcoded), never from the message/portal itself.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_OWN_GHOST_MESSAGE))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$ownghost1" }
        assertTrue(msg.mine)
    }

    @Test fun displayNameSkipsPastAnOwnGhostToTheGenuineOtherMember() {
        // The bug `isOwnGhost` also closes in displayNameFor: before this fix, an unnamed DM
        // where the owner's own ghost happens to be the first non-bot/non-`me` member could title
        // the whole chat with the owner's OWN number instead of the real contact's name.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_UNNAMED_DM_WITH_OWN_GHOST))
        val room = acc.rooms().first { it.roomId == "!ownghost-dm:example.org" }
        assertEquals("Giulia", room.displayName)
    }

    @Test fun favouriteTagPinsAChatAndRemovingItUnpins() {
        // P3 feedback point 2: a plain Matrix `m.tag`/`m.favourite` account-data event, not a
        // local-only flag — visible from any other Matrix client too.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        assertFalse(acc.rooms().first { it.roomId == "!portal:example.org" }.pinned)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_FAVOURITE_TAG))
        assertTrue(acc.rooms().first { it.roomId == "!portal:example.org" }.pinned)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_FAVOURITE_TAG_REMOVED))
        assertFalse(acc.rooms().first { it.roomId == "!portal:example.org" }.pinned)
    }

    @Test fun pinnedChatsSortBeforeNewerUnpinnedOnes() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WHATSAPP_AND_GMESSAGES))
        // "!sms:example.org" has the newer message (ts 2000) and sorts first by default (see
        // sortsRoomsNewestFirstAcrossSources) — pinning the older one must still move it to top.
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PIN_WA_ROOM))
        assertEquals(listOf("!wa:example.org", "!sms:example.org"), acc.rooms().map { it.roomId })
    }

    @Test fun archiveTagArchivesAChatAndRemovingItUnarchives() {
        // Feature request ("metterla in archivio"): the `u.eri.archived` tag, same account-data
        // mechanism as `m.favourite` right above — see [ARCHIVE_TAG]'s own doc for why a custom
        // tag, not `m.lowpriority`.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        assertFalse(acc.rooms().first { it.roomId == "!portal:example.org" }.archived)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_ARCHIVE_TAG))
        assertTrue(acc.rooms().first { it.roomId == "!portal:example.org" }.archived)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_ARCHIVE_TAG_REMOVED))
        assertFalse(acc.rooms().first { it.roomId == "!portal:example.org" }.archived)
    }

    @Test fun pinAndArchiveTagsOnTheSameTagEventBothApply() {
        // A `m.tag` event's content always REPLACES the whole tag set (see [RoomState.pinned]'s
        // own doc) — both flags must be read from the SAME event, not clobber each other.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PIN_AND_ARCHIVE_TAGS))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertTrue(room.pinned)
        assertTrue(room.archived)
    }

    @Test fun markedUnreadAccountDataEventSetsTheManualFlag() {
        // Feature request ("come su whatsapp... rimettere la chat come da leggere"): the stable
        // `m.marked_unread` room account-data event, read the same way `m.tag`/`m.favourite`
        // already is (per-room account data, not the GLOBAL `m.push_rules` block).
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        assertFalse(acc.rooms().first { it.roomId == "!portal:example.org" }.manuallyMarkedUnread)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MARKED_UNREAD))
        assertTrue(acc.rooms().first { it.roomId == "!portal:example.org" }.manuallyMarkedUnread)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MARKED_UNREAD_CLEARED))
        assertFalse(acc.rooms().first { it.roomId == "!portal:example.org" }.manuallyMarkedUnread)
    }

    @Test fun markedUnreadDoesNotInflateTheRealUnreadCount() {
        // See [ChatRoom.manuallyMarkedUnread]'s own doc: this is a SEPARATE signal, never a fake
        // bump of the real, server-computed count — a badge must keep showing the truth.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MARKED_UNREAD))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertTrue(room.manuallyMarkedUnread)
        assertEquals(0, room.unreadCount)
        assertTrue(room.showsAsUnread)
    }

    @Test fun markedUnreadThenAStaleRealZeroCountOnTheNextSyncDoesNotClearTheManualFlag() {
        // The regression this round must not reintroduce, in reverse: PR #223 fixed the server's
        // own `notification_count` silently clobbering a just-READ chat back to unread. The
        // manual flag here is the opposite direction — the owner asked for it on purpose — and must
        // be equally immune to the server's real count doing the opposite (clearing it) on a sync
        // that has nothing to do with this flag at all. `m.marked_unread` and
        // `unread_notifications.notification_count` are independent signals on the wire; this
        // locks in that [RoomAccumulator.applySync] never lets one touch the other.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.markRead("!portal:example.org") // real count genuinely 0 before marking manually unread.
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MARKED_UNREAD))
        assertTrue(acc.rooms().first { it.roomId == "!portal:example.org" }.manuallyMarkedUnread)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_STALE_ZERO_COUNT_AFTER_MARKED_UNREAD))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertTrue(room.manuallyMarkedUnread)
        assertTrue(room.showsAsUnread)
    }

    @Test fun markReadClearsTheManualFlagAndReportsItWasSet() {
        // [RoomAccumulator.markRead] return value: `MatrixSyncEngine.markRead` uses it to decide
        // whether it also owes the homeserver a `m.marked_unread: {"unread": false}` PUT.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MARKED_UNREAD))
        assertTrue(acc.markRead("!portal:example.org"))
        assertFalse(acc.rooms().first { it.roomId == "!portal:example.org" }.manuallyMarkedUnread)
        // A second call: nothing left to clear, so it reports `false` this time.
        assertFalse(acc.markRead("!portal:example.org"))
    }

    @Test fun markedUnreadSurvivesADrainDirtyRestoreRoundTrip() {
        // Persisted (unlike `readUpToEventId`) — see [RoomState.manuallyMarkedUnread]'s own doc on
        // why: `m.marked_unread` is only resent by the server when it changes.
        val original = RoomAccumulator(me)
        original.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        original.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MARKED_UNREAD))
        val exports = original.drainDirty()

        val restored = RoomAccumulator(me)
        restored.restore(exports)
        assertTrue(restored.rooms().first { it.roomId == "!portal:example.org" }.manuallyMarkedUnread)
    }

    @Test fun anMTagEventInTheSameBatchDoesNotResetTheManuallyUnreadFlag() {
        // `m.tag` and `m.marked_unread` are different account-data event TYPES in the same
        // `account_data.events` array — one must never reset the other (unlike `pinned`/`archived`,
        // which legitimately share ONE event's content, see [RoomState.pinned]'s own doc).
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MARKED_UNREAD))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_FAVOURITE_TAG))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertTrue(room.manuallyMarkedUnread)
        assertTrue(room.pinned)
    }

    @Test fun powerLevelsBelowSendRequirementExposesTheChannelSignal() {
        // Feature request: auto-detect a broadcast channel — a room where `events_default` is
        // raised above this user's own (here absent, so `users_default`-fallback) level. Verified
        // against the real shape read from the live homeserver (see `isChannelByPowerLevel`'s own
        // doc); the content below uses only generic numbers, never the real room this was derived
        // from.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_POWER_LEVELS_CHANNEL))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals(0, room.myPowerLevel)
        assertEquals(50, room.sendMessageRequiredLevel)
    }

    @Test fun ordinaryPowerLevelsNeverLooksLikeAChannel() {
        // The discriminator's own "does not false-positive on a normal room" half: `events_default:
        // 0` — the spec default everyone (including an absent user) already has.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_POWER_LEVELS_NORMAL))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals(0, room.myPowerLevel)
        assertEquals(0, room.sendMessageRequiredLevel)
    }

    @Test fun roomWithNoPowerLevelsEventSeenStaysAtTheSpecDefault() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals(0, room.myPowerLevel)
        assertEquals(0, room.sendMessageRequiredLevel)
    }

    @Test fun globalPushRulesMuteOverrideMutesTheMatchingRoomOnly() {
        // Feature request ("posso silenziare la chat") — `m.push_rules` is GLOBAL account data
        // (never per-room, unlike `m.tag`), read from the top-level `account_data` block.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WHATSAPP_AND_GMESSAGES))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MUTE_WA_ROOM))
        assertTrue(acc.rooms().first { it.roomId == "!wa:example.org" }.muted)
        assertFalse(acc.rooms().first { it.roomId == "!sms:example.org" }.muted)
    }

    @Test fun pushRulesRulesetAlwaysReplacesNeverMergesSoARoomMissingFromItIsUnmuted() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WHATSAPP_AND_GMESSAGES))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MUTE_WA_ROOM))
        assertTrue(acc.rooms().first { it.roomId == "!wa:example.org" }.muted)
        // The NEXT `m.push_rules` carries an empty override list — the full current ruleset, not
        // a diff — so the room must come back unmuted, not stay muted because nothing "removed" it.
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PUSH_RULES_EMPTY))
        assertFalse(acc.rooms().first { it.roomId == "!wa:example.org" }.muted)
    }

    @Test fun aRoomCreatedInTheSameBatchAsAnExistingMuteRulesetStartsOutMuted() {
        // Covers a cold/full sync: `m.push_rules` and the room's own `m.bridge` can arrive in the
        // SAME batch — the room must not have to wait for a LATER `m.push_rules` change to learn
        // it is already muted (see [RoomAccumulator]'s own `mutedRoomIds` doc).
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_MUTE_AND_PORTAL_SAME_BATCH))
        assertTrue(acc.rooms().first { it.roomId == "!portal:example.org" }.muted)
    }

    @Test fun contactPhoneCandidateIsExposedForAPhoneShapedOtherMember() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PHONE_SHAPED_MEMBER))
        assertEquals("+39 612345678", acc.rooms().first { it.roomId == "!portal:example.org" }.contactPhoneCandidate)
    }

    @Test fun contactPhoneCandidateIsNullWhenNothingIsPhoneShaped() {
        // A WhatsApp contact hidden behind a LID with a resolved pushname and no digits anywhere
        // — the increasingly common case since WhatsApp's own LID privacy rollout.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_NO_ROOM_NAME))
        assertEquals(null, acc.rooms().first { it.roomId == "!portal:example.org" }.contactPhoneCandidate)
    }

    @Test fun memberPhoneCandidateResolvesAnyKnownMemberNotJustTheOneAContactRoomPicks() {
        // Feature request: "Partecipanti" screen — a group member's phone candidate uses the
        // exact same resolution [contactPhoneCandidateIsExposedForAPhoneShapedOtherMember]
        // already verifies for a 1:1's "other party", just addressed by uid instead of picked
        // automatically.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PHONE_SHAPED_MEMBER))
        assertEquals("+39 612345678", acc.memberPhoneCandidate("!portal:example.org", "@whatsapp_lid-123:example.org"))
    }

    @Test fun memberPhoneCandidateIsNullForAMemberWithNeitherAPhoneShapedNameNorDigitsInTheMxid() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PHONE_SHAPED_MEMBER))
        assertEquals(null, acc.memberPhoneCandidate("!portal:example.org", me))
    }

    @Test fun memberPhoneCandidateIsNullForAnUnknownRoomOrUnknownMember() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PHONE_SHAPED_MEMBER))
        assertEquals(null, acc.memberPhoneCandidate("!no-such-room:example.org", "@whatsapp_lid-123:example.org"))
        assertEquals(null, acc.memberPhoneCandidate("!portal:example.org", "@nobody:example.org"))
    }

    @Test fun resolvesPhoneShapedNamesThroughTheInjectedContactLookup() {
        // Same matching rule as wa-analisi's corpus.py: last 9 digits, prefix-agnostic.
        val acc = RoomAccumulator(me, resolveContact = { candidate ->
            if (candidate.filter { it.isDigit() }.takeLast(9) == "612345678") "Giulia" else null
        })
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PHONE_SHAPED_MEMBER))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals("Giulia", room.displayName)
    }

    @Test fun editCanTurnAPlaceholderIntoANotice() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_EDIT_INTO_NOTICE))
        val msg = acc.messagesFor("!portal:example.org").first()
        assertEquals("m.notice", msg.msgtype)
        assertEquals("Failed to bridge photo", msg.body)
    }

    @Test fun lastMessagePreviewSkipsBridgeNoticesWhenARealMessageExists() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_NOTICE_AFTER_REAL_MESSAGE))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals("hello!", room.lastMessage?.body)
    }

    @Test fun backfilledEditFoldsCorrectlyWhenReplayedInChronologicalOrder() {
        // `GET /messages?dir=b` returns its chunk newest-first; MatrixSyncEngine reverses it to
        // chronological before calling prependHistory (see that method's doc) — this is exactly
        // what makes an edit fold into a message that, in the raw dir=b order, had not been
        // "seen" yet. Replaying newest-first here (no .asReversed()) would leave 2 messages
        // instead of 1: that was the actual bug behind the raw-MXID names point 7 also covered.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PORTAL_ONLY))
        val original = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$orig", originServerTs = 1000,
            content = buildJsonObject { put("msgtype", "m.text"); put("body", "hello") },
        )
        val edit = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$edit", originServerTs = 1500,
            content = buildJsonObject {
                put("msgtype", "m.text")
                put("body", "* fixed")
                put("m.new_content", buildJsonObject { put("msgtype", "m.text"); put("body", "fixed") })
                put("m.relates_to", buildJsonObject { put("rel_type", "m.replace"); put("event_id", "\$orig") })
            },
        )
        val dirBChunkNewestFirst = listOf(edit, original)
        acc.prependHistory("!portal:example.org", dirBChunkNewestFirst.asReversed(), nextToken = null, acc.generationOf("!portal:example.org"))
        val messages = acc.messagesFor("!portal:example.org")
        assertEquals(1, messages.size)
        assertEquals("fixed", messages.first().body)
        assertTrue(messages.first().edited)
    }

    @Test fun backfillNeverOverwritesTheRoomsCurrentNameOrAMembersCurrentName() {
        // A `/messages` page can carry a room's OLD state (its name before a rename, a member's
        // displayname from before the bridge dropped the "(WA)" suffix, ...) — replaying that
        // naively would overwrite live, current state with stale history on every backfill.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_RENAMED_PORTAL))
        val oldRoomName = MatrixEvent(
            type = "m.room.name", stateKey = "", originServerTs = 100,
            content = buildJsonObject { put("name", "Old Name From Before The Rename") },
        )
        val oldMemberName = MatrixEvent(
            type = "m.room.member", stateKey = "@whatsapp_lid-9:example.org", originServerTs = 100,
            content = buildJsonObject { put("membership", "join"); put("displayname", "+39 612345678 (WA)") },
        )
        acc.prependHistory("!portal:example.org", listOf(oldRoomName, oldMemberName), nextToken = null, acc.generationOf("!portal:example.org"))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals("Current Name", room.displayName)
        // The live-synced member name ("Giulia") must survive too — `putIfAbsent` never
        // overwrites a name that is already known, only fills one in that genuinely isn't.
        assertEquals("Giulia", acc.messagesFor("!portal:example.org").first().senderName)
    }

    @Test fun backfillStillLearnsANameForAMemberNoLongerKnownAtAll() {
        // The one thing worth keeping from backfilled state: a member this room's *live* sync
        // never told us a name for at all (e.g. a very old message from before this client ever
        // saw that sender's join) still gets the name the old history carries, via `putIfAbsent`
        // — never overwriting a name that is already known, but never leaving one unknown either.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_PORTAL_ONLY))
        val oldMessage = MatrixEvent(
            type = "m.room.message", sender = "@whatsapp_lid-9:example.org", eventId = "\$old1", originServerTs = 100,
            content = buildJsonObject { put("msgtype", "m.text"); put("body", "hi from before you knew my name") },
        )
        val oldMemberName = MatrixEvent(
            type = "m.room.member", stateKey = "@whatsapp_lid-9:example.org", originServerTs = 100,
            content = buildJsonObject { put("membership", "join"); put("displayname", "Giulia (WA)") },
        )
        acc.prependHistory("!portal:example.org", listOf(oldMemberName, oldMessage), nextToken = null, acc.generationOf("!portal:example.org"))
        assertEquals("Giulia", acc.messagesFor("!portal:example.org").first().senderName)
    }

    @Test fun limitedSyncDiscardsStaleMessagesInsteadOfLeavingASilentGap() {
        // `limited: true` means the homeserver skipped a chunk of this room's history between
        // syncs (a stale `since` token on a busy room, or a bridge backfill burst) — the old
        // messages are no longer contiguous with the new timeline, so keeping both would show a
        // gap as if it were continuous. Both `gmessages` (mid-re-pair right now, with
        // `max_initial_messages: 2000`) and a phone that was backgrounded for a while on a busy
        // WhatsApp group can trigger this live.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        assertEquals(1, acc.messagesFor("!portal:example.org").size)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_LIMITED_WITH_GAP))
        val messages = acc.messagesFor("!portal:example.org")
        assertEquals(1, messages.size)
        assertEquals("the first message visible after the gap", messages.first().body)
        assertEquals("token_after_the_gap", acc.backfillToken("!portal:example.org"))
    }

    @Test fun markReadThenAStaleNotificationCountOnTheNextSyncDoesNotFlipBackToUnread() {
        // Regression test for the live bug report: "chats I opened and read come back marked
        // unread". Root cause (see RoomState.readUpToEventId's own doc): the homeserver computes
        // `unread_notifications.notification_count` from real read receipts — before this fix,
        // `MatrixSyncEngine.markRead` never sent one, so the very next `/sync` still reported the
        // OLD count and this accumulator's own `applySync` (pre-fix: an unconditional
        // `st.unreadCount = it.notificationCount`) silently clobbered the just-read "0" right back
        // with it. The guard this test locks in: a sync reporting a stale non-zero count for a
        // room nothing NEW has arrived in since `markRead` must not win.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        // A second incoming message (event "$2") brings the room to a real, nonzero unread count
        // — the state the owner's reported bug starts from: a chat he has genuinely not read yet.
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_INCREMENTAL_NEW_MESSAGE))
        assertEquals(1, acc.rooms().first { it.roomId == "!portal:example.org" }.unreadCount)
        acc.markRead("!portal:example.org")
        assertEquals(0, acc.rooms().first { it.roomId == "!portal:example.org" }.unreadCount)
        // No new timeline event, but the server still reports the pre-read count — exactly what a
        // `/sync` the homeserver started computing before our read receipt landed (or one that
        // never lands at all, offline) looks like.
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_STALE_UNREAD_AFTER_READ))
        assertEquals(0, acc.rooms().first { it.roomId == "!portal:example.org" }.unreadCount)
    }

    @Test fun markReadThenAGenuinelyNewMessageStillShowsAsUnread() {
        // The guard above must not mask REAL unread mail that arrives after the read: once a new
        // message exists, the room's own latest known event id no longer matches
        // `readUpToEventId`, so the server's count is trusted again, same as before this fix.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_INCREMENTAL_NEW_MESSAGE))
        acc.markRead("!portal:example.org")
        assertEquals(0, acc.rooms().first { it.roomId == "!portal:example.org" }.unreadCount)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_NEW_MESSAGE_AFTER_READ))
        assertEquals(1, acc.rooms().first { it.roomId == "!portal:example.org" }.unreadCount)
    }

    @Test fun drainDirtyReturnsOnlyRoomsTouchedSinceTheLastDrain() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val firstDrain = acc.drainDirty().map { it.snapshot.roomId }.toSet()
        assertEquals(setOf("!management:example.org", "!portal:example.org"), firstDrain)
        // Nothing touched since: a second drain right after the first is empty, not a repeat.
        assertTrue(acc.drainDirty().isEmpty())
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_INCREMENTAL_NEW_MESSAGE))
        assertEquals(setOf("!portal:example.org"), acc.drainDirty().map { it.snapshot.roomId }.toSet())
    }

    @Test fun restoreRoundTripsRoomsCategoriesAccountsAndMessagesIntoAFreshAccumulator() {
        // The account space + its child portal (SYNC_WITH_ACCOUNT_SPACE) exercises the
        // spaceChildren/spaceMemberships round trip (categories()/accounts() both depend on it)
        // alongside the plain room/message round trip.
        val original = RoomAccumulator(me)
        original.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        original.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_ACCOUNT_SPACE))
        val exports = original.drainDirty()
        assertTrue(exports.isNotEmpty())

        val restored = RoomAccumulator(me)
        restored.restore(exports)

        assertEquals(original.rooms(), restored.rooms())
        assertEquals(original.categories(), restored.categories())
        assertEquals(original.accounts().map { it.copy(managementRoomId = null) }, restored.accounts().map { it.copy(managementRoomId = null) })
        for (room in original.rooms()) {
            assertEquals(original.messagesFor(room.roomId), restored.messagesFor(room.roomId))
        }
        // A restore is not itself a change to persist back.
        assertTrue(restored.drainDirty().isEmpty())
    }

    @Test fun aLimitedSyncsClearedMessageListSurvivesIntoItsExport() {
        // The `dirtyRoomIds` entry a `limited` reset leaves behind is not special: whatever is
        // actually in `messages` when drained is what gets persisted, cleared or not — this just
        // confirms a drain right after a reset captures the POST-reset list, not the pre-reset one.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.drainDirty()
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_LIMITED_WITH_GAP))
        val export = acc.drainDirty().first { it.snapshot.roomId == "!portal:example.org" }
        assertEquals(1, export.messages.size)
        assertEquals("the first message visible after the gap", export.messages.first().body)
        assertEquals("token_after_the_gap", export.snapshot.backfillToken)
    }

    @Test fun aBackfillPageFetchedBeforeAResetIsDroppedRatherThanReopeningTheGap() {
        // Simulates the real race: `MatrixSyncEngine.loadOlder` reads the backfill token (and
        // generation) under its lock, then makes the (slow) network call for that page with the
        // lock released — during which a `limited` sync can reset this room. Replaying that
        // now-stale page would either resurrect pre-gap messages the reset just discarded, or
        // (worse, for an empty page) null out the *new*, correct token.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val staleGeneration = acc.generationOf("!portal:example.org")
        // The reset "happens" here, between reading the generation above and replaying the page
        // fetched against it below — exactly the window the race lives in.
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_LIMITED_WITH_GAP))
        val correctToken = acc.backfillToken("!portal:example.org")
        val staleOlderPage = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$verystale", originServerTs = 1,
            content = buildJsonObject { put("msgtype", "m.text"); put("body", "from before the gap") },
        )
        acc.prependHistory("!portal:example.org", listOf(staleOlderPage), nextToken = "stale_token_must_not_win", expectedGeneration = staleGeneration)
        assertFalse(acc.messagesFor("!portal:example.org").any { it.body == "from before the gap" })
        assertEquals(correctToken, acc.backfillToken("!portal:example.org"))
    }

    // ── "@" mention support (feature request: this module had zero before — no "mention"/
    // "m.mentions" anywhere in it). Shapes below model a real incoming WhatsApp mention as
    // mautrix-whatsapp's own bridgev2 code actually produces it (`pkg/msgconv/from-whatsapp.go`
    // `addMentions`, read live off GitHub for this feature): the SAME resolved display name goes
    // into both the plain-text `body` (no leading "@") and the `formatted_body` matrix.to pill. ──

    @Test fun incomingMessageWithAPillAndMMentionsParsesTheMention() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val mention = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$mention1", originServerTs = 2000,
            content = buildJsonObject {
                put("msgtype", "m.text")
                put("body", "Ciao Marco, tutto ok?")
                put("format", "org.matrix.custom.html")
                put("formatted_body", """Ciao <a href="https://matrix.to/#/@marco:example.org">Marco</a>, tutto ok?""")
                putJsonObject("m.mentions") { put("user_ids", buildJsonArray { add("@marco:example.org") }) }
            },
        )
        acc.prependHistory("!portal:example.org", listOf(mention), nextToken = null, acc.generationOf("!portal:example.org"))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$mention1" }
        assertEquals(listOf(RoomMention("@marco:example.org", "Marco")), msg.mentions)
    }

    @Test fun messageWithNoMentionAtAllHasAnEmptyMentionsList() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        assertEquals(emptyList(), acc.messagesFor("!portal:example.org").first { it.eventId == "\$1" }.mentions)
    }

    @Test fun aCaptionOnlyEditWithNoMentionOfItsOwnKeepsTheOriginalMentions() {
        // Same `?:`-onto-the-old-value reasoning as every other field `addOrEditMessage` already
        // carries forward on a caption-only edit (media fields, geo_uri, ...) — see this test's
        // sibling media ones above.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val mention = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$mention2", originServerTs = 2000,
            content = buildJsonObject {
                put("msgtype", "m.text")
                put("body", "Ciao Marco")
                put("format", "org.matrix.custom.html")
                put("formatted_body", """Ciao <a href="https://matrix.to/#/@marco:example.org">Marco</a>""")
                putJsonObject("m.mentions") { put("user_ids", buildJsonArray { add("@marco:example.org") }) }
            },
        )
        acc.prependHistory("!portal:example.org", listOf(mention), nextToken = null, acc.generationOf("!portal:example.org"))
        val captionOnlyEdit = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$mention2edit", originServerTs = 2500,
            content = buildJsonObject {
                put("msgtype", "m.text")
                put("body", "* Ciao Marco!!")
                put("m.new_content", buildJsonObject { put("msgtype", "m.text"); put("body", "Ciao Marco!!") })
                put("m.relates_to", buildJsonObject { put("rel_type", "m.replace"); put("event_id", "\$mention2") })
            },
        )
        acc.prependHistory("!portal:example.org", listOf(captionOnlyEdit), nextToken = null, acc.generationOf("!portal:example.org"))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$mention2" }
        assertEquals("Ciao Marco!!", msg.body)
        assertEquals(listOf(RoomMention("@marco:example.org", "Marco")), msg.mentions)
    }

    @Test fun anEditThatNamesItsOwnMentionsReplacesTheOriginalSet() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val mention = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$mention3", originServerTs = 2000,
            content = buildJsonObject {
                put("msgtype", "m.text")
                put("body", "Ciao Marco")
                put("format", "org.matrix.custom.html")
                put("formatted_body", """Ciao <a href="https://matrix.to/#/@marco:example.org">Marco</a>""")
                putJsonObject("m.mentions") { put("user_ids", buildJsonArray { add("@marco:example.org") }) }
            },
        )
        acc.prependHistory("!portal:example.org", listOf(mention), nextToken = null, acc.generationOf("!portal:example.org"))
        val editMentioningSomeoneElse = MatrixEvent(
            type = "m.room.message", sender = me, eventId = "\$mention3edit", originServerTs = 2500,
            content = buildJsonObject {
                put("msgtype", "m.text")
                put("body", "* Ciao Giulia")
                put(
                    "m.new_content",
                    buildJsonObject {
                        put("msgtype", "m.text")
                        put("body", "Ciao Giulia")
                        put("format", "org.matrix.custom.html")
                        put("formatted_body", """Ciao <a href="https://matrix.to/#/@giulia:example.org">Giulia</a>""")
                        putJsonObject("m.mentions") { put("user_ids", buildJsonArray { add("@giulia:example.org") }) }
                    },
                )
                put("m.relates_to", buildJsonObject { put("rel_type", "m.replace"); put("event_id", "\$mention3") })
            },
        )
        acc.prependHistory("!portal:example.org", listOf(editMentioningSomeoneElse), nextToken = null, acc.generationOf("!portal:example.org"))
        val msg = acc.messagesFor("!portal:example.org").first { it.eventId == "\$mention3" }
        assertEquals(listOf(RoomMention("@giulia:example.org", "Giulia")), msg.mentions)
    }

    // ── [RoomAccumulator.membersFor] (the composer's "@" autocomplete candidates). ──

    @Test fun membersForExcludesTheBridgeBotTheOwnerAndTheirOwnGhostKeepingOnlyTheRealContact() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_UNNAMED_DM_WITH_OWN_GHOST))
        val members = acc.membersFor("!ownghost-dm:example.org")
        assertEquals(listOf(RoomMention("@whatsapp_lid-9:example.org", "Giulia")), members)
    }

    @Test fun membersForIsEmptyForARoomThisAccumulatorHasNotSeen() {
        val acc = RoomAccumulator(me)
        assertEquals(emptyList(), acc.membersFor("!unknown:example.org"))
    }

    // ── Bug fix: the "@" mention dropdown showed no photo at all (feature request: "quando
    // taggo qualcuno posso vedere anche la sua foto?"). ──

    @Test fun avatarUrlIsParsedFromAMemberStateEventAndFeedsMembersFor() {
        // Same accessor/shape `m.room.avatar`'s `url` already uses, just per-member — see
        // RoomAccumulator.RoomState.memberAvatars's own doc.
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_GROUP_MEMBER_WITH_AVATAR))
        val members = acc.membersFor("!group:example.org")
        assertEquals(
            listOf(
                RoomMention("@whatsapp_alice:example.org", "Alice", avatarMxc = null),
                RoomMention("@whatsapp_marco:example.org", "Marco Neri", avatarMxc = "mxc://example.org/marco-photo"),
            ),
            members,
        )
    }

    @Test fun memberAvatarSurvivesADrainDirtyRestoreRoundTrip() {
        // Same reasoning as markedUnreadSurvivesADrainDirtyRestoreRoundTrip: a member's
        // avatar_url is lazy-loaded, so RoomSnapshot.memberAvatars has to carry it across a
        // restart or it silently reverts to no-photo until the bridge happens to resend it.
        val original = RoomAccumulator(me)
        original.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_GROUP_MEMBER_WITH_AVATAR))
        val exports = original.drainDirty()

        val restored = RoomAccumulator(me)
        restored.restore(exports)

        assertEquals(original.membersFor("!group:example.org"), restored.membersFor("!group:example.org"))
        assertEquals("mxc://example.org/marco-photo", restored.membersFor("!group:example.org").first { it.userId == "@whatsapp_marco:example.org" }.avatarMxc)
    }

    // ── Bug fix: the same person appeared twice in the mention dropdown (real report: a group
    // chat listed one contact twice — their WhatsApp identity is registered under two phone
    // numbers, so mautrix-whatsapp creates two ghost ids that both resolve to the same display
    // name). Fictional stand-ins here per this repo's privacy rules (see this file's own class
    // doc) — never the real names/numbers behind that report. ──

    @Test fun membersForCollapsesTwoGhostsThatResolveToTheSameDisplayNameKeepingTheOneWithAnAvatar() {
        val acc = RoomAccumulator(me, resolveContact = { candidate ->
            val key = candidate.filter { it.isDigit() }.takeLast(9)
            if (key == "639980001" || key == "025550199") "Giulia (Palestra)" else null
        })
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_GROUP_WITH_DUPLICATE_DISPLAY_NAME))
        val members = acc.membersFor("!group-dup:example.org")
        // Exactly ONE "Giulia (Palestra)" entry, not two — and it is the IT ghost's, the one with
        // a real photo (priority 1 of RoomAccumulator.dedupedByDisplayName's own doc), even though
        // the FR ghost's `m.room.member` event came FIRST in the state list (and so would win a
        // plain "keep the first" dedup with no avatar-priority rule at all — this assertion is
        // what actually distinguishes priority 1 from priority 2, unlike asserting the already-
        // first entry wins, which a buggy "always keep first" implementation would also satisfy).
        assertEquals(
            listOf(RoomMention("@whatsapp_giulia-it:example.org", "Giulia (Palestra)", avatarMxc = "mxc://example.org/giulia-it-photo")),
            members,
        )
    }

    @Test fun membersForKeepsTheFirstSortedEntryWhenNeitherDuplicateHasAnAvatar() {
        // Same two-ghosts-one-name shape, but with neither carrying an avatar at all — the
        // tie-break falls through to priority 2 (first in the already-sorted-by-displayName list).
        val acc = RoomAccumulator(me, resolveContact = { candidate ->
            val key = candidate.filter { it.isDigit() }.takeLast(9)
            if (key == "639980001" || key == "025550199") "Giulia (Palestra)" else null
        })
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_GROUP_WITH_DUPLICATE_DISPLAY_NAME_NO_AVATAR))
        val members = acc.membersFor("!group-dup:example.org")
        assertEquals(listOf(RoomMention("@whatsapp_giulia-fr:example.org", "Giulia (Palestra)", avatarMxc = null)), members)
    }

    private companion object {
        val SYNC_WITH_MANAGEMENT_ROOM = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!management:example.org": {
              "state": { "events": [
                {"type":"m.room.create","sender":"@bridgebot:example.org","content":{"room_version":"10"}},
                {"type":"m.room.member","sender":"@bridgebot:example.org","state_key":"@bridgebot:example.org","content":{"membership":"join","displayname":"Bridge bot"}}
              ] },
              "timeline": { "events": [] }
            },
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","sender":"@bridgebot:example.org","content":{"room_version":"10"}},
                {"type":"m.room.name","sender":"@bridgebot:example.org","content":{"name":"Test contact"}},
                {"type":"m.bridge","sender":"@bridgebot:example.org","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp","displayname":"WhatsApp"}}},
                {"type":"m.room.member","sender":"@example-me:example.org","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}}
              ] },
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}1","sender":"@example-me:example.org","origin_server_ts":1000,"content":{"msgtype":"m.text","body":"hello!"}}
              ] },
              "unread_notifications": {"notification_count": 0}
            }
          } }
        }
        """.trimIndent()

        val SYNC_INCREMENTAL_NEW_MESSAGE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}2","sender":"@whatsapp_ghost1:example.org","origin_server_ts":2000,"content":{"msgtype":"m.text","body":"how are you?"}}
              ] },
              "unread_notifications": {"notification_count": 1}
            }
          } }
        }
        """.trimIndent()

        // Regression fixtures for markReadThenA*Test (see those tests' own doc): no new timeline
        // event, only a stale `unread_notifications.notification_count` repeating the pre-read
        // value from SYNC_WITH_MANAGEMENT_ROOM.
        val SYNC_STALE_UNREAD_AFTER_READ = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "unread_notifications": {"notification_count": 1}
            }
          } }
        }
        """.trimIndent()

        val SYNC_NEW_MESSAGE_AFTER_READ = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}3","sender":"@whatsapp_ghost1:example.org","origin_server_ts":3000,"content":{"msgtype":"m.text","body":"a genuinely new message"}}
              ] },
              "unread_notifications": {"notification_count": 1}
            }
          } }
        }
        """.trimIndent()

        val SYNC_WHATSAPP_AND_GMESSAGES = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!wa:example.org": {
              "state": { "events": [
                {"type":"m.room.name","content":{"name":"WA contact"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}}
              ] },
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}wa1","sender":"@whatsapp_ghost2:example.org","origin_server_ts":1000,"content":{"msgtype":"m.text","body":"wa"}}
              ] }
            },
            "!sms:example.org": {
              "state": { "events": [
                {"type":"m.room.name","content":{"name":"SMS contact"}},
                {"type":"m.bridge","state_key":"example.org/gmessages","content":{"protocol":{"id":"gmessages"}}}
              ] },
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}sms1","sender":"@gmessages_ghost1:example.org","origin_server_ts":2000,"content":{"msgtype":"m.text","body":"sms"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_EDIT_OF_FIRST_MESSAGE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}2","sender":"@example-me:example.org","origin_server_ts":1500,
                 "content":{"msgtype":"m.text","body":"* corrected text",
                   "m.new_content":{"msgtype":"m.text","body":"corrected text"},
                   "m.relates_to":{"rel_type":"m.replace","event_id":"${'$'}1"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_REDACTS_FIRST_MESSAGE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.redaction","event_id":"${'$'}2","sender":"@example-me:example.org","origin_server_ts":1500,"redacts":"${'$'}1","content":{}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_EDIT_INTO_NOTICE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}2","sender":"@whatsapp_ghost1:example.org","origin_server_ts":1500,
                 "content":{"msgtype":"m.notice","body":"* Failed to bridge photo",
                   "m.new_content":{"msgtype":"m.notice","body":"Failed to bridge photo"},
                   "m.relates_to":{"rel_type":"m.replace","event_id":"${'$'}1"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_NOTICE_AFTER_REAL_MESSAGE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}3","sender":"@whatsapp_ghost1:example.org","origin_server_ts":9000,"content":{"msgtype":"m.notice","body":"Failed to bridge photo"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // The space's own `m.bridge` carries `com.beeper.room_type.v2 = personal_filtering_space`
        // — exactly what was verified live, and exactly what tells an account space apart from a
        // community one (see SYNC_WITH_COMMUNITY_SPACE below).
        val SYNC_WITH_ACCOUNT_SPACE = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!space:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10","type":"m.space"}},
                {"type":"m.room.name","content":{"name":"WhatsApp (+00 account)"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"},"bridgebot":"@bridgebot:example.org","com.beeper.room_type.v2":"personal_filtering_space","channel":{"id":"__personal_filtering_space__","fi.mau.receiver":"0000000"}}},
                {"type":"m.space.child","state_key":"!portal:example.org","content":{"via":["example.org"]}}
              ] }
            },
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.room.name","content":{"name":"Test contact"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // A WhatsApp community: also an `m.space`, also carries `m.bridge` + `protocol.id`, but
        // `com.beeper.room_type.v2` is plain `"space"` — verified live against a real community.
        // It is NOT a child of the account space (verified live too: zero such
        // `m.space.child` rows in Postgres) — its own chat is only a child of the community.
        val SYNC_WITH_COMMUNITY_SPACE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!community:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10","type":"m.space"}},
                {"type":"m.room.name","content":{"name":"Example Community"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"},"bridgebot":"@bridgebot:example.org","com.beeper.room_type.v2":"space"}},
                {"type":"m.space.child","state_key":"!community-chat:example.org","content":{"via":["example.org"]}}
              ] }
            },
            "!community-chat:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.room.name","content":{"name":"Example Community"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_TWO_SMS_RCS_LOGINS = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!space-it:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10","type":"m.space"}},
                {"type":"m.room.name","content":{"name":"Google Messages (it-number)"}},
                {"type":"m.bridge","state_key":"example.org/gmessages","content":{"protocol":{"id":"gmessages"},"bridgebot":"@gmbot:example.org","com.beeper.room_type.v2":"personal_filtering_space","channel":{"id":"__personal_filtering_space__","fi.mau.receiver":"login-it"}}}
              ] }
            },
            "!space-fr:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10","type":"m.space"}},
                {"type":"m.room.name","content":{"name":"Google Messages (fr-number)"}},
                {"type":"m.bridge","state_key":"example.org/gmessages","content":{"protocol":{"id":"gmessages"},"bridgebot":"@gmbot:example.org","com.beeper.room_type.v2":"personal_filtering_space","channel":{"id":"__personal_filtering_space__","fi.mau.receiver":"login-fr"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // Own-ghost fixtures (P3 feedback bug): the account space's `fi.mau.receiver` ("000111222",
        // 9 digits — PhoneNumbers.matchKey needs at least 9 to produce a key at all) is the owner's
        // own WhatsApp login number, discovered purely from that field, never hardcoded. A ghost
        // whose displayname is that same number (bridge convention: "+<number> (WA)" when it has
        // no contact name) counts as `me` for display — see RoomAccumulator.isOwnGhost.
        val SYNC_OWN_GHOST_MESSAGE = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!space:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10","type":"m.space"}},
                {"type":"m.room.name","content":{"name":"WhatsApp (+00 account)"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"},"bridgebot":"@bridgebot:example.org","com.beeper.room_type.v2":"personal_filtering_space","channel":{"id":"__personal_filtering_space__","fi.mau.receiver":"000111222"}}}
              ] }
            },
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.room.name","content":{"name":"Test contact"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}},
                {"type":"m.room.member","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}},
                {"type":"m.room.member","state_key":"@whatsapp_lid-999:example.org","content":{"membership":"join","displayname":"+000111222 (WA)"}}
              ] },
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}ownghost1","sender":"@whatsapp_lid-999:example.org","origin_server_ts":1000,"content":{"msgtype":"m.text","body":"sent from my phone, landed on my own ghost"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_UNNAMED_DM_WITH_OWN_GHOST = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!space:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10","type":"m.space"}},
                {"type":"m.room.name","content":{"name":"WhatsApp (+00 account)"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"},"bridgebot":"@bridgebot:example.org","com.beeper.room_type.v2":"personal_filtering_space","channel":{"id":"__personal_filtering_space__","fi.mau.receiver":"000111222"}}}
              ] }
            },
            "!ownghost-dm:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"},"bridgebot":"@bridgebot:example.org"}},
                {"type":"m.room.member","state_key":"@bridgebot:example.org","content":{"membership":"join","displayname":"Bridge bot"}},
                {"type":"m.room.member","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}},
                {"type":"m.room.member","state_key":"@whatsapp_lid-999:example.org","content":{"membership":"join","displayname":"+000111222 (WA)"}},
                {"type":"m.room.member","state_key":"@whatsapp_lid-9:example.org","content":{"membership":"join","displayname":"Giulia"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // Bug fix: the "@" mention dropdown rendered no photo at all. Same `avatar_url` field
        // name/shape as `m.room.avatar`'s `url` (SYNC_WITH_MANAGEMENT_ROOM has no room avatar at
        // all, so this is the first fixture in the file to exercise either), just per-member.
        val SYNC_GROUP_MEMBER_WITH_AVATAR = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!group:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.room.name","content":{"name":"Team Cantina"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"},"bridgebot":"@bridgebot:example.org"}},
                {"type":"m.room.member","state_key":"@bridgebot:example.org","content":{"membership":"join","displayname":"Bridge bot"}},
                {"type":"m.room.member","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}},
                {"type":"m.room.member","state_key":"@whatsapp_marco:example.org","content":{"membership":"join","displayname":"Marco Neri","avatar_url":"mxc://example.org/marco-photo"}},
                {"type":"m.room.member","state_key":"@whatsapp_alice:example.org","content":{"membership":"join","displayname":"Alice"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // Bug fix: the owner's screenshot showed the same person listed twice in the "@" mention
        // dropdown. Real cause (fictional stand-ins here, per this repo's privacy rules — see
        // RoomAccumulatorTest's own class doc): a contact registered on WhatsApp under TWO phone
        // numbers gets TWO separate mautrix-whatsapp ghost ids, and the injected contact resolver
        // (same as `resolvesPhoneShapedNamesThroughTheInjectedContactLookup`) maps both numbers to
        // the identical display name — [RoomAccumulator.membersFor]'s dedup is what collapses them
        // back to one. The FR ghost's `m.room.member` event comes FIRST but carries no
        // `avatar_url`; the IT one comes second and DOES — deliberately the harder order, so the
        // avatar-priority test ([RoomAccumulator.dedupedByDisplayName]'s own doc) actually proves
        // priority 1 (has a photo) beats priority 2 (came first), not just coincides with it.
        val SYNC_GROUP_WITH_DUPLICATE_DISPLAY_NAME = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!group-dup:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.room.name","content":{"name":"Team Cantina"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"},"bridgebot":"@bridgebot:example.org"}},
                {"type":"m.room.member","state_key":"@bridgebot:example.org","content":{"membership":"join","displayname":"Bridge bot"}},
                {"type":"m.room.member","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}},
                {"type":"m.room.member","state_key":"@whatsapp_giulia-fr:example.org","content":{"membership":"join","displayname":"+33 6 39 98 00 01 (WA)"}},
                {"type":"m.room.member","state_key":"@whatsapp_giulia-it:example.org","content":{"membership":"join","displayname":"+1 202 555 0199 (WA)","avatar_url":"mxc://example.org/giulia-it-photo"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // Same shape as [SYNC_GROUP_WITH_DUPLICATE_DISPLAY_NAME], but with no `avatar_url` on
        // either ghost — exercises the dedup tie-break's priority 2 (first in sort order) instead
        // of priority 1 (has a photo).
        val SYNC_GROUP_WITH_DUPLICATE_DISPLAY_NAME_NO_AVATAR = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!group-dup:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.room.name","content":{"name":"Team Cantina"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"},"bridgebot":"@bridgebot:example.org"}},
                {"type":"m.room.member","state_key":"@bridgebot:example.org","content":{"membership":"join","displayname":"Bridge bot"}},
                {"type":"m.room.member","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}},
                {"type":"m.room.member","state_key":"@whatsapp_giulia-fr:example.org","content":{"membership":"join","displayname":"+33 6 39 98 00 01 (WA)"}},
                {"type":"m.room.member","state_key":"@whatsapp_giulia-it:example.org","content":{"membership":"join","displayname":"+1 202 555 0199 (WA)"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_FAVOURITE_TAG = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "account_data": { "events": [
                {"type":"m.tag","content":{"tags":{"m.favourite":{"order":0.5}}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_FAVOURITE_TAG_REMOVED = """
        {
          "next_batch": "s3",
          "rooms": { "join": {
            "!portal:example.org": {
              "account_data": { "events": [
                {"type":"m.tag","content":{"tags":{}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_PIN_WA_ROOM = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!wa:example.org": {
              "account_data": { "events": [
                {"type":"m.tag","content":{"tags":{"m.favourite":{}}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_ARCHIVE_TAG = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "account_data": { "events": [
                {"type":"m.tag","content":{"tags":{"u.eri.archived":{}}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_ARCHIVE_TAG_REMOVED = """
        {
          "next_batch": "s3",
          "rooms": { "join": {
            "!portal:example.org": {
              "account_data": { "events": [
                {"type":"m.tag","content":{"tags":{}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_PIN_AND_ARCHIVE_TAGS = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "account_data": { "events": [
                {"type":"m.tag","content":{"tags":{"m.favourite":{},"u.eri.archived":{}}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // Generic numbers only — never the real room's `power_levels` this rule was derived from
        // (see `isChannelByPowerLevel`'s own doc). `!example-me:example.org` is absent from
        // `users`, so its own level falls back to `users_default`.
        val SYNC_POWER_LEVELS_CHANNEL = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.power_levels","content":{"users_default":0,"events_default":50,"users":{"@bridgebot:example.org":100}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_POWER_LEVELS_NORMAL = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.power_levels","content":{"users_default":0,"events_default":0,"users":{"@bridgebot:example.org":100}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // `m.push_rules` is GLOBAL account data — top-level, never inside a room's own
        // `account_data` (that's where `m.tag` lives) — see `RoomAccumulator.applySync`'s doc.
        val SYNC_MUTE_WA_ROOM = """
        {
          "next_batch": "s2",
          "account_data": { "events": [
            {"type":"m.push_rules","content":{"global":{"override":[
              {"rule_id":"!wa:example.org","default":false,"enabled":true,"conditions":[{"kind":"event_match","key":"room_id","pattern":"!wa:example.org"}],"actions":[]}
            ]}}}
          ] }
        }
        """.trimIndent()

        val SYNC_PUSH_RULES_EMPTY = """
        {
          "next_batch": "s3",
          "account_data": { "events": [
            {"type":"m.push_rules","content":{"global":{"override":[]}}}
          ] }
        }
        """.trimIndent()

        val SYNC_MUTE_AND_PORTAL_SAME_BATCH = """
        {
          "next_batch": "s1",
          "account_data": { "events": [
            {"type":"m.push_rules","content":{"global":{"override":[
              {"rule_id":"!portal:example.org","default":false,"enabled":true,"conditions":[{"kind":"event_match","key":"room_id","pattern":"!portal:example.org"}],"actions":[]}
            ]}}}
          ] },
          "rooms": { "join": {
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_NO_ROOM_NAME = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}},
                {"type":"m.room.member","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}},
                {"type":"m.room.member","state_key":"@whatsapp_ghost9:example.org","content":{"membership":"join","displayname":"Contact display name"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_PORTAL_WITH_NO_MEMBERS = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_PORTAL_ONLY = SYNC_PORTAL_WITH_NO_MEMBERS

        val SYNC_RENAMED_PORTAL = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.room.name","content":{"name":"Current Name"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}},
                {"type":"m.room.member","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}},
                {"type":"m.room.member","state_key":"@whatsapp_lid-9:example.org","content":{"membership":"join","displayname":"Giulia"}}
              ] },
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}live1","sender":"@whatsapp_lid-9:example.org","origin_server_ts":5000,"content":{"msgtype":"m.text","body":"hi, live"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_LIMITED_WITH_GAP = """
        {
          "next_batch": "s3",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}aftergap","sender":"@example-me:example.org","origin_server_ts":9000,"content":{"msgtype":"m.text","body":"the first message visible after the gap"}}
              ], "limited": true, "prev_batch": "token_after_the_gap" }
            }
          } }
        }
        """.trimIndent()

        val SYNC_PHONE_SHAPED_MEMBER = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}},
                {"type":"m.room.member","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}},
                {"type":"m.room.member","state_key":"@whatsapp_lid-123:example.org","content":{"membership":"join","displayname":"+39 612345678 (WA)"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // Feature request ("come su whatsapp... rimettere la chat come da leggere"): the stable
        // `m.marked_unread` room account-data event — same per-room `account_data` shape
        // SYNC_FAVOURITE_TAG/SYNC_ARCHIVE_TAG above already exercise, just a different event type.
        val SYNC_MARKED_UNREAD = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "account_data": { "events": [
                {"type":"m.marked_unread","content":{"unread":true}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_MARKED_UNREAD_CLEARED = """
        {
          "next_batch": "s3",
          "rooms": { "join": {
            "!portal:example.org": {
              "account_data": { "events": [
                {"type":"m.marked_unread","content":{"unread":false}}
              ] }
            }
          } }
        }
        """.trimIndent()

        // A sync with NO new timeline event and a real `notification_count: 0` alongside the
        // marked-unread flag — the regression this round must not reintroduce, in reverse (see
        // markedUnreadThenAStaleRealZeroCountOnTheNextSyncDoesNotClearTheManualFlag's own doc):
        // the server's own count has nothing to do with this flag and must never clear it.
        val SYNC_STALE_ZERO_COUNT_AFTER_MARKED_UNREAD = """
        {
          "next_batch": "s4",
          "rooms": { "join": {
            "!portal:example.org": {
              "unread_notifications": {"notification_count": 0}
            }
          } }
        }
        """.trimIndent()
    }
}
