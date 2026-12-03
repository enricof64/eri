// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.shared.spaces.ProjectsAccess
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceList
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceStore
import io.ktor.client.engine.mock.respond
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertSame

/**
 * SPEC 681, 834: the services iOS hands to the shared Progetti screens are the app's own objects (one repository, one space store);
 * there is no lens store any more. Fictional data only.
 */
class ProjectsEnvTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"

    private fun services(kv: InMemoryKeyValueStorage = InMemoryKeyValueStorage()): SharedBrainServices {
        val profiles = PersistentProfileStore(kv, InMemorySecretStorage())
        val spaces = SpaceStore(kv, profiles)
        val http = brainHttpClient()
        return SharedBrainServices(
            profiles, spaces, http, BrainRepository(profiles, http, spaces),
            SectionsRepository(profiles, http), CoroutineScope(Job()),
        )
    }

    @Test fun theRepositoryAndTheServicesShareTheSameSpaceStore() {
        val s = services()
        assertSame(s.spaces, s.repository.spaces)
        assertSame(s.profiles, s.repository.profiles)
    }

    @Test fun progettiExistsOnlyForAPersonWithAWorkSpace() = runTest {
        val s = services()
        s.profiles.save(Profile("p1", "Alice"), "sbmcp_x")
        s.profiles.save(Profile("p2", "Bob"), "sbmcp_y")
        s.spaces.update("p1", SpaceList(enabled = true, spaces = listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro"))))
        assertEquals(listOf(work), SpaceRules.workSpaces(s.spaces.snapshot("p1")).map { it.id })
        assertEquals(true, ProjectsAccess.available(s.spaces.snapshot("p1")))
        assertEquals(false, ProjectsAccess.available(s.spaces.snapshot("p2")))     // another profile: no work space, no section
    }

    @Test fun withoutAPlatformHostTheScreensGetNoPlatformFeatures() {
        // slice 1 gives iOS only the browser: the defaults refuse the rest, so the screens hide those buttons / say «app missing»
        assertEquals(false, NoWorkHost.newChat(work, null, "project", null))
        assertEquals(false, NoWorkHost.openCode(work, "pr_1"))
        assertEquals(null, NoWorkHost.files)
        assertEquals(null, NoWorkHost.architecture)
    }
}

class WorkSpaceSectionsTest {
    @Test fun aSpaceBackendAsksTheSectionsClientForItsSpace() = runTest {
        val kv = InMemoryKeyValueStorage()
        val profiles = PersistentProfileStore(kv, InMemorySecretStorage())
        profiles.save(Profile("p1", "Alice", "https://assist.example"), "sbmcp_x")
        val seen = mutableListOf<Pair<String, String?>>()
        val http = brainHttpClient(io.ktor.client.engine.mock.MockEngine { req ->
            seen += req.url.encodedPath to req.headers[io.github.enricof64.eri.shared.spaces.SpaceRules.HEADER]
            respond("""{"results":[],"entries":[]}""", io.ktor.http.HttpStatusCode.OK,
                io.ktor.http.headersOf(io.ktor.http.HttpHeaders.ContentType, "application/json"))
        })
        val repo = BrainRepository(profiles, http)
        val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
        runCatching { io.github.enricof64.eri.brainshell.sections.RepositorySectionsBackend(repo, work).journal() }
        runCatching { io.github.enricof64.eri.brainshell.sections.RepositorySectionsBackend(repo).journal() }
        assertEquals(work, seen.first { it.first.contains("journal") }.second)           // the space's «Diario» names its space
        assertEquals(null, seen.last { it.first.contains("journal") }.second)            // the personal one never does
    }
}

class OpenWorkLinkTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val other = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W4"

    @Test fun progettiOpensOnlyForASpaceOfThePerson() = runTest {
        val kv = InMemoryKeyValueStorage()
        val profiles = PersistentProfileStore(kv, InMemorySecretStorage())
        profiles.save(Profile("p1", "Alice", "https://assist.example"), "sbmcp_x")
        val spaces = SpaceStore(kv, profiles)
        val http = brainHttpClient(io.ktor.client.engine.mock.MockEngine {
            // the server's list: the personal space and one work space (the read-again of an unknown id must not lose it)
            respond("""{"enabled":true,"spaces":[{"id":"personal:alice","kind":"personal","name":"P"},{"id":"$work","kind":"work","name":"W"}]}""",
                io.ktor.http.HttpStatusCode.OK, io.ktor.http.headersOf(io.ktor.http.HttpHeaders.ContentType, "application/json"))
        })
        val s = SharedBrainServices(profiles, spaces, http, BrainRepository(profiles, http, spaces), SectionsRepository(profiles, http), CoroutineScope(Job()))
        spaces.update("p1", SpaceList(enabled = true, spaces = listOf(Space("personal:alice", "personal", "P"), Space(work, "work", "W"))))
        assertEquals(false, openWorkLink(s, "p1", other))                 // not one of hers: refused
        assertEquals(true, openWorkLink(s, "p1", work))
        assertEquals(true, openWorkLink(s, "p1", null))                   // no space named: Progetti finds it, she has a work space
    }
}
