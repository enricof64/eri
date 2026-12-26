// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith

// The server's per-person assistant name is cached in the profile (fictional data).
class AssistantNameCacheTest {
    private val alice = Profile("p-alice", "Alice", serverUrl = "https://assist.example.com", userId = "alice")
    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    private suspend fun store() = PersistentProfileStore(InMemoryKeyValueStorage(), InMemorySecretStorage()).also { it.save(alice, "sbmcp_x") }

    @Test fun refreshCachesTheNameAndTheSource() = runTest {
        val st = store()
        val repo = BrainRepository(st, brainHttpClient(MockEngine {
            respond("""{"user_id":"alice","assistant_name":"Nova","assistant_name_source":"user"}""", headers = json)
        }))
        assertEquals("Nova", repo.refreshAssistantName(alice.id))
        assertEquals("Nova", st.state.value.active?.assistantName)
        assertEquals("user", st.state.value.active?.assistantNameSource)
    }

    @Test fun olderServerOrNoNetworkKeepsTheCachedName() = runTest {
        val st = store()
        BrainRepository(st, brainHttpClient(MockEngine { respond("""{"user_id":"alice","assistant_name":"Nova"}""", headers = json) })).refreshAssistantName(alice.id)
        val legacy = BrainRepository(st, brainHttpClient(MockEngine { respond("""{"user_id":"alice"}""", headers = json) }))
        assertEquals("Nova", legacy.refreshAssistantName(alice.id))
        val down = BrainRepository(st, brainHttpClient(MockEngine { respond("boom", HttpStatusCode.BadGateway) }))
        assertEquals("Nova", down.refreshAssistantName(alice.id))
        assertEquals("Nova", st.state.value.active?.assistantName)
    }

    @Test fun aNameTheClientWouldRefuseIsNeverCached() = runTest {
        val st = store()
        BrainRepository(st, brainHttpClient(MockEngine { respond("""{"user_id":"alice","assistant_name":"Nova"}""", headers = json) })).refreshAssistantName(alice.id)
        val long = "N".repeat(200)
        val hostile = BrainRepository(st, brainHttpClient(MockEngine { respond("""{"user_id":"alice","assistant_name":"$long"}""", headers = json) }))
        assertEquals("Nova", hostile.refreshAssistantName(alice.id))
        assertEquals("Nova", st.state.value.active?.assistantName)
        val odd = BrainRepository(st, brainHttpClient(MockEngine { respond("""{"user_id":"alice","assistant_name":"<b>x</b>"}""", headers = json) }))
        assertEquals("Nova", odd.refreshAssistantName(alice.id))
    }

    @Test fun setSendsThePutThenRereadsMe() = runTest {
        val st = store()
        val seen = mutableListOf<String>()
        val repo = BrainRepository(st, brainHttpClient(MockEngine { req ->
            seen += req.method.value + " " + req.url.encodedPath
            if (req.method == HttpMethod.Put) respond("""{"ok":true}""", headers = json)
            else respond("""{"user_id":"alice","assistant_name":"Luna","assistant_name_source":"user"}""", headers = json)
        }))
        assertEquals("Luna", repo.setAssistantName("Luna"))
        assertEquals(listOf("PUT /v1/me/assistant-name", "GET /v1/me"), seen)
        assertEquals("Luna", st.state.value.active?.assistantName)
    }

    @Test fun invalidNameSurfacesTheServersStableCode() = runTest {
        val st = store()
        val repo = BrainRepository(st, brainHttpClient(MockEngine {
            respond("""{"error":{"code":"assistant_name.invalid","message":"no"}}""", HttpStatusCode.UnprocessableEntity, json)
        }))
        val e = assertFailsWith<BrainApiException> { repo.setAssistantName("<x>") }
        assertEquals(422, e.status)
        assertEquals("assistant_name.invalid", e.code)
    }
}
