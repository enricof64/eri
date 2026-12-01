// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.shared.spaces.ShellKind
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceList
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceStore
import io.github.enricof64.eri.shared.spaces.WorkLensStore
import io.ktor.client.engine.mock.respond
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertSame

/**
 * SPEC 681: the services iOS hands to the shared Lavoro screens are the app's own objects (one repository, one space store, one
 * lens store), and the lens switches the shell exactly as on Android. Fictional data only.
 */
class WorkLensHostTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"

    private fun services(kv: InMemoryKeyValueStorage = InMemoryKeyValueStorage()): SharedBrainServices {
        val profiles = PersistentProfileStore(kv, InMemorySecretStorage())
        val spaces = SpaceStore(kv, profiles)
        val http = brainHttpClient()
        return SharedBrainServices(
            profiles, spaces, WorkLensStore(kv), http, BrainRepository(profiles, http, spaces),
            SectionsRepository(profiles, http), CoroutineScope(Job()),
        )
    }

    @Test fun theRepositoryAndTheServicesShareTheSameSpaceStore() {
        val s = services()
        assertSame(s.spaces, s.repository.spaces)
        assertSame(s.profiles, s.repository.profiles)
    }

    @Test fun theLensSwitchesTheShellPerProfile() = runTest {
        val s = services()
        s.profiles.save(Profile("p1", "Alice"), "sbmcp_x")
        s.profiles.save(Profile("p2", "Bob"), "sbmcp_y")
        s.spaces.update("p1", SpaceList(enabled = true, spaces = listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro"))))
        val snap = s.spaces.snapshot("p1")
        assertEquals(listOf(work), SpaceRules.workSpaces(snap).map { it.id })
        assertEquals(ShellKind.PERSONAL, ShellKind.of(snap, s.workLens.isOn("p1")))   // off until the device (or the web) chooses
        s.workLens.set("p1", true)
        assertEquals(ShellKind.WORK, ShellKind.of(snap, s.workLens.isOn("p1")))
        assertEquals(false, s.workLens.isOn("p2"))                                    // another profile: its own choice
        s.workLens.set("p1", false)                                                   // «Personale» in Altro
        assertEquals(ShellKind.PERSONAL, ShellKind.of(snap, s.workLens.isOn("p1")))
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

    @Test fun theLensGoesOnOnlyForASpaceOfThePerson() = runTest {
        val kv = InMemoryKeyValueStorage()
        val profiles = PersistentProfileStore(kv, InMemorySecretStorage())
        profiles.save(Profile("p1", "Alice", "https://assist.example"), "sbmcp_x")
        val spaces = SpaceStore(kv, profiles)
        val http = brainHttpClient(io.ktor.client.engine.mock.MockEngine {
            // the server's list: the personal space and one work space (the read-again of an unknown id must not lose it)
            respond("""{"enabled":true,"spaces":[{"id":"personal:alice","kind":"personal","name":"P"},{"id":"$work","kind":"work","name":"W"}]}""",
                io.ktor.http.HttpStatusCode.OK, io.ktor.http.headersOf(io.ktor.http.HttpHeaders.ContentType, "application/json"))
        })
        val s = SharedBrainServices(profiles, spaces, WorkLensStore(kv), http, BrainRepository(profiles, http, spaces), SectionsRepository(profiles, http), CoroutineScope(Job()))
        spaces.update("p1", SpaceList(enabled = true, spaces = listOf(Space("personal:alice", "personal", "P"), Space(work, "work", "W"))))
        assertEquals(false, openWorkLink(s, "p1", other))                 // not one of hers: refused, the lens does not move
        assertEquals(false, s.workLens.isOn("p1"))
        assertEquals(true, openWorkLink(s, "p1", work))
        assertEquals(true, s.workLens.isOn("p1"))
        s.workLens.set("p1", false)
        assertEquals(true, openWorkLink(s, "p1", null))                   // no space named: the lens goes on, she has a work space
        assertEquals(true, s.workLens.isOn("p1"))
    }
}
