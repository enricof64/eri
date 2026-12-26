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
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Sharing with an answer and "My devices": the wire, the capability, the controllers, over the fake and a mock server (invented data). */
class InvitationsTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = ArrayList<HttpRequestData>()
    private val inbox = """{"received":[
        {"id":7,"kind":"folder","space":"carla-docs","item":"u-trip","name":"Trip","role":"write","status":"pending","created":10,"expires":99,"from":"carla"},
        {"id":8,"kind":"space","space":"dana","name":"dana","role":"read","status":"pending","created":20,"expires":99,"from":"dana"}],
        "sent":[{"id":3,"kind":"space","space":"alice","name":"alice","role":"read","status":"accepted","member":"bob"}]}"""

    private fun native(vararg routes: Pair<String, String>, status: HttpStatusCode = HttpStatusCode.OK): NativeBackend {
        val engine = MockEngine { req ->
            seen.add(req)
            val hit = routes.firstOrNull { req.url.encodedPath.endsWith(it.first) }
            when {
                hit != null && status == HttpStatusCode.OK -> respond(hit.second, status, json)
                status == HttpStatusCode.OK -> respond("", HttpStatusCode.NoContent)
                else -> respondError(status, """{"error":{"code":"not_found","message":"x"}}""", json)
            }
        }
        return NativeBackend("https://files.example.test", { "tok" }, HttpClient(engine))
    }

    // ---- the wire ----
    @Test fun theInboxIsDecodedAndAnUnknownRoleIsRead() = runTest {
        val r = native("/invitations" to inbox).invitations()
        assertEquals(listOf(7L, 8L), r.received.map { it.id })
        assertTrue(r.received[0].isFolder); assertEquals("u-trip", r.received[0].item); assertEquals("carla", r.received[0].from)
        assertEquals(SpaceRole.WRITE, r.received[0].spaceRole)
        assertEquals("bob", r.sent.single().member)
        assertEquals(SpaceRole.READ, Invitation(1, space = "x", name = "x", role = "root").spaceRole)
    }

    @Test fun anAnswerIsAPostToTheRightRouteWithoutABody() = runTest {
        val n = native()
        n.answerInvitation(7, true); n.answerInvitation(8, false)
        assertEquals(listOf(HttpMethod.Post, HttpMethod.Post), seen.map { it.method })
        assertEquals(listOf("/v1/files/invitations/7/accept", "/v1/files/invitations/8/decline"), seen.map { it.url.encodedPath })
        assertTrue(seen.all { it.headers[HttpHeaders.Authorization] == "Bearer tok" })
    }

    @Test fun anOfferNamesThePersonTheRoleAndTheFolder() = runTest {
        val n = native()
        n.offerShare("alice", "bob", SpaceRole.WRITE, "u-folder")
        n.offerShare("alice", "bob", SpaceRole.READ)
        assertEquals("/v1/files/alice/invitations", seen[0].url.encodedPath)
        val b = (seen[0].body as TextContent).text
        assertTrue("\"member\":\"bob\"" in b && "\"role\":\"write\"" in b && "\"item\":\"u-folder\"" in b, b)
        assertFalse("\"item\"" in (seen[1].body as TextContent).text, "a whole space has no item")
        assertFailsWith<IllegalArgumentException> { n.offerShare("alice", "bob", SpaceRole.OWNER) }
    }

    @Test fun anAnswerThatIsGoneIsANotFound() = runTest {
        assertFailsWith<FilesError.NotFound> { native(status = HttpStatusCode.NotFound).answerInvitation(7, true) }
    }

    @Test fun devicesAreListedAndRevoked() = runTest {
        val n = native("/devices" to """{"devices":[{"id":4,"name":"Pixel","scope":"alice","owner":"alice","readonly":true,"created":1,"last_used":5,"revoked":false}]}""")
        val d = n.devices().single()
        assertEquals("Pixel", d.name); assertTrue(d.readonly); assertEquals(5L, d.lastUsed)
        n.revokeDevice(4)
        assertEquals(HttpMethod.Delete, seen.last().method); assertEquals("/v1/files/devices/4", seen.last().url.encodedPath)
    }

    // ---- the capability is learned, never assumed ----
    @Test fun theInboxAppearsOnlyWhenTheServerHasTheRoute() = runTest {
        var st = HttpStatusCode.NotFound
        val engine = MockEngine { respond("""{"with_me":[],"received":[],"sent":[]}""", st, json) }
        val g = GatedBackend(NativeBackend("https://files.example.test", { "tok" }, HttpClient(engine)))
        g.refreshCapabilities()
        assertFalse(FilesGate.allowed(FilesAction.VIEW_INVITATIONS, g.capabilities, SpaceRole.READ))
        assertFailsWith<FilesError.CapabilityMissing> { g.invitations() }
        assertFailsWith<FilesError.CapabilityMissing> { g.devices() }
        st = HttpStatusCode.OK
        g.refreshCapabilities()
        assertTrue(FilesGate.allowed(FilesAction.VIEW_INVITATIONS, g.capabilities, SpaceRole.READ))
        assertTrue(g.invitations().received.isEmpty())
    }

    // ---- the controllers, over the fake ----
    private val fake = FakeBackend(Capabilities(Capabilities.NATIVE.supported + Capability.INVITATIONS + Capability.SHARE_FOLDER))

    @Test fun acceptingRemovesTheLineAndTellsWhatWasAccepted() = runTest {
        val a = fake.receiveOffer("carla", "carla-docs", "Trip", SpaceRole.READ, "u-trip")
        val b = fake.receiveOffer("dana", "dana", "dana", SpaceRole.WRITE)
        val c = InvitationsController(fake)
        c.refresh()
        assertEquals(2, c.waiting)
        // newest first
        assertEquals(listOf(b.id, a.id), c.state.value.received.map { it.id })
        c.accept(a.id)
        assertEquals(listOf(b.id), c.state.value.received.map { it.id })
        assertEquals("Trip", c.state.value.answered?.name); assertTrue(c.state.value.accepted)
        c.decline(b.id)
        assertEquals(0, c.waiting); assertFalse(c.state.value.accepted)
        // answered for good: the server does not list them again
        c.refresh(); assertTrue(c.state.value.received.isEmpty())
    }

    @Test fun anOfferAlreadyAnsweredElsewhereDisappearsQuietly() = runTest {
        val a = fake.receiveOffer("carla", "carla-docs", "Trip", SpaceRole.READ, "u-trip")
        val c = InvitationsController(fake)
        c.refresh()
        fake.answerInvitation(a.id, true) // answered from another device
        c.accept(a.id)
        assertNull(c.state.value.error, "a 404 is not an error to show")
        assertTrue(c.state.value.received.isEmpty())
    }

    @Test fun aFailureIsKeptAndTheOfferStaysToTryAgain() = runTest {
        val a = fake.receiveOffer("carla", "carla-docs", "Trip", SpaceRole.READ, "u-trip")
        val c = InvitationsController(fake)
        c.refresh()
        fake.failures.add(FilesError.Unreachable("down"))
        c.accept(a.id)
        assertIs<FilesError.Unreachable>(c.state.value.error)
        assertEquals(listOf(a.id), c.state.value.received.map { it.id })
        assertTrue(c.state.value.busy.isEmpty())
        c.accept(a.id)
        assertTrue(c.state.value.received.isEmpty())
    }

    @Test fun myDevicesListsTheLiveOnesAndRevokes() = runTest {
        val c = DevicesController(fake)
        c.refresh()
        assertEquals(listOf("Pixel phone", "Old tablet"), c.state.value.devices.map { it.name })
        assertTrue(c.state.value.devices[1].readonly)
        c.revoke(2)
        assertEquals(listOf("Pixel phone"), c.state.value.devices.map { it.name })
        // revoking what is already gone is not an error
        c.revoke(2)
        assertNull(c.state.value.error)
    }

    @Test fun theShareSheetOffersWhenTheServerHasOffersAndGrantsWhenItDoesNot() = runTest {
        val folder = fake.listFolder("alice").items.first { it.isDir }
        val ctl = FolderSharingController(fake, "alice", folder.id)
        val sheet = (ctl.load() as FolderSharingController.Sheet.Ready).members
        assertEquals(FolderSharingController.Outcome.Offered, ctl.grant(sheet, "Dana", SpaceRole.READ))
        assertEquals("dana", fake.invitations().sent.single().member)
        // not a grant yet
        assertTrue((ctl.load() as FolderSharingController.Sheet.Ready).members.members.none { it.member == "dana" })
        // an older server: the direct grant, as before
        val old = FakeBackend(Capabilities(Capabilities.NATIVE.supported + Capability.SHARE_FOLDER))
        val f2 = old.listFolder("alice").items.first { it.isDir }
        val c2 = FolderSharingController(old, "alice", f2.id)
        assertEquals(FolderSharingController.Outcome.Done, c2.grant((c2.load() as FolderSharingController.Sheet.Ready).members, "dana", SpaceRole.READ))
    }
}
