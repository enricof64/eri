// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.client.request.HttpResponseData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.TextContent
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** The write path of [NativeBackend] against a scripted server (shapes from `api.rs`). Invented data only. */
class NativeBackendWriteTest {
    private val seen = ArrayList<HttpRequestData>()
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val opId = "0190c0de-0000-4000-8000-0000000000aa"

    private fun backend(handler: MockRequestHandleScope.(HttpRequestData) -> HttpResponseData): NativeBackend {
        val engine = MockEngine { req -> seen.add(req); handler(req) }
        return NativeBackend("https://files.example.test", { "sbmcp_test" }, HttpClient(engine))
    }

    private fun body(r: HttpRequestData): JsonObject = Json.parseToJsonElement((r.body as TextContent).text).jsonObject
    private fun item(id: String = "i1", name: String = "a.txt") = """{"id":"$id","name":"$name","is_dir":false,"size":1,"mtime":1,"content_rev":2,"place_rev":1,"etag":"2-aa","hash":"aa","parent":"p","index_policy":"index","dir_rev":null}"""

    // ---- ops ----
    @Test fun aBatchGoesToOpsAndEveryAnswerIsPairedInOrder() = runTest {
        val b = backend {
            respond("""{"results":[{"ok":true,"item":${item("d1", "New")}},
                {"ok":false,"status":409,"error":{"code":"name_exists","message":"m"}},
                {"ok":false,"status":412,"error":{"code":"stale_revision","message":"m","current":${item("z", "a.txt")}}}]}""", HttpStatusCode.OK, json)
        }
        val out = b.apply("alice", listOf(FileOp.Mkdir(opId, "New"), FileOp.Move("o2", "a", "b", baseContentRev = 1), FileOp.Delete("o3", "c", expectedItem = "z")))
        assertEquals("https://files.example.test/v1/files/alice/ops", seen.single().url.toString())
        // the server's JSON extractor answers 415 to anything else
        assertTrue((seen.single().body as TextContent).contentType?.match(io.ktor.http.ContentType.Application.Json) == true)
        assertEquals(HttpMethod.Post, seen.single().method)
        assertEquals("Bearer sbmcp_test", seen.single().headers[HttpHeaders.Authorization])
        assertIs<OpOutcome.Done>(out[0])
        assertIs<FilesError.NameExists>((out[1] as OpOutcome.Failed).error)
        val stale = (out[2] as OpOutcome.Failed).error
        assertIs<FilesError.Stale>(stale); assertEquals(2L, stale.current?.contentRev)
    }

    @Test fun aWholeBatchRefusedIsAnExceptionNotAnOutcome() = runTest {
        val b = backend { respond("""{"error":{"code":"forbidden","message":"x"}}""", HttpStatusCode.Forbidden, json) }
        assertIs<FilesError.Forbidden>(runCatching { b.apply("alice", listOf(FileOp.Mkdir(opId, "x"))) }.exceptionOrNull())
    }

    @Test fun anAnswerWithTheWrongNumberOfResultsIsNotPaired() = runTest {
        val b = backend { respond("""{"results":[]}""", HttpStatusCode.OK, json) }
        assertIs<FilesError.Decode>(runCatching { b.apply("alice", listOf(FileOp.Mkdir(opId, "x"))) }.exceptionOrNull())
    }

    @Test fun opWireUsesTheFieldNamesOfTheServer() {
        val m = OpsWire.op(FileOp.Move(opId, "a/x.txt", "b/x.txt", replace = true, baseContentRev = 3, basePlaceRev = 2, expectedItem = "i1"))
        assertEquals(setOf("op", "op_id", "from", "to", "replace", "base_content_rev", "base_place_rev", "expected_item"), m.keys)
        assertEquals("move", m["op"].toString().trim('"'))
        val d = OpsWire.op(FileOp.Delete(opId, "a", baseDirRev = 9))
        assertEquals(setOf("op", "op_id", "path", "base_dir_rev"), d.keys)
        assertEquals(setOf("op", "op_id", "trash_id"), OpsWire.op(FileOp.RestoreTrash(opId, 7)).keys)
    }

