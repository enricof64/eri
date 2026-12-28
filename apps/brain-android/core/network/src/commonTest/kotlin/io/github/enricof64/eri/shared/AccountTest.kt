// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.Me
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountController
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.LogoutUi
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ReplaceError
import io.github.enricof64.eri.shared.profile.ReplaceResult
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.shared.profile.tokenPrefix
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional users and tokens only.
class AccountTest {

    private val secrets = InMemorySecretStorage()
    private val store = PersistentProfileStore(InMemoryKeyValueStorage(), secrets)
    private var clock = 1_000L
    private val watch = SessionWatch(store) { clock }

    /** The fake `/v1/me`: token → user, anything else 401, "down" → network error. */
    private val users = mutableMapOf("sbmcp_alice_old" to "alice", "sbmcp_alice_new" to "alice", "sbmcp_bob" to "bob")
    private var serverDown = false
    private val verified = mutableListOf<Pair<String, String>>()
    private val manager = AccountManager(store, { server, token ->
        verified += server to token
        if (serverDown) throw BrainApiException(0, "network", "unreachable")
        val user = users[token] ?: throw BrainApiException(401, "invalid_token", "revoked")
        Me(userId = user, displayName = user.replaceFirstChar { it.uppercase() })
    }, watch)

    private suspend fun alice(): Profile {
        val p = Profile("p-alice", "Alice", serverUrl = "https://brain.example", userId = "alice")
        store.save(p, "sbmcp_alice_old")
        return p
    }

    // ── token prefix ───────────────────────────────────────────────────────

    @Test fun prefixNeverShowsTheWholeToken() {
        assertEquals("sbmcp_abcd…", tokenPrefix("sbmcp_abcdefghijklmnopqrstuvwxyz0123"))
        assertEquals("a…", tokenPrefix("abc"))
        assertEquals("", tokenPrefix("  "))
        val short = tokenPrefix("sbmcp_xy")
        assertTrue(short.length < "sbmcp_xy".length + 1 && !short.contains("xy"))
    }

    // ── replace token ──────────────────────────────────────────────────────

    @Test fun pairingQrIsRedeemedThenVerifiedLikeAToken() = runTest {
        alice()
        val redeemed = mutableListOf<String>()
        val m = AccountManager(store, { _, token ->
            Me(userId = users[token] ?: throw BrainApiException(401, "invalid_token", "revoked"))
        }, watch) { _, code -> redeemed += code; if (code.endsWith("bob")) "sbmcp_bob" else "sbmcp_alice_new" }
        val invite = io.github.enricof64.eri.shared.profile.ProfileInvite("https://brain.example", "", null, pairingCode = "sbpair_" + "a".repeat(20))
        assertIs<ReplaceResult.Replaced>(m.replaceFromInvite("p-alice", invite))
        assertEquals("sbmcp_alice_new", store.token("p-alice"))
        // a code that yields another user's token never replaces Alice's
        val other = invite.copy(pairingCode = "sbpair_" + "a".repeat(17) + "bob")
        assertEquals(ReplaceError.OTHER_USER, (m.replaceFromInvite("p-alice", other) as ReplaceResult.Failed).error)
        assertEquals("sbmcp_alice_new", store.token("p-alice"))
        // an app without the redeemer cannot use a new QR
        assertIs<ReplaceResult.Failed>(manager.replaceFromInvite("p-alice", invite))
    }

    @Test fun validTokenReplacesTheOldOne() = runTest {
        alice()
        val r = manager.replaceToken("p-alice", "  sbmcp_alice_new ")
        assertIs<ReplaceResult.Replaced>(r)
        assertEquals("sbmcp_alice_new", store.token("p-alice"))
        assertEquals("https://brain.example" to "sbmcp_alice_new", verified.single())
        assertEquals("p-alice", store.state.value.activeId)
    }

    @Test fun rejectedTokenKeepsTheOldOne() = runTest {
        alice()
        val r = manager.replaceToken("p-alice", "sbmcp_wrong")
        assertEquals(ReplaceError.REJECTED, (r as ReplaceResult.Failed).error)
        assertEquals("sbmcp_alice_old", store.token("p-alice"))
    }

