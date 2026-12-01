// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.core.push

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.profile.ProfilesState
import io.github.enricof64.eri.shared.push.PushApp
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class PushRegistrarTest {
    private class MapStore : PushStore {
        val m = HashMap<String, Any>()
        override fun getString(key: String) = m[key] as String?
        override fun getLong(key: String) = m[key] as Long? ?: 0L
        override fun getBoolean(key: String) = m[key] as Boolean? ?: false
        override fun putString(key: String, value: String) { m[key] = value }
        override fun putLong(key: String, value: Long) { m[key] = value }
        override fun putBoolean(key: String, value: Boolean) { m[key] = value }
        override fun remove(key: String) { m.remove(key) }
    }

    private class FakeDistributor : PushDistributor {
        val calls = mutableListOf<String>()
        var has = true
        override fun register(instance: String, messageForDistributor: String) { calls += "register $instance $messageForDistributor" }
        override fun unregister(instance: String) { calls += "unregister $instance" }
        override fun ackDistributor(): String? = if (has) "io.heckel.ntfy" else null
        override fun hasDistributor() = has
        override fun anyInstalled() = has
    }

    private class FakeProfiles(profiles: List<Profile>, val tokens: MutableMap<String, String>) : ProfileStore {
        override val state: StateFlow<ProfilesState> = MutableStateFlow(ProfilesState(profiles, profiles.firstOrNull()?.id))
        override suspend fun save(profile: Profile, token: String?) = Unit
        override suspend fun remove(id: String) = Unit
        override suspend fun setActive(id: String) = Unit
        override suspend fun token(id: String): String? = tokens[id]
    }

    private val profile = Profile(id = "p1", name = "Casa", serverUrl = "https://brain.example")

    private inner class Rig(
        scope: CoroutineScope,
        status: HttpStatusCode = HttpStatusCode.OK,
        tokens: MutableMap<String, String> = mutableMapOf("p1" to "tok-1"),
        missingTokenError: String? = null,
        now: Long = 1_000_000L,
    ) {
        val store = MapStore()
        val distributor = FakeDistributor()
        val requests = mutableListOf<Pair<HttpMethod, String>>()
        val bodies = mutableListOf<String>()
        var published: PushState? = null
        val registrar = PushRegistrar(
            app = PushApp.CHAT, label = "ERI Chat",
            profiles = FakeProfiles(listOf(profile), tokens),
            http = brainHttpClient(MockEngine { req ->
                requests += req.method to req.url.encodedPath
                bodies += req.body.toByteArray().decodeToString()
                respond("{}", status, headersOf(HttpHeaders.ContentType, "application/json"))
            }),
            scope = scope, deviceId = { "dev-1" }, store = store, distributor = distributor,
            serverErrorPrefix = "Server: ", missingTokenError = missingTokenError,
            publish = { published = it }, clock = { now },
        )
    }

    @Test fun newEndpointRegistersOnTheServerWithAppKeysAndDevice() = runTest {
        val r = Rig(this)
        r.registrar.setEnabled(true)
        r.registrar.onNewEndpoint("p1", "https://ntfy.example/up1", "PUB", "AUTH")
        assertEquals(listOf(HttpMethod.Post to "/v1/app/push/register"), r.requests)
        val body = r.bodies.single()
        assertTrue("\"app\":\"chat\"" in body, body)
        assertTrue("dev-1" in body && "PUB" in body && "AUTH" in body && "https://ntfy.example/up1" in body, body)
        assertEquals(PushRegistrar.fingerprint("tok-1"), r.store.getString("sync.fp.p1"))
        assertEquals("https://ntfy.example/up1", r.store.getString("sync.endpoint.p1"))
        val st = r.published!!
        assertTrue(st.enabled && st.registered && st.profiles.getValue("p1").registered)
        assertNull(st.error)
    }

    @Test fun endpointForARemovedProfileClosesTheInstance() = runTest {
        val r = Rig(this)
        r.registrar.onNewEndpoint("gone", "https://ntfy.example/x", "PUB", "AUTH")
        assertEquals(listOf("unregister gone"), r.distributor.calls)
        assertTrue(r.requests.isEmpty())
    }

    @Test fun missingTokenStoresTheErrorInsteadOfSyncing() = runTest {
        val r = Rig(this, tokens = mutableMapOf(), missingTokenError = "Server: token assente")
        r.registrar.onNewEndpoint("p1", "https://ntfy.example/up1", "PUB", "AUTH")
        assertTrue(r.requests.isEmpty())
        assertEquals("Server: token assente", r.published!!.error)
    }

    @Test fun serverFailureIsShownWithThePrefix() = runTest {
        val r = Rig(this, status = HttpStatusCode.InternalServerError)
        r.registrar.onNewEndpoint("p1", "https://ntfy.example/up1", "PUB", "AUTH")
        assertTrue(r.store.getString("error.p1")!!.startsWith("Server: "))
        assertNull(r.store.getString("sync.fp.p1"))
        assertFalse(r.published!!.registered)
    }

    @Test fun neverRegistersWithoutKeysAsksForAFreshEndpoint() = runTest {
        val r = Rig(this)
        r.registrar.setEnabled(true)
        r.store.putString("endpoint.p1", "https://ntfy.example/old")   // no p256dh/auth stored
        r.registrar.syncAll()
        assertTrue(r.requests.isEmpty())
        assertEquals(listOf("unregister p1", "register p1 ERI Chat · Casa"), r.distributor.calls)
        assertEquals(1_000_000L, r.store.getLong("rekey.at.p1"))
    }

    @Test fun tokenChangeReRegistersAndAFreshRecordDoesNot() = runTest {
        val tokens = mutableMapOf("p1" to "tok-1")
        val r = Rig(this, tokens = tokens)
        r.registrar.setEnabled(true)
        r.registrar.onNewEndpoint("p1", "https://ntfy.example/up1", "PUB", "AUTH")
        r.registrar.syncAll()
        assertEquals(1, r.requests.size)   // same token, same endpoint, recent: nothing to do
        tokens["p1"] = "tok-2"
        r.registrar.syncAll()
        assertEquals(2, r.requests.size)
        assertEquals(PushRegistrar.fingerprint("tok-2"), r.store.getString("sync.fp.p1"))
    }

    @Test fun registerAllAsksTheDistributorThenSyncs() = runTest {
        val bg = CoroutineScope(Job())
        val r = Rig(bg)
        r.registrar.registerAll()
        assertTrue(r.distributor.calls.isEmpty())   // off: nothing
        r.registrar.setEnabled(true)
        r.store.putString("endpoint.p1", "https://ntfy.example/up1")
        r.store.putString("p256dh.p1", "PUB"); r.store.putString("auth.p1", "AUTH")
        r.registrar.registerAll()
        assertEquals(listOf("register p1 ERI Chat · Casa"), r.distributor.calls)
        bg.coroutineContext.job.children.toList().forEach { it.join() }   // the launched server sync
        assertEquals(listOf(HttpMethod.Post to "/v1/app/push/register"), r.requests)
    }

    @Test fun forgetProfileTellsTheServerThenDropsEverything() = runTest {
        val r = Rig(this)
        r.registrar.setEnabled(true)
        r.registrar.onNewEndpoint("p1", "https://ntfy.example/up1", "PUB", "AUTH")
        r.registrar.forgetProfile(profile)
        assertEquals(HttpMethod.Delete to "/v1/app/push/register", r.requests.last())
        assertTrue("\"app\":\"chat\"" in r.bodies.last())
        assertTrue(r.distributor.calls.contains("unregister p1"))
        assertTrue(r.store.m.keys.none { it.endsWith(".p1") }, r.store.m.keys.toString())
        assertTrue(r.store.getBoolean(PushRegistrar.KEY_ENABLED))   // the switch is the app's choice
    }

    @Test fun failedAndUnregisteredUpdateTheState() = runTest {
        val r = Rig(this)
        r.registrar.onNewEndpoint("p1", "https://ntfy.example/up1", "PUB", "AUTH")
        r.registrar.onFailed("p1", "NETWORK")
        assertEquals("NETWORK", r.published!!.error)
        assertFalse(r.published!!.profiles.getValue("p1").hasEndpoint)
        assertTrue(r.published!!.registered)   // still on the server until the distributor says otherwise
        r.registrar.onUnregistered("p1")
        assertFalse(r.published!!.registered)
    }
}
