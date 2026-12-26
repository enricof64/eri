// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.push.ChannelImportance
import io.github.enricof64.eri.shared.push.ChannelMigration
import io.github.enricof64.eri.shared.push.PushChannel
import io.github.enricof64.eri.shared.push.PushSendItem
import io.github.enricof64.eri.shared.push.PushSyncPolicy
import io.github.enricof64.eri.shared.push.PushSyncReason
import io.github.enricof64.eri.shared.push.PushSyncRecord
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.shared.push.PushRegistration
import io.github.enricof64.eri.shared.push.PushUnregistration
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class PushTest {
    @Test fun parsesServerPayload() {
        val m = PushMessage.parse("""{"type":"assist","title":"ERI","body":"Fatto.","deep_link":"brain://eri?turn_id=7","turn_id":"7"}""")!!
        assertEquals(PushChannel.ASSIST, m.channel)
        assertEquals("brain://eri?turn_id=7", m.deepLink); assertEquals("7", m.turnId)
    }

    @Test fun lockScreenIsPrivateUnlessTheServerSaysPublic() {
        val plain = PushMessage.parse("""{"type":"assist","title":"ERI","body":"Fatto."}""")!!
        assertFalse(plain.fullOnLock)
        val open = PushMessage.parse("""{"type":"reminder","title":"Timer","body":"Pasta","lock":"public"}""")!!
        assertTrue(open.fullOnLock)
        // anything else is not an invitation to show the text
        assertFalse(PushMessage.parse("""{"type":"assist","title":"ERI","body":"x","lock":"full"}""")!!.fullOnLock)
    }

    @Test fun aCheckinCarriesOnlyTheAnswersTheServerUnderstands() {
        val m = PushMessage.parse("""{"type":"reminder","title":"Promemoria","body":"x","checkin":{"id":"ck_1","actions":[{"id":"yes","label":"Sì"},{"id":"snooze","label":"Rimanda 15 min"},{"id":"rm -rf","label":"x"}]}}""")!!
        assertEquals("ck_1", m.checkin?.id)
        assertEquals(listOf("yes", "snooze"), m.checkin?.actions?.map { it.id })
        // an id that is not ours, or no valid answer: no buttons at all
        assertNull(PushMessage.parse("""{"type":"reminder","title":"P","body":"x","checkin":{"id":"../x","actions":[{"id":"yes","label":"Sì"}]}}""")!!.checkin)
        assertNull(PushMessage.parse("""{"type":"reminder","title":"P","body":"x","checkin":{"id":"ck_1","actions":[{"id":"open","label":"Apri"}]}}""")!!.checkin)
    }

    @Test fun aDismissCarriesTheReadIdsInItsBody() {
        val m = PushMessage.parse("""{"type":"dismiss","title":"ERI","body":"a1,b2"}""")!!
        assertEquals("dismiss", m.type)
        assertEquals(listOf("a1", "b2"), m.body.split(","))
    }

    @Test fun channelsByType() {
        assertEquals(PushChannel.REMINDER, PushChannel.forType("reminder"))
        assertEquals(PushChannel.REMINDER, PushChannel.forType("briefing"))
        assertEquals(PushChannel.ASSIST, PushChannel.forType("confirm"))
        assertEquals(PushChannel.SYSTEM, PushChannel.forType("test"))
        assertEquals(PushChannel.SYSTEM, PushChannel.forType("qualcosa-di-nuovo"))
    }

    @Test fun tolerantParsing() {
        assertNull(PushMessage.parse("  "))
        assertNull(PushMessage.parse("""{"type":"assist"}"""))   // niente da mostrare
        val plain = PushMessage.parse("testo libero da ntfy")!!
        assertEquals(PushChannel.SYSTEM, plain.channel); assertEquals("testo libero da ntfy", plain.body)
        // un deep link che non è brain:// non deve aprire nulla
        assertNull(PushMessage.parse("""{"title":"x","deep_link":"https://phish.example"}""")!!.deepLink)
        // campi in più: ignorati
        assertEquals("x", PushMessage.parse("""{"title":"x","nuovo":1}""")!!.title)
    }

    @Test fun apiCallsUseTheContract() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val bodies = mutableListOf<String>()
        val json = headersOf(HttpHeaders.ContentType, "application/json")
        val engine = MockEngine { req ->
            seen += req; bodies += req.body.toByteArray().decodeToString()
            when (req.url.encodedPath) {
                "/v1/app/push/test" -> respond("""{"sent":1,"failed":0,"results":[]}""", headers = json)
                else -> respond("""{"ok":true}""", headers = json)
            }
        }
        val api = BrainApi("https://assist.example", "sbmcp_x", brainHttpClient(engine))
        api.registerPush(PushRegistration("https://ntfy.example.com/upX?up=1", "dev1", "Alice", "p1", "k", "a"))
        api.unregisterPush(PushUnregistration("dev1", "p1"))
        val r = api.testPush()
        assertEquals(1, r.sent)
        assertEquals(HttpMethod.Post, seen[0].method)
        assertTrue(bodies[0].contains("\"device_id\":\"dev1\"") && bodies[0].contains("\"profile_label\":\"Alice\""))
        assertEquals(HttpMethod.Delete, seen[1].method)
        assertEquals("/v1/app/push/register", seen[1].url.encodedPath)
        assertTrue(bodies[1].contains("\"instance\":\"p1\""))
        assertFalse(bodies[1].contains("endpoint"))
        assertEquals("Bearer sbmcp_x", seen[2].headers[HttpHeaders.Authorization])
    }

    // ── channels: importance-aware routing ──────────────────────────────────

    @Test fun urgentMessagesPopUp() {
        // approvals, infra alerts, ERI answers and finished Code sessions: heads-up
        assertEquals(PushChannel.APPROVAL, PushChannel.forMessage("approval", "critical", null))
        assertEquals(PushChannel.ALERT, PushChannel.forMessage("system", "critical", null))
        assertEquals(PushChannel.ALERT, PushChannel.forMessage("system", "WARNING", null))
        assertEquals(PushChannel.ALERT, PushChannel.forMessage("alert", null, null))
        assertEquals(PushChannel.ASSIST, PushChannel.forMessage("assist", null, "brain://chat/c1"))
        assertEquals(PushChannel.ASSIST, PushChannel.forMessage("system", null, "brain://code/s1"))
        assertEquals(PushChannel.ASSIST, PushChannel.forMessage("system", "info", "brain://chat/c1"))
        listOf(PushChannel.APPROVAL, PushChannel.ALERT, PushChannel.ASSIST)
            .forEach { assertEquals(ChannelImportance.HIGH, it.importance, it.name) }
    }

    @Test fun routineMessagesStayInTheShade() {
        assertEquals(PushChannel.SYSTEM, PushChannel.forMessage("system", null, "brain://today"))
        assertEquals(PushChannel.SYSTEM, PushChannel.forMessage("system", "info", null))
        assertEquals(PushChannel.REMINDER, PushChannel.forMessage("briefing", null, "brain://today"))
        assertEquals(PushChannel.SYSTEM, PushChannel.forMessage("test", null, "brain://eri"))
        listOf(PushChannel.SYSTEM, PushChannel.REMINDER)
            .forEach { assertEquals(ChannelImportance.DEFAULT, it.importance, it.name) }
    }

    @Test fun priorityHintIsParsed() {
        val m = PushMessage.parse("""{"type":"system","title":"Disco","body":"pieno","priority_hint":"critical"}""")!!
        assertEquals(PushChannel.ALERT, m.channel)
    }

    @Test fun channelIdsAreVersionedAndLegacyOnesMigrate() {
        // Android cannot raise an existing channel's importance: new ids
        val ids = PushChannel.entries.map { it.id }
        assertEquals(ids.size, ids.toSet().size)
        assertTrue(ids.all { it.endsWith("_v3") })
        assertEquals(PushChannel.ASSIST, PushChannel.legacy["assist"])
        // v2 channels (whose migration could copy a lowered importance) are replaced too
        assertEquals(PushChannel.ASSIST, PushChannel.legacy["assist_v2"])
        assertEquals(PushChannel.APPROVAL, PushChannel.legacy["approvazioni_v2"])
        assertEquals(PushChannel.ALERT, PushChannel.legacy["allarmi_v2"])
        assertEquals(PushChannel.SYSTEM, PushChannel.legacy["sistema_v2"])
        assertEquals(PushChannel.APPROVAL, PushChannel.legacy["approvazioni"])
        assertEquals(PushChannel.REMINDER, PushChannel.legacy["promemoria"])
        assertEquals(PushChannel.SYSTEM, PushChannel.legacy["sistema"])
        assertTrue(PushChannel.legacy.keys.none { it in ids })
    }

    @Test fun migrationNeverCopiesALoweredImportance() {
        // the user had touched the old heads-up channel and it ended up DEFAULT (3): not copied
        val lowered = ChannelMigration.decide(ChannelMigration.Old(importance = 3, userSetImportance = true,
            userSetSound = false, vibrates = false, userSetVibration = false))
        assertEquals(null, lowered.importance)
        assertEquals(null, lowered.vibrate)
        // a channel the user BLOCKED stays blocked
        val blocked = ChannelMigration.decide(ChannelMigration.Old(0, true, false, false, false))
        assertEquals(ChannelMigration.IMPORTANCE_NONE, blocked.importance)
        // sound and vibration choices are kept
        val sound = ChannelMigration.decide(ChannelMigration.Old(4, false, true, false, true))
        assertTrue(sound.copySound)
        assertEquals(false, sound.vibrate)
        assertTrue(ChannelMigration.belowWanted(3, 4))
        assertFalse(ChannelMigration.belowWanted(4, 4))
    }

    @Test fun approvalsAndChatAnswersPopUp() {
        assertEquals(PushChannel.APPROVAL, PushChannel.forMessage("approval", null, "brain://approvals/x"))
        assertEquals(PushChannel.ASSIST, PushChannel.forMessage("system", null, "brain://chat/c1"))
        assertEquals(PushChannel.ALERT, PushChannel.forMessage("system", "warning", null))
        listOf(PushChannel.APPROVAL, PushChannel.ASSIST, PushChannel.ALERT)
            .forEach { assertEquals(ChannelImportance.HIGH, it.importance, it.name) }
    }

    // ── re-registration policy ──────────────────────────────────────────────

    @Test fun reRegisterWhenTokenOrEndpointChangesOrTooOld() {
        val now = 10L * PushSyncPolicy.MAX_AGE_MS
        val rec = PushSyncRecord("https://ntfy.example/upA?up=1", "fp-old", now - 1000)
        assertEquals(PushSyncReason.NEVER, PushSyncPolicy.reason(null, rec.endpoint, "fp-old", now))
        assertEquals(PushSyncReason.TOKEN_CHANGED, PushSyncPolicy.reason(rec, rec.endpoint, "fp-new", now))
        assertEquals(PushSyncReason.ENDPOINT_CHANGED, PushSyncPolicy.reason(rec, "https://ntfy.example/upB?up=1", "fp-old", now))
        assertEquals(PushSyncReason.SERVER_UNHEALTHY, PushSyncPolicy.reason(rec, rec.endpoint, "fp-old", now, serverHealthy = false))
        assertEquals(PushSyncReason.EXPIRED,
            PushSyncPolicy.reason(rec.copy(atMs = now - PushSyncPolicy.MAX_AGE_MS - 1), rec.endpoint, "fp-old", now))
        assertEquals(PushSyncReason.EXPIRED, PushSyncPolicy.reason(rec.copy(atMs = now + 5000), rec.endpoint, "fp-old", now))
        assertNull(PushSyncPolicy.reason(rec, rec.endpoint, "fp-old", now))
        assertNull(PushSyncPolicy.reason(rec, rec.endpoint, "fp-old", now, serverHealthy = true))
    }

    @Test fun testResultTexts() {
        assertTrue(PushSyncPolicy.testResultText(1, emptyList()).startsWith("Notifica di prova inviata"))
        assertTrue(PushSyncPolicy.testResultText(0, listOf(PushSendItem(stale = true))).contains("token revocato"))
        assertTrue(PushSyncPolicy.testResultText(0, listOf(PushSendItem(status = 403, error = "ntfy rejected")))
            .contains("ntfy rejected"))
        assertTrue(PushSyncPolicy.testResultText(0, listOf(PushSendItem(status = 500))).contains("HTTP 500"))
    }

    @Test fun ackAndCheckinAnswerGoToTheirEndpoints() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val bodies = mutableListOf<String>()
        val json = headersOf(HttpHeaders.ContentType, "application/json")
        val engine = MockEngine { req -> seen += req; bodies += req.body.toByteArray().decodeToString(); respond("""{"ok":true}""", headers = json) }
        val api = BrainApi("https://assist.example", "sbmcp_x", brainHttpClient(engine))
        api.ackNotifications(listOf("n1", "n2"))
        api.answerCheckin("ck_1", "snooze")
        assertEquals("/v1/app/notifications/ack", seen[0].url.encodedPath)
        assertTrue(bodies[0].contains("\"ids\":[\"n1\",\"n2\"]"))
        assertEquals("/v1/checkins/ck_1/answer", seen[1].url.encodedPath)
        assertEquals(HttpMethod.Post, seen[1].method)
        assertTrue(bodies[1].contains("\"answer\":\"snooze\""))
    }

    @Test fun ackCarriesThePlatformOnlyWhenAsked() = runTest {
        val bodies = mutableListOf<String>()
        val urls = mutableListOf<String>()
        val json = headersOf(HttpHeaders.ContentType, "application/json")
        val engine = MockEngine { req ->
            bodies += req.body.toByteArray().decodeToString(); urls += req.url.toString()
            respond(if (req.url.encodedPath.endsWith("unread-count")) """{"unread":3}""" else """{"ok":true}""", headers = json)
        }
        val http = brainHttpClient(engine)
        val api = BrainApi("https://assist.example", "sbmcp_x", http)
        api.ackNotifications(listOf("n1"))
        api.ackNotifications(listOf("n2"), "ios")
        assertTrue(!bodies[0].contains("platform"), "Android keeps sending the same bytes: ${bodies[0]}")
        assertTrue(bodies[1].contains("\"platform\":\"ios\""))
        api.ackNotifications(listOf("n3"), "ios", 1700000000.0)
        assertTrue(bodies[2].contains("\"shown_at\":"), bodies[2])
        assertEquals(3, io.github.enricof64.eri.shared.net.SectionsApi("https://assist.example", "sbmcp_x", http).notificationsUnread("tasks"))
        assertTrue(urls[3].contains("app=tasks"))
    }

    @Test fun statusAndStaleResultsDecode() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val json = headersOf(HttpHeaders.ContentType, "application/json")
        val engine = MockEngine { req ->
            seen += req
            when (req.url.encodedPath) {
                "/v1/app/push/status" -> respond(
                    """{"registered":true,"healthy":false,"reason":"token_revoked","configured":true,"stale":true}""", headers = json)
                else -> respond(
                    """{"sent":0,"failed":1,"results":[{"device_id":"dev1","ok":false,"status":0,"stale":true,"error":"x"}]}""", headers = json)
            }
        }
        val api = BrainApi("https://assist.example", "sbmcp_x", brainHttpClient(engine))
        val st = api.pushStatus("dev1")
        assertFalse(st.healthy); assertEquals("token_revoked", st.reason)
        assertEquals("dev1", seen[0].url.parameters["device_id"])
        val r = api.testPush("dev1")
        assertEquals(0, r.sent); assertTrue(r.results.single().stale)
    }

    @Test fun reRegistrationNeverDowngradesToPlaintext() {
        val now = 100L * PushSyncPolicy.REKEY_MIN_GAP_MS
        assertEquals(PushSyncPolicy.KeysAction.SEND_KEYS, PushSyncPolicy.keysAction(true, fromDistributor = false, lastRekeyMs = null, nowMs = now))
        // no keys stored: fresh endpoint + keys, not a plaintext registration
        assertEquals(PushSyncPolicy.KeysAction.FRESH_ENDPOINT, PushSyncPolicy.keysAction(false, fromDistributor = false, lastRekeyMs = null, nowMs = now))
        assertEquals(PushSyncPolicy.KeysAction.WAIT, PushSyncPolicy.keysAction(false, false, now - 1000, now))
        assertEquals(PushSyncPolicy.KeysAction.FRESH_ENDPOINT, PushSyncPolicy.keysAction(false, false, now - PushSyncPolicy.REKEY_MIN_GAP_MS - 1, now))
        // the distributor itself gave no keys: nothing better to ask for (no loop)
        assertEquals(PushSyncPolicy.KeysAction.REGISTER_PLAIN, PushSyncPolicy.keysAction(false, fromDistributor = true, lastRekeyMs = null, nowMs = now))
    }

    @Test fun clearTextIsDroppedOnlyWhenKeysWereRegistered() {
        assertTrue(PushSyncPolicy.acceptMessage(decrypted = true, keysRegistered = true))
        assertFalse(PushSyncPolicy.acceptMessage(decrypted = false, keysRegistered = true))
        assertTrue(PushSyncPolicy.acceptMessage(decrypted = false, keysRegistered = false))
        assertTrue(PushSyncPolicy.acceptMessage(decrypted = true, keysRegistered = false))
    }
}