    @Test fun unreachableServerNeverReplacesUnverified() = runTest {
        alice()
        serverDown = true
        val r = manager.replaceToken("p-alice", "sbmcp_alice_new")
        assertEquals(ReplaceError.UNREACHABLE, (r as ReplaceResult.Failed).error)
        assertEquals("sbmcp_alice_old", store.token("p-alice"))
    }

    @Test fun anotherUsersTokenIsRefused() = runTest {
        alice()
        val r = manager.replaceToken("p-alice", "sbmcp_bob")
        assertEquals(ReplaceError.OTHER_USER, (r as ReplaceResult.Failed).error)
        assertEquals("sbmcp_alice_old", store.token("p-alice"))
        assertEquals("alice", store.state.value.active!!.userId)
    }

    @Test fun blankTokenIsNotEvenSent() = runTest {
        alice()
        assertEquals(ReplaceError.BLANK, (manager.replaceToken("p-alice", "   ") as ReplaceResult.Failed).error)
        assertTrue(verified.isEmpty())
    }

    @Test fun qrCanMoveTheProfileToANewServerAddress() = runTest {
        alice()
        val r = manager.replaceToken("p-alice", "sbmcp_alice_new", "brain.lan.example/")
        assertEquals("https://brain.lan.example", (r as ReplaceResult.Replaced).profile.serverUrl)
        assertEquals("https://brain.lan.example", store.state.value.active!!.serverUrl)
    }

    // ── session watch (401 anywhere) ───────────────────────────────────────

    @Test fun unauthorizedOnTheActiveTokenMarksItRejected() = runTest {
        alice()
        watch.observe("sbmcp_alice_old", 401)
        assertEquals(setOf("p-alice"), watch.state.value.rejected)
        clock = 2_000
        watch.observe("sbmcp_alice_old", 200)
        assertTrue(watch.state.value.rejected.isEmpty())
        assertEquals(2_000L, watch.state.value.lastOk["p-alice"])
    }

    @Test fun unauthorizedOnAnotherTokenIsIgnored() = runTest {
        alice()
        watch.observe("sbmcp_being_verified", 401)
        watch.observe("sbmcp_alice_old", 500)
        assertTrue(watch.state.value.rejected.isEmpty())
    }

    @Test fun replacingTheTokenClearsTheBanner() = runTest {
        alice()
        watch.observe("sbmcp_alice_old", 401)
        manager.replaceToken("p-alice", "sbmcp_alice_new")
        assertTrue(watch.state.value.rejected.isEmpty())
    }

    @Test fun httpClientReportsEveryAuthenticatedResponse() = runTest {
        alice()
        val engine = MockEngine { respond("""{"error":{"code":"invalid_token","message":"revoked"}}""", HttpStatusCode.Unauthorized,
            headersOf(HttpHeaders.ContentType, "application/json")) }
        val api = BrainApi("https://brain.example", "sbmcp_alice_old", brainHttpClient(engine, watch::observe))
        runCatching { api.today() }
        assertEquals(setOf("p-alice"), watch.state.value.rejected)
    }

    // ── logout ─────────────────────────────────────────────────────────────

    private class FakeHooks(var pending: Int, var syncWorks: Boolean, override val canKeepLocal: Boolean) : LogoutHooks {
        val cleaned = mutableListOf<Pair<String, Boolean>>()
        override suspend fun unsynced(profile: Profile) = pending
        override suspend fun syncNow(profile: Profile): Int { if (syncWorks) pending = 0; return pending }
        override suspend fun cleanup(profile: Profile, keepLocal: Boolean) { cleaned += profile.id to keepLocal }
    }

    private fun TestScope.controller(hooks: LogoutHooks) = AccountController(manager, hooks, backgroundScope).also { runCurrent() }

    @Test fun pageShowsOnlyThePrefix() = runTest {
        alice()
        val c = controller(FakeHooks(0, true, true))
        val ui = c.state.value
        assertEquals("Alice", ui.profile!!.name)
        assertFalse(ui.tokenPrefix!!.contains("old"))
        assertTrue(ui.tokenPrefix!!.endsWith("…"))
    }

