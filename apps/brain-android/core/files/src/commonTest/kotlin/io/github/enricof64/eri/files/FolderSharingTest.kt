// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.respondError
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.TextContent
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Sharing one folder: the wire of the documented routes (scripted server), the capability probe and the owner's sheet logic. */
class FolderSharingTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = ArrayList<HttpRequestData>()

    private fun backend(status: () -> HttpStatusCode = { HttpStatusCode.OK }, body: (HttpRequestData) -> String = { "{}" }): NativeBackend {
        val engine = MockEngine { req ->
            seen.add(req)
            val st = status()
            if (st == HttpStatusCode.OK || st == HttpStatusCode.NoContent) respond(body(req), st, json) else respondError(st, """{"error":{"code":"not_found","message":"x"}}""", json)
        }
        return NativeBackend("https://files.example.test", { "sbmcp_test" }, HttpClient(engine))
    }

    @Test fun theSheetDecodesBothShapesOfFrom() {
        val s = FilesJson.decodeFromString(FolderMembers.serializer(), """{"owner":"alice","item":"u1",
            "members":[{"member":"bob","role":"read","granted_by":"alice","ts":5}],
            "inherited":[{"member":"carla","role":"write","from":"space"},{"member":"bob","role":"write","from":{"id":"u0","name":"Taxes"}}]}""")
        assertEquals("bob", s.members.single().member)
        assertTrue(s.inherited[0].viaSpace); assertNull(s.inherited[0].viaFolderName)
        assertFalse(s.inherited[1].viaSpace); assertEquals("Taxes", s.inherited[1].viaFolderName)
        assertEquals(SpaceRole.WRITE, s.inheritedRole("bob"))
        assertNull(s.inheritedRole("dave"))
    }

    @Test fun theCapabilityIsLearnedFromTheSharedRouteAndNeverFromABadMoment() = runTest {
        var st = HttpStatusCode.NotFound
        val b = backend({ st })
        assertFalse(Capability.SHARE_FOLDER in b.capabilities)       // before any probe: absent
        b.refreshCapabilities(); assertFalse(Capability.SHARE_FOLDER in b.capabilities)
        st = HttpStatusCode.OK
        b.refreshCapabilities(); assertTrue(Capability.SHARE_FOLDER in b.capabilities)
        assertEquals("https://files.example.test/v1/files/shared", seen[seen.size - 2].url.toString())    // the public-links probe follows
        st = HttpStatusCode.BadGateway                                // says nothing: keeps what it knew
        b.refreshCapabilities(); assertTrue(Capability.SHARE_FOLDER in b.capabilities)
        st = HttpStatusCode.NotFound                                  // the switch went off: gone
        b.refreshCapabilities(); assertFalse(Capability.SHARE_FOLDER in b.capabilities)
        // the rest of the set is the write path, unchanged
        assertTrue(b.capabilities.supported.containsAll(NativeBackend.WRITE_PATH.supported))
        assertFalse(Capability.TRASH_PURGE in b.capabilities)
    }

    @Test fun anUnreachableServerLeavesTheCapabilityAlone() = runTest {
        val engine = MockEngine { throw RuntimeException("down") }
        val b = NativeBackend("https://files.example.test", { "t" }, HttpClient(engine))
        b.refreshCapabilities()
        assertFalse(Capability.SHARE_FOLDER in b.capabilities)
    }

    @Test fun theFolderRoutesAreTheDocumentedOnes() = runTest {
        val b = backend(body = { "{\"owner\":\"alice\",\"item\":\"u1\",\"members\":[],\"inherited\":[]}" })
        b.folderMembers("alice", "u1")
        assertEquals("https://files.example.test/v1/files/alice/items/u1/members", seen.last().url.toString())
        b.setFolderMember("alice", "u1", "bob", SpaceRole.WRITE)
        assertEquals(HttpMethod.Put, seen.last().method)
        assertEquals("https://files.example.test/v1/files/alice/items/u1/members/bob", seen.last().url.toString())
        assertEquals("""{"role":"write"}""", (seen.last().body as TextContent).text)
        b.removeFolderMember("alice", "u1", "bob")
        assertEquals(HttpMethod.Delete, seen.last().method)
        assertFailsOwnerRole(b)
    }

    private suspend fun assertFailsOwnerRole(b: NativeBackend) {
        // a folder is read or write: an owner role never leaves the app
        assertTrue(runCatching { b.setFolderMember("alice", "u1", "bob", SpaceRole.OWNER) }.isFailure)
    }

    @Test fun aServerWithoutTheRoutesAnswers404AndTheGateKeepsTheActionHidden() = runTest {
        val b = backend({ HttpStatusCode.NotFound })
        assertIs<FilesError.NotFound>(runCatching { b.folderMembers("alice", "u1") }.exceptionOrNull())
        assertFalse(FilesGate.allowed(FilesAction.SHARE_FOLDER, b.capabilities, SpaceRole.OWNER))
        val withIt = Capabilities(NativeBackend.WRITE_PATH.supported + Capability.SHARE_FOLDER)
        assertTrue(FilesGate.allowed(FilesAction.SHARE_FOLDER, withIt, SpaceRole.OWNER))
        assertFalse(FilesGate.allowed(FilesAction.SHARE_FOLDER, withIt, SpaceRole.WRITE))
        assertFalse(FilesGate.allowed(FilesAction.SHARE_FOLDER, Capabilities.NATIVE, SpaceRole.OWNER))
    }

    // ---- the owner's sheet over a fake backend (no server of #173 in this branch) ----
    private val caps = Capabilities(Capabilities.NATIVE.supported + Capability.SHARE_FOLDER)
    private val fake = FakeBackend(capabilities = caps)
    private suspend fun folder(vararg path: String): String {
        var id: String? = null
        for (p in path) id = fake.listFolder("alice", id).items.first { it.name == p }.id
        return id!!
    }

    @Test fun grantListAndRevoke() = runTest {
        val f = folder("Taxes")
        val c = FolderSharingController(GatedBackend(fake), "alice", f)
        var sheet = assertIs<FolderSharingController.Sheet.Ready>(c.load()).members
        assertEquals(emptyList(), sheet.members)
        assertEquals(setOf("bob", "carla"), sheet.inherited.map { it.member }.toSet())   // the space grants show as inherited
        assertEquals(FolderSharingController.Outcome.Done, c.grant(sheet, " Dave ", SpaceRole.READ))
        sheet = assertIs<FolderSharingController.Sheet.Ready>(c.load()).members
        assertEquals(listOf("dave"), sheet.members.map { it.member })
        assertEquals(FolderSharingController.Outcome.Done, c.revoke("dave"))
        assertTrue(assertIs<FolderSharingController.Sheet.Ready>(c.load()).members.members.isEmpty())
    }

    @Test fun aGrantNotHigherThanWhatIsInheritedChangesNothingAndIsNotSent() = runTest {
        val f = folder("Taxes", "2026")
        val c = FolderSharingController(GatedBackend(fake), "alice", f)
        // carla has write on the whole space: read on a folder is a no-op, and so is write
        val sheet = assertIs<FolderSharingController.Sheet.Ready>(c.load()).members
        fake.callLog.clear()
        assertEquals(FolderSharingController.Outcome.NoEffect(SpaceRole.WRITE), c.grant(sheet, "carla", SpaceRole.READ))
        assertEquals(FolderSharingController.Outcome.NoEffect(SpaceRole.WRITE), c.grant(sheet, "carla", SpaceRole.WRITE))
        // bob has read from the space: write is a real raise
        assertEquals(FolderSharingController.Outcome.Done, c.grant(sheet, "bob", SpaceRole.WRITE))
        assertEquals(listOf("setFolderMember"), fake.callLog)
    }

    @Test fun inheritedFromAParentFolderIsNamed() = runTest {
        val parent = folder("Taxes")
        val child = folder("Taxes", "2026")
        fake.setFolderMember("alice", parent, "dave", SpaceRole.WRITE)
        val sheet = assertIs<FolderSharingController.Sheet.Ready>(FolderSharingController(fake, "alice", child).load()).members
        assertEquals("Taxes", sheet.inherited.first { it.member == "dave" }.viaFolderName)
    }

    @Test fun badMemberNamesAndRolesNeverLeave() = runTest {
        val c = FolderSharingController(GatedBackend(fake), "alice", folder("Taxes"))
        val sheet = FolderMembers()
        fake.callLog.clear()
        assertEquals(FolderSharingController.Outcome.Invalid(FolderSharingController.Why.EMPTY), c.grant(sheet, "  ", SpaceRole.READ))
        assertEquals(FolderSharingController.Outcome.Invalid(FolderSharingController.Why.BAD_CHARS), c.grant(sheet, "a b", SpaceRole.READ))
        assertEquals(FolderSharingController.Outcome.Invalid(FolderSharingController.Why.TOO_LONG), c.grant(sheet, "x".repeat(65), SpaceRole.READ))
        assertEquals(FolderSharingController.Outcome.Invalid(FolderSharingController.Why.ROLE), c.grant(sheet, "dave", SpaceRole.OWNER))
        assertTrue(fake.callLog.isEmpty())
    }

    @Test fun onlyTheOwnerIsServedAndAWriterGetsForbidden() = runTest {
        val c = FolderSharingController(GatedBackend(fake), "family", fake.listFolder("family").items.first().id)
        assertIs<FolderSharingController.Sheet.Failed>(c.load())
    }
}
