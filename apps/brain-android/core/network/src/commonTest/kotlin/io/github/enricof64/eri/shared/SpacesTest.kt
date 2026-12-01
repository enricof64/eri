// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.HistoryApi
import io.github.enricof64.eri.shared.net.SpacesApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceList
import io.github.enricof64.eri.shared.spaces.SpaceMemberBody
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.shared.spaces.SpaceStore
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only («Acme Care» is a made-up project, alice/bob made-up people).
class SpacesTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val other = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W4"
    private val personal = Space("personal:alice", "personal", "Personale", role = "owner")
    private val lavoro = Space(work, "work", "Lavoro", color = "#3366cc", role = "owner")
    private val twoSpaces = SpaceList(listOf(personal, lavoro), "personal:alice", enabled = true)

    private suspend fun stores(): Triple<PersistentProfileStore, SpaceStore, InMemoryKeyValueStorage> {
        val kv = InMemoryKeyValueStorage()
        val profiles = PersistentProfileStore(kv, InMemorySecretStorage())
        profiles.save(Profile("p1", "Alice"), "sbmcp_alice")
        profiles.save(Profile("p2", "Bob"), "sbmcp_bob")
        return Triple(profiles, SpaceStore(kv, profiles), kv)
    }

    // ── rules ───────────────────────────────────────────────────────────────
    @Test fun idsAreRecognised() {
        assertTrue(SpaceRules.isWorkId(work))
        assertFalse(SpaceRules.isWorkId("ws_short"))
        assertFalse(SpaceRules.isWorkId("ws_01hzy3k4m5n6p7q8r9s0t1v2w3"))   // Crockford upper case only
        assertTrue(SpaceRules.isPersonalId("personal:alice"))
        assertFalse(SpaceRules.isPersonalId("personal:"))
        assertFalse(SpaceRules.isValidId("w-abcdefgh"))
    }

    @Test fun switcherNeedsTheFlagAndTwoSpaces() {
        assertFalse(SpaceRules.switcherVisible(SpaceSnapshot(enabled = false, spaces = listOf(personal, lavoro))))
        assertFalse(SpaceRules.switcherVisible(SpaceSnapshot(enabled = true, spaces = listOf(personal))))
        assertTrue(SpaceRules.switcherVisible(SpaceSnapshot(enabled = true, spaces = listOf(personal, lavoro))))
    }

    @Test fun activeWorkIsNullWhenOffOrUnknown() {
        assertEquals(lavoro, SpaceRules.activeWork(SpaceSnapshot(true, listOf(personal, lavoro), work)))
        assertNull(SpaceRules.activeWork(SpaceSnapshot(false, listOf(personal, lavoro), work)))
        assertNull(SpaceRules.activeWork(SpaceSnapshot(true, listOf(personal), work)))
        assertNull(SpaceRules.activeWork(SpaceSnapshot(true, listOf(personal, lavoro), "personal:alice")))
    }

    @Test fun managementAndPreferencesNeverCarryTheHeader() {
        assertFalse(SpaceRules.sendsHeader("/v1/mail/cards/mc_x/send"))   // SPEC §263: a personal mailbox is never reached through a space
        assertTrue(SpaceRules.sendsHeader("/v1/history/conversations"))
        assertTrue(SpaceRules.sendsHeader("/v1/code/sessions/abc"))
        assertTrue(SpaceRules.sendsHeader("/v1/code/connections"))
        assertFalse(SpaceRules.sendsHeader("/v1/app/spaces"))
        assertFalse(SpaceRules.sendsHeader("/v1/app/spaces/$work/members"))
        assertFalse(SpaceRules.sendsHeader("/v1/app/admin/settings/spaces"))
        assertFalse(SpaceRules.sendsHeader("/v1/agenda/prefs"))
        assertFalse(SpaceRules.sendsHeader("/v1/skills/settings"))
        assertFalse(SpaceRules.sendsHeader("/v1/app/push/register"))
        assertFalse(SpaceRules.sendsHeader("/v1/code/connections/c1/spaces"))
        assertFalse(SpaceRules.sendsHeader("/v1/code/connections/c1/spaces/$work"))
        assertFalse(SpaceRules.sendsHeader("/v1/me"))
    }

    @Test fun secondBrainSwitchesOnlyItsSpaceAwareSections() {
        assertTrue(SpaceRules.secondBrainSendsHeader("/v1/app/memory-list"))
        assertTrue(SpaceRules.secondBrainSendsHeader("/v1/app/journal"))
        assertTrue(SpaceRules.secondBrainSendsHeader("/v1/app/notifications/unread-count"))
        assertFalse(SpaceRules.secondBrainSendsHeader("/v1/app/today"))
        assertFalse(SpaceRules.secondBrainSendsHeader("/v1/app/calendar"))
        assertFalse(SpaceRules.secondBrainSendsHeader("/v1/assist"))
    }

    @Test fun deepLinkSpaceIsReadAndChecked() {
        assertEquals(work, SpaceRules.spaceOfLink("brain://chat/c1?space=$work"))
        assertEquals("personal:alice", SpaceRules.spaceOfLink("brain://code/s1?space=personal%3Aalice"))
        assertNull(SpaceRules.spaceOfLink("brain://chat/c1"))
        assertNull(SpaceRules.spaceOfLink("brain://chat/c1?space=../../etc"))
        assertNull(SpaceRules.spaceOfLink(null))
    }

    // ── store ───────────────────────────────────────────────────────────────
    @Test fun selectionIsPerProfileAndNeverSurvivesARun() = runTest {
        val (profiles, store, kv) = stores()
        store.update("p1", twoSpaces)
        assertEquals(lavoro, store.select("p1", work))
        assertEquals(work, store.activeWork("p1")?.id)
        assertNull(store.activeWork("p2"))                               // bob's profile untouched
        // SPEC §131: no client keeps a remembered space; the list is kept, the choice is not
        val reloaded = SpaceStore(kv, profiles)
        assertNull(reloaded.activeWork("p1"))
        assertEquals(listOf(personal, lavoro), reloaded.snapshot("p1").spaces)
        assertNull(reloaded.headerFor("sbmcp_alice", "/v1/history/conversations"))
        assertNull(reloaded.headerFor("sbmcp_alice", "/v1/app/memory-list", SpaceRules::secondBrainSendsHeader))
    }

    @Test fun aChoiceWrittenByAnOlderBuildIsDroppedOnLoad() = runTest {
        val (profiles, _, kv) = stores()
        // what the Second Brain switcher persisted before the lens
        kv.putString("spaces.v1", Json.encodeToString(
            kotlinx.serialization.builtins.MapSerializer(kotlinx.serialization.serializer<String>(), SpaceSnapshot.serializer()),
            mapOf("p1" to SpaceSnapshot(true, listOf(personal, lavoro), work)),
        ))
        val store = SpaceStore(kv, profiles)
        assertNull(store.activeWork("p1"))
        assertEquals(listOf(lavoro), SpaceRules.workSpaces(store.snapshot("p1")))
        assertNull(store.headerFor("sbmcp_alice", "/v1/app/journal", SpaceRules::secondBrainSendsHeader))
    }

    @Test fun workSpacesAreEveryWorkSpaceWithTheFlagOn() {
        val cliente = Space(other, "work", "Cliente")
        assertEquals(listOf(lavoro, cliente), SpaceRules.workSpaces(SpaceSnapshot(true, listOf(personal, lavoro, cliente))))
        assertEquals(emptyList<Space>(), SpaceRules.workSpaces(SpaceSnapshot(false, listOf(personal, lavoro))))
        assertEquals(emptyList<Space>(), SpaceRules.workSpaces(SpaceSnapshot(true, listOf(personal))))
    }

    @Test fun unknownSpaceCannotBeSelected() = runTest {
        val (_, store, _) = stores()
        store.update("p1", twoSpaces)
        assertFailsWith<IllegalArgumentException> { store.select("p1", other) }
        assertNull(store.activeWork("p1"))
    }

    @Test fun aSpaceThatDisappearsFallsBackToPersonal() = runTest {
        val (_, store, _) = stores()
        store.update("p1", twoSpaces)
        store.select("p1", work)
        store.update("p1", SpaceList(listOf(personal), "personal:alice", enabled = true))   // left the space
        assertNull(store.activeWork("p1"))
        store.update("p1", twoSpaces)
        assertNull(store.activeWork("p1"))                               // not re-selected by itself
    }

    @Test fun flagOffMeansPersonalEvenWithAStoredChoice() = runTest {
        val (_, store, _) = stores()
        store.update("p1", twoSpaces)
        store.select("p1", work)
        store.update("p1", SpaceList(listOf(personal), "personal:alice", enabled = false))
        assertNull(store.activeWork("p1"))
        assertNull(store.headerFor("sbmcp_alice", "/v1/history/conversations"))
    }

    @Test fun headerFollowsTheTokensProfileOnly() = runTest {
        val (_, store, _) = stores()
        store.update("p1", twoSpaces)
        store.select("p1", work)
        assertEquals(work, store.headerFor("sbmcp_alice", "/v1/history/conversations"))
        assertNull(store.headerFor("sbmcp_bob", "/v1/history/conversations"))     // second person: never
        assertNull(store.headerFor("sbmcp_unknown", "/v1/history/conversations"))
        assertNull(store.headerFor("sbmcp_alice", "/v1/app/spaces"))
        assertNull(store.headerFor("sbmcp_alice", "/v1/app/today", SpaceRules::secondBrainSendsHeader))
        store.forget("p1")
        assertNull(store.headerFor("sbmcp_alice", "/v1/history/conversations"))
    }

    // ── HTTP ────────────────────────────────────────────────────────────────
    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    @Test fun theClientAddsTheHeaderOnlyInAWorkSpace() = runTest {
        val (_, store, _) = stores()
        val seen = mutableListOf<HttpRequestData>()
        val http = brainHttpClient(MockEngine { req ->
            seen += req
            respond("""{"results":[],"next_before":null}""", HttpStatusCode.OK, json)
        }, spaces = store::headerFor)
        val history = HistoryApi("https://assist.example", "sbmcp_alice", http)
        history.projects()
        assertNull(seen.last().headers[SpaceRules.HEADER])               // nothing chosen: exactly as before
        store.update("p1", twoSpaces)
        store.select("p1", work)
        history.projects()
        assertEquals(work, seen.last().headers[SpaceRules.HEADER])
        HistoryApi("https://assist.example", "sbmcp_bob", http).projects()
        assertNull(seen.last().headers[SpaceRules.HEADER])
    }

    @Test fun helloCarriesTheSpaceOnlyWhenSet() {
        val base = ClientMessage.Hello(deviceId = "d1", appVersion = "0.1", mode = AssistMode.APP)
        assertFalse("space_id" in WsCodec.encode(base))
        val obj = Json.parseToJsonElement(WsCodec.encode(base.copy(spaceId = work))).jsonObject
        assertEquals(work, obj["space_id"]!!.jsonPrimitive.content)
    }

    @Test fun spacesApiReadsTheListAndTheGatewaysErrorCode() = runTest {
        val bodies = mutableListOf<String>()
        val seen = mutableListOf<HttpRequestData>()
        var status = HttpStatusCode.OK
        var body = """{"spaces":[{"id":"personal:alice","kind":"personal","name":"Personale"},
            {"id":"$work","kind":"work","name":"Lavoro","role":"owner","scope_id":"w-abcdefgh","extra":1}],
            "default_space":"personal:alice","enabled":true}"""
        var headers = json
        val api = SpacesApi("https://assist.example", "sbmcp_alice", brainHttpClient(MockEngine { req ->
            seen += req; bodies += req.body.toByteArray().decodeToString()
            respond(body, status, headers)
        }))
        val list = api.list()
        assertTrue(list.enabled)
        assertEquals(2, list.spaces.size)
        assertTrue(list.spaces[1].isWork && list.spaces[1].canManage)
        assertEquals("/v1/app/spaces", seen.last().url.encodedPath)

        body = """{"user_id":"bob","role":"member","project_scope":"all","code":true}"""
        api.addMember(work, SpaceMemberBody("bob", code = true))
        val sent = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("bob", sent["user_id"]!!.jsonPrimitive.content)
        assertEquals("true", sent["code"]!!.jsonPrimitive.content)

        status = HttpStatusCode.UnprocessableEntity
        body = """{"detail":"guests are invited with the guest flow"}"""
        headers = headersOf(HttpHeaders.ContentType to listOf("application/json"), "X-Error-Code" to listOf("space.guest_phase4"))
        val e = assertFailsWith<BrainApiException> { api.addMember(work, SpaceMemberBody("carol")) }
        assertEquals("space.guest_phase4", e.code)
        assertEquals(422, e.status)
    }

    /**
     * Sistema → Spazi showed no «Crea» with spaces on (2026-10-15): the data path
     * is right — this is the real `/v1/spaces` body of mem0-api (nulls, extra
     * keys, `admin_read_all`) and a refresh after the flip replaces the snapshot
     * read before it. What was stale was the screen's activity-scoped
     * ViewModel, which loaded once; it now mirrors this snapshot and reloads on
     * resume (SpacesViewModel, SpacesScreen).
     */
    @Test fun aRefreshAfterTheFlipReplacesTheSnapshotReadBefore() = runTest {
        val (profiles, store, _) = stores()
        profiles.save(Profile("p1", "Alice", serverUrl = "https://assist.example"), "sbmcp_alice")
        profiles.setActive("p1")
        var body = """{"spaces": [{"id": "personal:alice", "kind": "personal", "name": "Personale",
            "color": null, "icon": null, "status": "active", "role": "owner", "project_scope": "all",
            "scope_id": "alice", "slug": null, "instructions": "", "created_by": "api",
            "created_at": null}], "default_space": "personal:alice", "enabled": false}"""
        val http = brainHttpClient(MockEngine { respond(body, HttpStatusCode.OK, json) })
        val repo = BrainRepository(profiles, http, store)
        assertFalse(repo.refreshSpaces()!!.enabled)
        assertFalse(store.snapshot("p1").enabled)
        body = body.replace("\"enabled\": false", "\"enabled\": true")
        val after = repo.refreshSpaces()!!
        assertTrue(after.enabled)
        assertTrue(store.state.value["p1"]!!.enabled)          // what the screen now observes
        assertEquals(listOf("personal:alice"), after.spaces.map { it.id })
        body = """{"spaces": [{"id": "personal:alice", "kind": "personal", "name": "Personale",
            "role": "owner", "created_at": null}, {"id": "$work", "kind": "work", "name": "Lavoro",
            "color": null, "icon": null, "status": "active", "role": "owner", "project_scope": "all",
            "scope_id": "w-2afm0pmb", "slug": "lavoro", "instructions": "", "created_by": "alice",
            "created_at": "2026-10-15T11:58:00+00:00", "admin_read_all": true}],
            "default_space": "personal:alice", "enabled": true}"""
        val two = repo.refreshSpaces()!!
        assertTrue(two.enabled && two.spaces.last().isWork && two.spaces.last().canManage)
        assertEquals(true, two.spaces.last().adminReadAll)
    }

    @Test
    fun listsOfEverySpaceNeverCarryTheHeader() {
        // SPEC §78: ERI Chat's «Recenti» / «Progetti» of every space are the person's own view
        assertFalse(SpaceRules.sendsHeader("/v1/history/spaces/conversations"))
        assertFalse(SpaceRules.sendsHeader("/v1/history/spaces/projects?archived=false"))
        assertTrue(SpaceRules.sendsHeader("/v1/history/conversations"))
    }
}