    @Test fun logoutWithNothingPendingWipesTheToken() = runTest {
        alice()
        val hooks = FakeHooks(0, true, true)
        val c = controller(hooks)
        c.startLogout(); runCurrent()
        assertEquals(LogoutUi.Step.CONFIRM, c.state.value.logout!!.step)
        c.confirmLogout(); runCurrent()
        assertNull(store.state.value.active)
        assertNull(store.token("p-alice"))
        assertTrue(secrets.map.isEmpty())
        assertEquals(listOf("p-alice" to false), hooks.cleaned)
        assertNull(c.state.value.logout)
    }

    @Test fun logoutAsksTheServerToRevokeTheTokenBeforeWipingIt() = runTest {
        alice()
        val revoked = mutableListOf<Pair<String, String>>()
        val mgr = AccountManager(store, { _, _ -> Me(userId = "alice") }, watch, revokeToken = { server, token -> revoked += server to token; true })
        mgr.logout("p-alice")
        assertEquals(listOf("https://brain.example" to "sbmcp_alice_old"), revoked)
        assertNull(store.token("p-alice"))
    }

    @Test fun anOwnTokenIsRevokedBeforeTheLocalWipeRuns() = runTest {
        store.save(Profile("p-own", "Alice", serverUrl = "https://brain.example", userId = "alice"), "sbmcp_alice_own")
        val order = mutableListOf<String>()
        val mgr = AccountManager(store, { _, _ -> Me(userId = "alice") }, watch, revokeToken = { _, _ -> order += "revoke"; true })
        mgr.logout("p-own") { order += "wipe" }
        assertEquals(listOf("revoke", "wipe"), order)
    }

    @Test fun logoutOfASharedProfileForgetsTheTokenLocallyAndNeverRevokesIt() = runTest {
        store.save(Profile("p-shared", "Alice", serverUrl = "https://brain.example", userId = "alice", shared = true), "sbmcp_alice_old")
        val revoked = mutableListOf<Pair<String, String>>()
        val cleaned = mutableListOf<String>()
        val mgr = AccountManager(store, { _, _ -> Me(userId = "alice") }, watch, revokeToken = { server, token -> revoked += server to token; true })
        mgr.logout("p-shared") { cleaned += it.id }
        assertTrue(revoked.isEmpty(), "ERI Brain's own token must stay valid on the server")
        assertNull(store.token("p-shared"))
        assertNull(store.state.value.active)
        assertEquals(listOf("p-shared"), cleaned)
    }

    @Test fun aLegacyProfileWithoutTheFieldIsRevokedAsBefore() = runTest {
        val kv = InMemoryKeyValueStorage()
        kv.putString("profiles.v1", """[{"id":"p-old","name":"Alice","server_url":"https://brain.example","user_id":"alice"}]""")
        val old = PersistentProfileStore(kv, secrets)
        old.save(old.state.value.profiles.single(), "sbmcp_alice_old")
        assertFalse(old.state.value.profiles.single().shared)
        val revoked = mutableListOf<String>()
        AccountManager(old, { _, _ -> Me(userId = "alice") }, revokeToken = { _, token -> revoked += token; true }).logout("p-old")
        assertEquals(listOf("sbmcp_alice_old"), revoked)
    }

    @Test fun theSharedFlagSurvivesARestart() = runTest {
        val kv = InMemoryKeyValueStorage()
        PersistentProfileStore(kv, secrets).save(Profile("p-s", "Alice", shared = true), "sbmcp_alice_old")
        assertTrue(PersistentProfileStore(kv, secrets).state.value.profiles.single().shared)
    }

    @Test fun replacingTheTokenWithAnOwnOneClearsTheSharedFlagAndASharedOneSetsIt() = runTest {
        store.save(Profile("p-alice", "Alice", serverUrl = "https://brain.example", userId = "alice", shared = true), "sbmcp_alice_old")
        manager.replaceToken("p-alice", "sbmcp_alice_new")
        assertFalse(store.state.value.profiles.single().shared)
        manager.replaceToken("p-alice", "sbmcp_alice_old", shared = true)
        assertTrue(store.state.value.profiles.single().shared)
    }

