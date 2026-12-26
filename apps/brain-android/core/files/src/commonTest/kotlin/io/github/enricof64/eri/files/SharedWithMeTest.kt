// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.respondError
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** "Shared with me": the wire of `GET /v1/files/shared`, the gate, the cache, and browsing a folder as a root of its own (invented data). */
class SharedWithMeTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = ArrayList<HttpRequestData>()
    private val body = """{"with_me":[
        {"space":"carla-docs","item":"u-trip","name":"Trip","role":"read","owner":"carla"},
        {"space":"carla-docs","item":"u-bud","name":"budget","role":"write","owner":"carla"},
        {"space":"dana","item":"u-x","name":"Archive","role":"admin"}],
        "by_me":[{"space":"alice","item":"u9","name":"Notes","members":[{"member":"bob","role":"read"}]}]}"""

    private fun native(status: HttpStatusCode = HttpStatusCode.OK, text: String = body): NativeBackend {
        val engine = MockEngine { req ->
            seen.add(req)
            if (status == HttpStatusCode.OK) respond(text, status, json) else respondError(status, """{"error":{"code":"not_found","message":"x"}}""", json)
        }
        return NativeBackend("https://files.example.test", { "tok" }, HttpClient(engine))
    }

    @Test fun theAnswerIsReadAndByMeIsIgnored() = runTest {
        val l = native().sharedWithMe()
        assertEquals(listOf("Trip", "budget", "Archive"), l.map { it.name })
        assertEquals("https://files.example.test/v1/files/shared", seen.single().url.toString())
        assertEquals(SpaceRole.READ, l[0].spaceRole); assertEquals(SpaceRole.WRITE, l[1].spaceRole)
        assertEquals(SpaceRole.READ, l[2].spaceRole, "an unknown role is read, never more")
        assertEquals("", l[2].owner)
    }

    @Test fun theListIsOrderedByNameWithoutCase() {
        val l = FilesJson.decodeFromString(SharedResponse.serializer(), body).withMe
        assertEquals(listOf("Archive", "budget", "Trip"), SharedFolders.order(l).map { it.name })
    }

    @Test fun withoutTheCapabilityTheGateStopsTheCallBeforeTheNetwork() = runTest {
        val gated = GatedBackend(native())
        assertFalse(FilesGate.allowed(FilesAction.VIEW_SHARED_FOLDERS, gated.capabilities, SpaceRole.READ))
        assertFailsWith<FilesError.CapabilityMissing> { gated.sharedWithMe() }
        assertTrue(seen.isEmpty())
    }

    @Test fun theTabAppearsOnlyAfterTheServerSaidYes() = runTest {
        var st = HttpStatusCode.NotFound
        val engine = MockEngine { respond(body, st, json) }
        val gated = GatedBackend(NativeBackend("https://files.example.test", { "tok" }, HttpClient(engine)))
        gated.refreshCapabilities()
        assertFalse(FilesGate.allowed(FilesAction.VIEW_SHARED_FOLDERS, gated.capabilities, SpaceRole.READ))
        st = HttpStatusCode.OK
        gated.refreshCapabilities()
        assertTrue(FilesGate.allowed(FilesAction.VIEW_SHARED_FOLDERS, gated.capabilities, SpaceRole.READ))
        assertEquals(3, gated.sharedWithMe().size)
    }

    @Test fun aSpaceSeenOnlyThroughFoldersCarriesSharedRootsAndNoRoot() {
        val s = FilesJson.decodeFromString(Space.serializer(), """{"name":"carla-docs","role":"read","shared_roots":["u-trip"]}""")
        assertTrue(s.folderOnly); assertNull(s.root)
        val own = FilesJson.decodeFromString(Space.serializer(), """{"name":"alice","role":"owner","root":"r1"}""")
        assertFalse(own.folderOnly)
    }

    // ---- the repository and the browser, over the fake ----
    private val fake = FakeBackend(Capabilities(Capabilities.NATIVE.supported + Capability.SHARE_FOLDER), folderOnlyDemo = true)
    private var now = 1_000L
    private val repo = FilesRepository(fake, "alice", MemoryFilesCache(), now = { now })

    @Test fun theSpaceOfAFolderOnlyPersonHasNoRootToList() = runTest {
        val s = fake.spaces().first { it.name == "carla-docs" }
        assertTrue(s.folderOnly); assertEquals(0L, s.usedBytes); assertEquals(0L, s.head)
        assertFailsWith<FilesError.NotFound> { fake.listFolder("carla-docs", null) }
        // nor the folders beside the shared one
        val priv = FakeBackend(Capabilities.NATIVE, folderOnlyDemo = true)
        assertFalse(priv.spaces().first { it.name == "alice" }.folderOnly)
    }

    @Test fun sharedFoldersAreListedFromTheServerAndKeptForOffline() = runTest {
        val r = repo.shared()
        assertIs<FilesLoad.Ready<List<SharedFolder>>>(r)
        assertEquals(listOf("Budget", "Trip"), r.data.map { it.name })
        assertEquals(listOf("write", "read"), r.data.map { it.role })
        now += 60_000
        fake.failures.add(FilesError.Unreachable("down"))
        val off = repo.shared()
        assertIs<FilesLoad.Ready<List<SharedFolder>>>(off)
        assertEquals(60_000, off.offline?.ageMs)
        assertEquals(2, off.data.size)
    }

    @Test fun aSharedFolderIsBrowsedAsARootWithRelativePaths() = runTest {
        val ctl = BrowseController(repo, MemoryPinStore(), { now })
        val trip = (repo.shared() as FilesLoad.Ready).data.first { it.name == "Trip" }
        ctl.openShared(trip)
        val st = ctl.state.value
        assertEquals(listOf("Trip"), st.crumbs.map { it.title })
        assertEquals("", st.crumbs.single().path)
        assertEquals(listOf("Photos", "plan.md"), st.entries.map { it.item.name })
        assertEquals(listOf("Photos", "plan.md"), st.entries.map { it.path }, "relative to the shared folder: no space, no 'Trip/'")
        ctl.open(st.entries.first { it.item.isDir })
        assertEquals(listOf("Photos/readme.txt"), ctl.state.value.entries.map { it.path })
        assertEquals(trip, ctl.state.value.crumbs.last().shared, "the grant follows the person down")
        assertTrue(ctl.back())
        assertFalse(ctl.back(), "the shared folder is the top: back leaves the browser")
    }

    @Test fun nothingOutsideTheSharedFolderIsReachable() = runTest {
        val st = fake.spaces().first { it.name == "carla-docs" }
        val trip = fake.sharedWithMe().first { it.name == "Trip" }
        val private = fake.listFolder("carla-docs", trip.item).items // only the granted subtree answers
        assertEquals(2, private.size)
        assertFailsWith<FilesError.NotFound> { fake.item("carla-docs", st.sharedRoots.first() + "-nope") }
        // the space's other folders exist on the server but have no way in
        assertEquals(setOf("Trip", "Budget"), fake.sharedWithMe().map { it.name }.toSet())
    }
}