    /** The server fingerprints an entry minus `op_id`: a retry must be byte-identical, with no field flipping between absent, null and false. */
    @Test fun theSameOperationEncodesTheSameEveryTime() {
        val ops = listOf(
            FileOp.Mkdir(opId, "x"), FileOp.Move(opId, "a", "b"), FileOp.Move(opId, "a", "b", true, 1, 2, "i"),
            FileOp.Delete(opId, "a"), FileOp.Delete(opId, "a", 1, 2, 3, "i"), FileOp.RestoreTrash(opId, 4),
        )
        for (o in ops) assertEquals(OpsWire.op(o).toString(), OpsWire.op(o.copy2()).toString())
        // the policy: replace is ALWAYS there on a move, optional fields never as null
        assertEquals("false", OpsWire.op(FileOp.Move(opId, "a", "b"))["replace"].toString())
        for (o in ops) assertFalse(OpsWire.op(o).toString().contains("null"), o.toString())
        val up = UploadRequest(opId, "a.txt", 3)
        assertEquals(OpsWire.openUpload(up).toString(), OpsWire.openUpload(up.copy()).toString())
        assertEquals("false", OpsWire.openUpload(up)["create_only"].toString())
        assertFalse(OpsWire.openUpload(up).toString().contains("null"))
    }

    private fun FileOp.copy2(): FileOp = when (this) {
        is FileOp.Mkdir -> copy(); is FileOp.Move -> copy(); is FileOp.Delete -> copy(); is FileOp.RestoreTrash -> copy()
    }

    // ---- uploads ----
    @Test fun openHeadPatchCommitAbort() = runTest {
        val b = backend { req ->
            when {
                req.method == HttpMethod.Post && req.url.encodedPath.endsWith("/uploads") -> respond("""{"id":"u1","offset":0}""", HttpStatusCode.Created, json)
                req.method == HttpMethod.Head -> respond("", HttpStatusCode.NoContent, headersOf("Upload-Offset", "4"))
                req.method == HttpMethod.Patch -> respond("", HttpStatusCode.NoContent, headersOf("Upload-Offset", "7"))
                req.url.encodedPath.endsWith("/commit") -> respond(item("i9", "a.pdf"), HttpStatusCode.OK, json)
                else -> respond("", HttpStatusCode.NoContent)
            }
        }
        val h = b.openUpload("alice", UploadRequest(opId, "Taxes/a.pdf", 7, createOnly = true))
        assertEquals("u1", h.id)
        assertTrue((seen.last().body as TextContent).contentType?.match(io.ktor.http.ContentType.Application.Json) == true)
        val open = body(seen.last())
        assertEquals("Taxes/a.pdf", open["path"].toString().trim('"')); assertEquals("true", open["create_only"].toString()); assertTrue("hash" !in open)
        assertEquals(4L, b.uploadOffset("alice", "u1"))
        assertEquals("/v1/files/alice/uploads/u1", seen.last().url.encodedPath)
        assertEquals(7L, b.appendUpload("alice", "u1", 4, byteArrayOf(1, 2, 3)))
        val patch = seen.last()
        assertEquals("4", patch.headers["Upload-Offset"]); assertEquals("Bearer sbmcp_test", patch.headers[HttpHeaders.Authorization])
        assertEquals(3L, patch.body.contentLength)
        assertEquals("i9", b.commitUpload("alice", "u1").id)
        assertEquals("/v1/files/alice/uploads/u1/commit", seen.last().url.encodedPath)
        b.abortUpload("alice", "u1")
        assertEquals(HttpMethod.Delete, seen.last().method)
    }

    @Test fun anOffsetConflictCarriesTheRealOffset() = runTest {
        val b = backend { respond("""{"error":{"code":"offset","message":"m","current":{"offset":12}}}""", HttpStatusCode.Conflict, json) }
        val e = runCatching { b.appendUpload("alice", "u1", 4, byteArrayOf(1)) }.exceptionOrNull()
        assertIs<FilesError.OffsetMismatch>(e); assertEquals(12L, e.offset)
    }

    @Test fun aMissingOffsetHeaderIsNotZero() = runTest {
        val b = backend { respond("", HttpStatusCode.NoContent) }
        assertIs<FilesError.Decode>(runCatching { b.uploadOffset("alice", "u1") }.exceptionOrNull())
    }

    // ---- the lookup: three outcomes, nothing guessed ----
    private fun status(code: HttpStatusCode, text: String, hdr: Map<String, String> = emptyMap()) = backend {
        respond(text, code, io.ktor.http.Headers.build { append(HttpHeaders.ContentType, "application/json"); hdr.forEach { (k, v) -> append(k, v) } })
    }

    @Test fun lookupApplied() = runTest {
        val b = status(HttpStatusCode.OK, """{"op_id":"$opId","kind":"upload","item":"i1","content_rev":1,"place_rev":1,"hash":"ab","deleted":false,"ts":5}""")
        val s = b.opStatus("alice", opId, sentAtSec = 100, epoch = 3)
        assertEquals("i1", assertIs<OpStatus.Applied>(s).record.item)
        val u = seen.single().url
        assertEquals("/v1/files/alice/ops/$opId", u.encodedPath); assertEquals("100", u.parameters["sent"]); assertEquals("3", u.parameters["epoch"])
    }

