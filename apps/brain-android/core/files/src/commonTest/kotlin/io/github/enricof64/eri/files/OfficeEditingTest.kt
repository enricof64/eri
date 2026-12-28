// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Editing office documents: the capability gate, the editor address and form, the error mapping, the renewal clock. Invented data only. */
class OfficeEditingTest {
    private val withEditor = Capabilities(Capabilities.NATIVE.supported + Capability.EDIT_OFFICE)

    // ---- capability hidden / shown ----
    @Test fun editIsHiddenWithoutTheCapabilityForEveryRole() {
        for (role in SpaceRole.entries) {
            val a = FilesGate.allowedActions(Capabilities.NATIVE, role)
            assertFalse(FilesAction.EDIT_OFFICE in a || FilesAction.VIEW_OFFICE in a || FilesAction.NEW_OFFICE in a, "role $role")
        }
    }

    @Test fun editNeedsWriteViewNeedsOnlyRead() {
        val reader = FilesGate.allowedActions(withEditor, SpaceRole.READ)
        assertTrue(FilesAction.VIEW_OFFICE in reader)
        assertFalse(FilesAction.EDIT_OFFICE in reader || FilesAction.NEW_OFFICE in reader)
        val writer = FilesGate.allowedActions(withEditor, SpaceRole.WRITE)
        assertTrue(FilesAction.EDIT_OFFICE in writer && FilesAction.NEW_OFFICE in writer && FilesAction.VIEW_OFFICE in writer)
    }