    @Test fun logoutStillWipesWhenTheRevokeFails() = runTest {
        alice()
        val mgr = AccountManager(store, { _, _ -> Me(userId = "alice") }, watch, revokeToken = { _, _ -> throw BrainApiException(0, "network", "down") })
        mgr.logout("p-alice")
        assertNull(store.token("p-alice"))
        assertNull(store.state.value.active)
    }

    @Test fun unsyncedDataIsNeverDeletedByAPlainConfirm() = runTest {
        alice()
        val hooks = FakeHooks(3, false, true)
        val c = controller(hooks)
        c.startLogout(); runCurrent()
        val l = c.state.value.logout!!
        assertEquals(LogoutUi.Step.UNSYNCED, l.step); assertEquals(3, l.unsynced)
        c.confirmLogout(); runCurrent()
        assertEquals("sbmcp_alice_old", store.token("p-alice"))
        assertTrue(hooks.cleaned.isEmpty())
    }

    @Test fun syncFirstThatFailsWarnsAgain() = runTest {
        alice()
        val c = controller(FakeHooks(2, false, true))
        c.startLogout(); runCurrent()
        c.syncBeforeLogout(); runCurrent()
        val l = c.state.value.logout!!
        assertEquals(LogoutUi.Step.UNSYNCED, l.step); assertTrue(l.syncFailed)
        assertEquals("sbmcp_alice_old", store.token("p-alice"))
    }

    @Test fun syncFirstThatWorksLeadsToThePlainConfirm() = runTest {
        alice()
        val hooks = FakeHooks(2, true, true)
        val c = controller(hooks)
        c.startLogout(); runCurrent()
        c.syncBeforeLogout(); runCurrent()
        assertEquals(LogoutUi.Step.CONFIRM, c.state.value.logout!!.step)
        c.confirmLogout(); runCurrent()
        assertEquals(listOf("p-alice" to false), hooks.cleaned)
    }

    @Test fun keepOnDeviceLogsOutButKeepsLocalData() = runTest {
        alice()
        val hooks = FakeHooks(2, false, true)
        val c = controller(hooks)
        c.startLogout(); runCurrent()
        c.confirmLogout(keepLocal = true); runCurrent()
        assertNull(store.token("p-alice"))
        assertEquals(listOf("p-alice" to true), hooks.cleaned)
    }

    @Test fun keepIsRefusedWhereTheAppCannotKeep() = runTest {
        alice()
        val hooks = FakeHooks(2, false, canKeepLocal = false)
        val c = controller(hooks)
        c.startLogout(); runCurrent()
        c.confirmLogout(keepLocal = true); runCurrent()
        assertTrue(hooks.cleaned.isEmpty())
        c.confirmLogout(discardUnsynced = true); runCurrent()
        assertEquals(listOf("p-alice" to false), hooks.cleaned)
    }

    @Test fun removingOneOfTwoProfilesSwitchesToTheOther() = runTest {
        alice()
        store.save(Profile("p-bob", "Bob", userId = "bob"), "sbmcp_bob")
        val c = controller(FakeHooks(0, true, true))
        assertEquals(listOf("p-bob"), c.state.value.others.map { it.id })
        c.startLogout("p-alice"); runCurrent()
        c.confirmLogout(); runCurrent()
        assertEquals("p-bob", store.state.value.active!!.id)
        assertEquals("sbmcp_bob", store.token("p-bob"))
    }

    @Test fun changeTokenFlowKeepsTheDialogOpenOnError() = runTest {
        alice()
        val c = controller(FakeHooks(0, true, true))
        c.openChangeToken()
        c.submitToken("sbmcp_wrong"); runCurrent()
        assertEquals(ReplaceError.REJECTED, c.state.value.change!!.error)
        c.submitToken("sbmcp_alice_new"); runCurrent()
        assertNull(c.state.value.change)
        assertTrue(c.state.value.replaced)
        assertEquals("sbmcp_alice_new", store.token("p-alice"))
    }
}