    @Test fun lookupWithoutSentAndEpochAsksNeither() = runTest {
        val b = status(HttpStatusCode.OK, """{"op_id":"$opId"}""")
        b.opStatus("alice", opId)
        assertFalse(seen.single().url.parameters.contains("sent")); assertFalse(seen.single().url.parameters.contains("epoch"))
    }

    @Test fun onlyUnknownOpIsNotApplied() = runTest {
        val b = status(HttpStatusCode.NotFound, """{"error":{"code":"unknown_op","message":"m","op_result_floor":1700,"retention_days":30,"epoch":1}}""")
        assertEquals(OpStatus.NotApplied(1700), b.opStatus("alice", opId))
    }

    @Test fun anExpiredResultIsNotANo() = runTest {
        val b = status(HttpStatusCode.NotFound, """{"error":{"code":"op_expired","message":"m","op_result_floor":1700}}""")
        assertEquals(OpStatus.Expired(1700), b.opStatus("alice", opId))
    }

    @Test fun theFloorMayComeInTheHeader() = runTest {
        val b = status(HttpStatusCode.NotFound, """{"error":{"code":"unknown_op","message":"m"}}""", mapOf("X-Op-Floor" to "55"))
        assertEquals(OpStatus.NotApplied(55), b.opStatus("alice", opId))
    }

    @Test fun anythingElseIsAnErrorNeverNotApplied() = runTest {
        // a bare 404 (a proxy, a wrong route), an unknown code, an unknown_op with no floor anywhere, a 500: none may become "not applied"
        for ((code, text) in listOf(
            HttpStatusCode.NotFound to "",
            HttpStatusCode.NotFound to "<html>not found</html>",
            HttpStatusCode.NotFound to """{"error":{"code":"not_found","message":"m"}}""",
            HttpStatusCode.NotFound to """{"error":{"code":"unknown_op","message":"m"}}""",
            HttpStatusCode.InternalServerError to """{"error":{"code":"internal","message":"m"}}""",
        )) {
            val e = runCatching { status(code, text).opStatus("alice", opId) }.exceptionOrNull()
            assertTrue(e is FilesError, "$code $text -> $e")
        }
    }

    // ---- versions, capabilities ----
    @Test fun restoreVersionPostsToTheVersion() = runTest {
        val b = backend { respond(item("i1", "a.txt"), HttpStatusCode.OK, json) }
        assertEquals("i1", b.restoreVersion("alice", 12).id)
        assertEquals("/v1/files/alice/versions/12/restore", seen.single().url.encodedPath); assertEquals(HttpMethod.Post, seen.single().method)
    }

    @Test fun theWritePathOffersWritesButNotWhatIsNotBuilt() = runTest {
        val b = backend { respond("{}", HttpStatusCode.OK, json) }
        for (c in listOf(Capability.WRITE, Capability.RESUMABLE_UPLOAD, Capability.OP_LOOKUP)) assertTrue(c in b.capabilities, "$c")
        for (c in listOf(Capability.TWO_WAY_SYNC, Capability.SHARE_WITH_PEOPLE, Capability.SEMANTIC_SEARCH, Capability.EXTERNAL_LINKS)) assertFalse(c in b.capabilities, "$c")
        assertIs<FilesError.Unsupported>(runCatching { b.changes("alice") }.exceptionOrNull())
        assertIs<FilesError.Unsupported>(runCatching { b.members("alice") }.exceptionOrNull())
        assertTrue(seen.isEmpty())
        assertTrue(FilesGate.allowed(FilesAction.UPLOAD, b.capabilities, SpaceRole.WRITE))
        assertFalse(FilesGate.allowed(FilesAction.UPLOAD, b.capabilities, SpaceRole.READ))
        assertFalse(FilesGate.allowed(FilesAction.SHARE_WITH_PEOPLE, b.capabilities, SpaceRole.OWNER))
    }

    @Test fun nullIsNotMissingForTheItemOfAnOkResult() = runTest {
        val b = backend { respond("""{"results":[{"ok":true}]}""", HttpStatusCode.OK, json) }
        val o = b.apply("alice", listOf(FileOp.Mkdir(opId, "x"))).single()
        assertIs<FilesError.Decode>((o as OpOutcome.Failed).error)
    }
}