    @Test fun theBackendLearnsTheCapabilityFromTheSpacesAnswer() = runTest {
        var body = """{"spaces":[],"capabilities":{"edit_office":true}}"""
        val engine = MockEngine { respond(body, HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")) }
        val b = NativeBackend("https://files.example.test", { "erif_test" }, HttpClient(engine))
        assertFalse(Capability.EDIT_OFFICE in b.capabilities)
        b.spaces()
        assertTrue(Capability.EDIT_OFFICE in b.capabilities)
        body = """{"spaces":[],"capabilities":{"edit_office":false}}"""
        b.spaces()
        assertFalse(Capability.EDIT_OFFICE in b.capabilities)
        body = """{"spaces":[]}""" // an older server has no such object: no claim
        b.spaces()
        assertFalse(Capability.EDIT_OFFICE in b.capabilities)
    }

    @Test fun gatedBackendRefusesWithoutTheCapability() = runTest {
        val g = GatedBackend(FakeBackend(Capabilities.NATIVE))
        assertFailsWith<FilesError.CapabilityMissing> { g.editSession("alice", "x", EditMode.EDIT) }
        assertFailsWith<FilesError.CapabilityMissing> { g.newOfficeDocument("alice", "a.docx", null) }
    }

    // ---- which files ----
    @Test fun editableIsByExtensionCaseInsensitive() {
        for (n in listOf("a.docx", "A.XLSX", "b.pptx", "c.odt", "d.ods", "e.odp", "f.csv", "g.txt")) assertTrue(OfficeEditing.editable(n), n)
        for (n in listOf("a.pdf", "b.png", "c", "d.docx.bak", ".docx.", "e.md")) assertFalse(OfficeEditing.editable(n), n)
    }

    @Test fun newNamesGetTheirExtensionOnce() {
        assertEquals("Report.docx", OfficeEditing.withExtension("Report", OfficeEditing.NewKind.DOCUMENT))
        assertEquals("Report.DOCX", OfficeEditing.withExtension(" Report.DOCX ", OfficeEditing.NewKind.DOCUMENT))
        assertEquals("Plan.v2.xlsx", OfficeEditing.withExtension("Plan.v2", OfficeEditing.NewKind.SPREADSHEET))
    }

    // ---- the address and the form ----
    private fun session(form: EditForm? = EditForm("https://editor.example.org/browser/x/cool.html?WOPISrc=https%3A%2F%2Ffiles.example.org%2Fwopi%2Ffiles%2Fabc", "POST", mapOf("access_token" to JsonPrimitive("wopi_a+b/c"), "access_token_ttl" to JsonPrimitive(1_800_000_600_000L))), exp: Long = 1_800_000_600L) =
        EditSession("https://editor.example.org/browser/x/cool.html?WOPISrc=x&access_token=wopi_a%2Bb%2Fc&access_token_ttl=1", exp, "wopi_a+b/c", exp * 1000, "https://files.example.org/wopi/files/abc", "edit", form)

    @Test fun theTokenGoesInAPostBodyNotInTheAddress() {
        val l = assertNotNull(OfficeEditing.loadFor(session()))
        assertFalse("access_token" in l.url, "the token must stay out of the address")
        assertEquals("https://editor.example.org", l.origin)
        assertEquals("access_token=wopi_a%2Bb%2Fc&access_token_ttl=1800000600000", l.postBody)
    }

    @Test fun withoutAFormTheEditorUrlIsUsed() {
        val l = assertNotNull(OfficeEditing.loadFor(session(form = null)))
        assertNull(l.postBody)
        assertTrue(l.url.startsWith("https://editor.example.org/browser/x/cool.html"))
    }

    @Test fun anAnswerWithNoUsableAddressIsRefused() {
        assertNull(OfficeEditing.loadFor(EditSession(editorUrl = "javascript:alert(1)", accessToken = "t")))
        assertNull(OfficeEditing.loadFor(EditSession(editorUrl = "file:///etc/hosts", accessToken = "t")))
        assertNull(OfficeEditing.loadFor(session(EditForm("intent://x", "POST", emptyMap())).copy(editorUrl = "")))
    }

    @Test fun neitherTheSessionNorTheLoadShowTheTokenWhenPrinted() {
        val s = session()
        assertFalse("wopi_" in s.toString())
        assertFalse("wopi_" in OfficeEditing.loadFor(s).toString())
    }

    @Test fun navigationStaysOnTheEditorOrigin() {
        val o = "https://editor.example.org"
        assertTrue(OfficeEditing.sameOrigin("https://editor.example.org/browser/x/cool.html?a=b", o))
        assertTrue(OfficeEditing.sameOrigin("https://EDITOR.example.org:443/x", o))
        assertFalse(OfficeEditing.sameOrigin("https://other.example.org/", o))
        assertFalse(OfficeEditing.sameOrigin("http://editor.example.org/", o), "another scheme is another origin")
        assertFalse(OfficeEditing.sameOrigin("https://editor.example.org.evil.example/", o))
        assertFalse(OfficeEditing.sameOrigin("https://editor.example.org@evil.example/", o), "user info makes another host")
        assertFalse(OfficeEditing.sameOrigin("https://editor.example.org\\@evil.example/", o))
        assertFalse(OfficeEditing.sameOrigin("javascript:alert(1)", o))
        assertFalse(OfficeEditing.sameOrigin("intent://editor.example.org/#Intent;end", o))
        assertFalse(OfficeEditing.sameOrigin("file:///sdcard/x", o))
    }

    // ---- error mapping ----
    @Test fun serverAnswersMapToThePersonsTerms() {
        fun p(status: Int, code: String) = OfficeEditing.problemOf(FilesError.fromHttp(status, """{"error":{"code":"$code","message":"m"}}"""))
        assertEquals(OfficeEditing.Problem.UNSUPPORTED_TYPE, p(415, "unsupported_type"))
        assertEquals(OfficeEditing.Problem.TOO_LARGE, p(413, "too_large"))
        assertEquals(OfficeEditing.Problem.NOT_ALLOWED, p(403, "forbidden"))
        assertEquals(OfficeEditing.Problem.UNAVAILABLE, p(503, "editor_unavailable"))
        assertEquals(OfficeEditing.Problem.BUSY, p(429, "busy"))
        assertEquals(OfficeEditing.Problem.NOT_FOUND, p(404, "not_found"))
        assertEquals(OfficeEditing.Problem.NAME_EXISTS, p(409, "name_exists"))
        assertEquals(OfficeEditing.Problem.OFFLINE, OfficeEditing.problemOf(FilesError.Unreachable("x")))
        assertEquals(OfficeEditing.Problem.OTHER, OfficeEditing.problemOf(FilesError.Server(500)))
    }

    // ---- token renewal timing ----
    @Test fun renewalComesAMinuteBeforeTheEnd() {
        // a 10 minute token: renew after 9 minutes
        assertEquals(540_000L, OfficeEditing.renewDelayMs(expiresAtSec = 1_000 + 600, nowMs = 1_000_000L))
    }

    @Test fun shortAndOddLivesAreBounded() {
        // the shortest token the server gives (60 s): half its life, never a hot loop
        assertEquals(30_000L, OfficeEditing.renewDelayMs(1_060, 1_000_000L))
        // already expired by the phone's clock (it runs ahead): treated as the shortest life
        assertEquals(30_000L, OfficeEditing.renewDelayMs(900, 1_000_000L))
        // a clock far behind the server: capped at the server's longest life, less the margin
        assertEquals(3_540_000L, OfficeEditing.renewDelayMs(10_000_000, 1_000_000L))
    }

    // ---- the controller, with a fake clock ----
    private fun TestScope.controller(b: FakeBackend, space: String, id: String, mode: EditMode = EditMode.EDIT, scope: CoroutineScope = this.backgroundScope) =
        OfficeEditController(b, space, id, mode, scope, { T0 * 1000 + currentTime }, { kotlinx.coroutines.delay(it) })

    /** The fake server's clock follows the test's virtual time, so `expires_at` and the controller's `nowMs` agree. */
    private val T0 = 1_800_000_000L
    private fun TestScope.fake(): FakeBackend = FakeBackend(withEditor, clockSec = { T0 + currentTime / 1000 }).also { it.addFile("alice", "Docs/letter.docx", "PK docx".encodeToByteArray()) }
    private suspend fun idOf(b: FakeBackend, space: String, name: String): String {
        val root = b.spaces().first { it.name == space }.root
        val docs = b.listFolder(space, root).items.first { it.name == "Docs" }
        return b.listFolder(space, docs.id).items.first { it.name == name }.id
    }

    @Test fun openingMintsOneSessionAndLoadsTheForm() = runTest {
        val b = fake(); val id = idOf(b, "alice", "letter.docx")
        val c = controller(b, "alice", id); c.start(); runCurrent()
        val s = assertIs<EditState.Ready>(c.state.value)
        assertEquals("https://editor.example.org", s.load.origin)
        assertNotNull(s.load.postBody)
        assertEquals(1, b.editSessions.size)
    }

    @Test fun theTokenIsRenewedBeforeItEndsAndKeepsBeingRenewed() = runTest {
        val b = fake(); b.editorTokenSecs = 600; val id = idOf(b, "alice", "letter.docx")
        val c = controller(b, "alice", id); c.start(); runCurrent()
        advanceTimeBy(539_000); runCurrent()
        assertEquals(1, b.editSessions.size, "not yet")
        advanceTimeBy(2_000); runCurrent()
        assertEquals(2, b.editSessions.size)
        val s = assertIs<EditState.Ready>(c.state.value)
        assertEquals(1, s.renewCount); assertEquals("wopi_fake_2", s.renewed?.accessToken)
        advanceTimeBy(540_000); runCurrent()
        assertEquals(3, b.editSessions.size)
        c.stop()
    }

    @Test fun aFailedRenewalIsFlaggedAndRetriedThenClears() = runTest {
        val b = fake(); val id = idOf(b, "alice", "letter.docx")
        val c = controller(b, "alice", id); c.start(); runCurrent()
        b.editorDown = true
        advanceTimeBy(541_000); runCurrent()
        assertTrue(assertIs<EditState.Ready>(c.state.value).renewFailing)
        b.editorDown = false
        advanceTimeBy(OfficeEditing.RETRY_MS + 1); runCurrent()
        val s = assertIs<EditState.Ready>(c.state.value)
        assertFalse(s.renewFailing); assertEquals(1, s.renewCount)
        c.stop()
    }

    @Test fun accessTakenAwayEndsTheScreenWithAMessage() = runTest {
        val b = fake(); val id = idOf(b, "alice", "letter.docx")
        val c = controller(b, "alice", id); c.start(); runCurrent()
        b.failures.add(FilesError.Forbidden("revoked"))
        advanceTimeBy(541_000); runCurrent()
        assertEquals(OfficeEditing.Problem.NOT_ALLOWED, assertIs<EditState.Failed>(c.state.value).problem)
    }

    @Test fun openingFailuresAreMapped() = runTest {
        val b = fake(); val id = idOf(b, "alice", "letter.docx")
        b.editorDown = true
        val c = controller(b, "alice", id); c.start(); runCurrent()
        assertEquals(OfficeEditing.Problem.UNAVAILABLE, assertIs<EditState.Failed>(c.state.value).problem)
        b.editorDown = false
        b.addFile("alice", "Docs/scan.pdf", "pdf".encodeToByteArray())
        val pdf = idOf(b, "alice", "scan.pdf")
        val c2 = controller(b, "alice", pdf); c2.start(); runCurrent()
        assertEquals(OfficeEditing.Problem.UNSUPPORTED_TYPE, assertIs<EditState.Failed>(c2.state.value).problem)
        b.editorMaxBytes = 3
        val c3 = controller(b, "alice", id); c3.start(); runCurrent()
        assertEquals(OfficeEditing.Problem.TOO_LARGE, assertIs<EditState.Failed>(c3.state.value).problem)
    }

    @Test fun aReaderCannotEditButCanView() = runTest {
        val b = FakeBackend(withEditor, clockSec = { T0 + currentTime / 1000 }); b.addFile("bob-shared", "Docs/plan.docx", "PK".encodeToByteArray())
        val id = idOf(b, "bob-shared", "plan.docx")
        val edit = controller(b, "bob-shared", id, EditMode.EDIT); edit.start(); runCurrent()
        assertEquals(OfficeEditing.Problem.NOT_ALLOWED, assertIs<EditState.Failed>(edit.state.value).problem)
        val view = controller(b, "bob-shared", id, EditMode.VIEW); view.start(); runCurrent()
        assertIs<EditState.Ready>(view.state.value)
        view.stop()
    }

    // ---- after closing ----
    @Test fun aSaveDuringTheSessionIsReported() = runTest {
        val b = fake(); val id = idOf(b, "alice", "letter.docx")
        val c = controller(b, "alice", id); c.start(); runCurrent()
        assertEquals(false, c.savedSinceOpening())
        b.editorSaves("alice", id, "PK changed".encodeToByteArray())
        assertEquals(true, c.savedSinceOpening())
        c.stop()
    }

    @Test fun anUnknownOutcomeMakesNoClaim() = runTest {
        val b = fake(); val id = idOf(b, "alice", "letter.docx")
        val c = controller(b, "alice", id); c.start(); runCurrent()
        b.failures.add(FilesError.Unreachable("x"))
        assertNull(c.savedSinceOpening())
        c.stop()
    }

    // ---- new documents ----
    @Test fun aBlankDocumentIsMadeAndAnExistingNameIsRefused() = runTest {
        val b = fake()
        val root = b.spaces().first { it.name == "alice" }.root
        val made = b.newOfficeDocument("alice", "Budget.xlsx", root)
        assertEquals("Budget.xlsx", made.name)
        assertFailsWith<FilesError.NameExists> { b.newOfficeDocument("alice", "budget.XLSX", root) }
        assertFailsWith<FilesError.BadRequest> { b.newOfficeDocument("alice", "x.pdf", root) }
        assertFailsWith<FilesError.Forbidden> { b.newOfficeDocument("bob-shared", "a.docx", null) }
    }

    @Test fun newDocumentGoesToTheRightRoute() = runTest {
        val seen = ArrayList<HttpRequestData>()
        val engine = MockEngine { req ->
            seen.add(req)
            respond("""{"id":"n1","name":"Notes.docx","size":10}""", HttpStatusCode.Created, headersOf(HttpHeaders.ContentType, "application/json"))
        }
        val b = NativeBackend("https://files.example.test", { "erif_test" }, HttpClient(engine))
        val it = b.newOfficeDocument("alice", "Notes.docx", "p1")
        assertEquals("Notes.docx", it.name)
        assertEquals("/v1/files/alice/office/new", seen.single().url.encodedPath)
    }

    @Test fun editSessionGoesToTheRightRouteWithTheMode() = runTest {
        val seen = ArrayList<HttpRequestData>()
        val engine = MockEngine { req ->
            seen.add(req)
            respond("""{"editor_url":"https://editor.example.org/x?a=b","expires_at":1800000600,"access_token":"wopi_t","access_token_ttl":1800000600000,"wopi_src":"s","mode":"view","form":{"action":"https://editor.example.org/x?a=b","method":"POST","fields":{"access_token":"wopi_t","access_token_ttl":1800000600000}}}""", HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"))
        }
        val b = NativeBackend("https://files.example.test", { "erif_test" }, HttpClient(engine))
        val s = b.editSession("al ice", "i/1", EditMode.VIEW)
        assertEquals("/v1/files/al%20ice/items/i%2F1/edit-session", seen.single().url.encodedPath)
        assertEquals("""{"mode":"view"}""", (seen.single().body as io.ktor.http.content.TextContent).text)
        assertEquals("wopi_t", s.accessToken); assertEquals("1800000600000", s.form?.fields?.get("access_token_ttl").toString())
    }

    @Test fun errorCodesOfTheEditorKeepTheirCode() {
        val e = FilesError.fromHttp(503, """{"error":{"code":"editor_unavailable","message":"x"}}""")
        assertIs<FilesError.Other>(e); assertEquals("editor_unavailable", e.code); assertEquals(503, e.status)
        assertEquals("unsupported_type", FilesError.fromHttp(415, """{"error":{"code":"unsupported_type"}}""").code)
    }
}
