// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeFinishRequest
import io.github.enricof64.eri.shared.history.CodeFiles
import io.github.enricof64.eri.shared.history.CodeModelChangeRequest
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.nav.ChatLink
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.CodeApi
import io.github.enricof64.eri.shared.net.SseParser
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.
class CodeApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String, headers: io.ktor.http.Headers = json) =
        CodeApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, headers)
        }))

    @Test fun createSendsTheChosenModeAndModels() = runTest {
        val a = api(body = """{"id":"a1","status":"queued","mode":"worktree","branch":"eri/code/x","deep_link":"brain://code/a1",
            "approvals":{},"unknown_field":1}""")
        val s = a.create(CodeCreateRequest(mode = "worktree", task = "Add a helper", path = "demo-app", model = "local-coder"))
        assertEquals("eri/code/x", s.branch)
        assertEquals("/v1/code/sessions", seen.last().url.encodedPath)
        val sent = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("worktree", sent["mode"]!!.jsonPrimitive.content)
        assertEquals("demo-app", sent["path"]!!.jsonPrimitive.content)
        assertNull(sent["slug"])
        assertEquals("Bearer sbmcp_t", seen.last().headers[HttpHeaders.Authorization])
    }

    @Test fun createSendsTheSessionModeFlags() = runTest {
        val a = api(body = """{"id":"a2","status":"queued","mode":"worktree","session_mode":"auto",
            "auto":{"caps":{"wall_s":3600,"llm_calls":200,"failures":5,"registries":false},"used":{"wall_s":0,"llm_calls":0,"failures":0,"auto_approved":0}}}""")
        val s = a.create(CodeCreateRequest(mode = "worktree", task = "Refactor the router", path = "demo-app",
            sessionMode = "auto", autoConfirmed = true))
        assertEquals("auto", s.sessionMode)
        assertEquals(200, s.auto!!.caps.llmCalls)
        val sent = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("auto", sent["session_mode"]!!.jsonPrimitive.content)
        assertEquals("true", sent["auto_confirmed"]!!.jsonPrimitive.content)
        // not asked: not sent
        assertNull(sent["openspec_init"])
    }

    @Test fun createSendsTheReasoningOnlyWhenChosen() = runTest {
        val a = api(body = """{"id":"a3","status":"idle"}""")
        a.create(CodeCreateRequest(mode = "worktree", path = "demo-app", model = "local-coder", reasoning = "high",
            plannerModel = "local-planner", plannerReasoning = "off"))
        val sent = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("high", sent["reasoning"]!!.jsonPrimitive.content)
        assertEquals("off", sent["planner_reasoning"]!!.jsonPrimitive.content)
        a.create(CodeCreateRequest(mode = "worktree", path = "demo-app", model = "plain-model"))
        val plain = Json.parseToJsonElement(bodies.last()).jsonObject
        assertNull(plain["reasoning"])
        assertNull(plain["planner_reasoning"])
    }

    // SPEC §193: the advisor of a session, on with its API model or off
    @Test fun setAdvisorPostsTheChoiceAndReadsTheView() = runTest {
        val a = api(body = """{"enabled":true,"model":"p1/claude-opus-5-5","label":"Claude Opus 5.5 - API"}""")
        val v = a.setAdvisor("s1", true, "p1/claude-opus-5-5")
        assertEquals("/v1/code/sessions/s1/advisor", seen.last().url.encodedPath)
        assertEquals("POST", seen.last().method.value)
        val sent = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("true", sent["enabled"]!!.jsonPrimitive.content)
        assertEquals("p1/claude-opus-5-5", sent["model"]!!.jsonPrimitive.content)
        assertEquals("Claude Opus 5.5 - API", v.label)
        assertEquals(true, v.enabled)
        val off = api(body = """{"enabled":false,"model":"p1/claude-opus-5-5","label":"Claude Opus 5.5 - API"}""")
            .setAdvisor("s1", false)
        assertEquals(false, off.enabled)
        assertNull(Json.parseToJsonElement(bodies.last()).jsonObject["model"])
    }

    @Test fun setModelPostsTheChoiceAndReadsTheSession() = runTest {
        val a = api(body = """{"id":"s1","status":"idle","model":"local-coder","changed":true,
            "model_info":{"id":"local-coder","model":"local-coder","label":"Local Coder 27B","reasoning":"medium","paid":false,"cloud":false},
            "planner_model_info":null}""")
        val s = a.setModel("s1", CodeModelChangeRequest(model = "local-coder", reasoning = "medium"))
        assertEquals("/v1/code/sessions/s1/model", seen.last().url.encodedPath)
        assertEquals("POST", seen.last().method.value)
        val sent = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("local-coder", sent["model"]!!.jsonPrimitive.content)
        assertEquals("medium", sent["reasoning"]!!.jsonPrimitive.content)
        assertEquals("Local Coder 27B", s.modelInfo!!.label)
        assertNull(s.plannerModelInfo)
        // only the reasoning changes: no `model` key at all
        a.setModel("s1", CodeModelChangeRequest(reasoning = "off"))
        val only = Json.parseToJsonElement(bodies.last()).jsonObject
        assertNull(only["model"])
        assertEquals("off", only["reasoning"]!!.jsonPrimitive.content)
    }

    @Test fun planReviewAndMode() = runTest {
        val p = api(body = """{"session_mode":"plan","plan":{"state":"proposed","change":"add-slugify","revision":2,"current":null,
            "error":null,"verify":null,"validation":null,"archived_as":null,"light":false,"init":null,"done":0,"total":1,
            "tasks":[{"id":"1.1","text":"Add slugify()","done":false,"section":null}]},
            "docs":{"change":"add-slugify","path":"openspec/changes/add-slugify","proposal":"## Why","design":null,"tasks":"- [ ] 1.1",
            "specs":[{"path":"specs/text/spec.md","text":"### Requirement"}],"skip_specs":false}}""").plan("s1")
        assertEquals("/v1/code/sessions/s1/plan", seen.last().url.encodedPath)
        assertEquals("proposed", p.plan!!.state)
        assertEquals(false, p.plan!!.init)
        assertEquals("1.1", p.plan!!.tasks!!.single().id)
        assertNull(p.docs!!.design)
        assertEquals("specs/text/spec.md", p.docs!!.specs.single().path)

        api(body = """{"started":true,"kind":"revise"}""").reviewPlan("s1", "revise", "Keep the old helper")
        assertEquals("/v1/code/sessions/s1/plan/review", seen.last().url.encodedPath)
        val review = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("revise", review["action"]!!.jsonPrimitive.content)
        assertEquals("Keep the old helper", review["feedback"]!!.jsonPrimitive.content)

        val m = api(body = """{"session_mode":"plan","from":"auto"}""").setMode("s1", "plan", true)
        assertEquals("/v1/code/sessions/s1/mode", seen.last().url.encodedPath)
        assertEquals("auto", m.from)
        val mode = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("plan", mode["session_mode"]!!.jsonPrimitive.content)
        assertEquals("true", mode["openspec_init"]!!.jsonPrimitive.content)

        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.UnprocessableEntity, """{"error":{"code":"code.openspec_consent","message":"consent"}}""").setMode("s1", "plan")
        }
        assertEquals("code.openspec_consent", e.code)
    }

    // SPEC §147: «Manda a ERI Code» — the artifact sent with the session, the project's checkout
    @Test fun createSendsTheArtifactOnlyWhenGiven() = runTest {
        val a = api(body = """{"id":"a4","status":"idle"}""")
        a.create(CodeCreateRequest(mode = "worktree", path = "demo-app", artifactId = "art_0123456789abcdef"))
        assertEquals("art_0123456789abcdef", Json.parseToJsonElement(bodies.last()).jsonObject["artifact_id"]!!.jsonPrimitive.content)
        a.create(CodeCreateRequest(mode = "worktree", path = "demo-app"))
        assertNull(Json.parseToJsonElement(bodies.last()).jsonObject["artifact_id"])
    }

    @Test fun checkoutReadsHowTheProjectOpens() = runTest {
        val a = api(body = """{"project_id":"pr_01JAAAAAAAAAAAAAAAAAAAAAA1","name":"Acme","slug":"acme","space_id":null,
            "mode":"worktree","path":"app"}""")
        val c = a.checkout("pr_01JAAAAAAAAAAAAAAAAAAAAAA1")!!
        assertEquals("/v1/code/projects/pr_01JAAAAAAAAAAAAAAAAAAAAAA1/checkout", seen.last().url.encodedPath)
        assertEquals("app", c.path)
        assertEquals("worktree", c.mode)
        assertNull(c.spaceId)
        assertNull(api(HttpStatusCode.Conflict, """{"error":{"code":"code.checkout_no_checkout","message":"x"}}""").checkout("pr_x"))
    }

    @Test fun projectsAskForDetails() = runTest {
        val l = api(body = """{"root":"/p","results":[{"path":"demo-app","git":true,"kind":"repo","branch":"main","dirty":false},
            {"path":"notes","git":false,"kind":"folder"}]}""").projects()
        assertEquals("true", seen.last().url.parameters["details"])
        assertEquals(listOf("demo-app", "notes"), l.results.map { it.path })
        assertEquals(false, l.results[0].dirty)
    }

    @Test fun forbiddenIsAnApiException() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Forbidden, """{"error":{"code":"code.forbidden","message":"owner only"}}""").sessions()
        }
        assertEquals(403, e.status)
        assertEquals("code.forbidden", e.code)
    }

    @Test fun capabilitiesMissingEndpointMeansNoForges() = runTest {
        assertTrue(api(HttpStatusCode.NotFound, """{"detail":"Not Found"}""").capabilities().providers.isEmpty())
        val c = api(body = """{"providers":{
            "github":{"connected":true,"usable":true,"push":true,"pr":true,"create_repo":true,"pr_kind":"pull_request",
              "connections":[{"id":"c1","label":"Work","login":"demo-user","web_url":"https://github.example"},
                {"id":"app","label":"GitHub App","login":"eri-acme[bot]","web_url":"https://github.example"},
                {"id":"c3","label":"GitHub","login":"demo-gh","web_url":"https://github.example","app":true}]},
            "forgejo":{"connected":true,"usable":false,"push":false,"pr":false,"create_repo":false,"connections":[{"id":"c2"}]}},
            "can_manage":false,"finish_actions":{"worktree":["keep","discard","pr"],"direct":["keep","discard"]}}""").capabilities()
        assertEquals(listOf("c1", "app", "c3"), c.targets("pr").map { it.connection.id })
        // the install's GitHub App and «Connetti GitHub» open PRs but never create repositories (SPEC §88, §89)
        assertEquals("c1", c.targets("publish").single().connection.id)
        assertTrue(c.offers("worktree", "pr"))
        assertTrue(!c.offers("direct", "pr"))
    }

    @Test fun finishAndApprovalPaths() = runTest {
        val a = api(body = """{"status":"approval_pending","approval_id":"ap1"}""")
        val r = a.finish("s1", CodeFinishRequest("publish", connectionId = "c1", repoName = "demo-app", private = true))
        assertEquals("ap1", r.approvalId)
        assertEquals("/v1/code/sessions/s1/finish", seen.last().url.encodedPath)
        val sent = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("c1", sent["connection_id"]!!.jsonPrimitive.content)
        assertEquals("demo-app", sent["repo_name"]!!.jsonPrimitive.content)
        api(body = """{"id":"ap1","status":"approved"}""").decide("s1", "start", "approve", "n0")
        assertEquals("/v1/code/sessions/s1/approvals/start", seen.last().url.encodedPath)
    }

    @Test fun eventStreamYieldsEventsAndPings() = runTest {
        val sse = ": open\n\nid: 4\ndata: {\"seq\":4,\"type\":\"status\",\"status\":\"running\"}\n\n: ping\n\n" +
            "id: 5\ndata: {\"seq\":5,\"type\":\"text_delta\",\"delta\":\"hi\"}\n\n"
        val out = api(body = sse, headers = headersOf(HttpHeaders.ContentType, "text/event-stream")).events("s1", 3).toList()
        assertEquals("3", seen.last().url.parameters["after"])
        assertEquals("1", seen.last().url.parameters["view"])
        assertEquals(3, out.size)
        assertEquals("running", out[0]!!["status"]!!.jsonPrimitive.content)
        assertNull(out[1])
        assertEquals("hi", out[2]!!["delta"]!!.jsonPrimitive.content)
    }

    @Test fun sseParserJoinsDataLines() {
        val p = SseParser()
        assertNull(p.line("id: 9"))
        assertNull(p.line("data: a"))
        assertNull(p.line("data: b"))
        assertEquals(SseParser.Event("9", "a\nb"), p.line(""))
        assertEquals(SseParser.Ping, p.line(": ping"))
        assertNull(p.line(": open"))
        assertNull(p.line(""))
    }

    @Test fun codeDeepLink() {
        assertEquals(BrainRoute.Code("0123abcd"), BrainRoute.parse("brain://code/0123abcd"))
        assertEquals(BrainRoute.Code(null), BrainRoute.parse("brain://code/..%2Fx"))
        assertEquals("brain://code/abc", ChatLink.codeUri("abc"))
        assertNull(ChatLink.codeUri("a/b"))
    }

    @Test fun registryAndPaidUsage() = runTest {
        val a = api(body = """{"use":"chat","results":[{"id":"local-chat","label":"Local","paid":false},
            {"id":"openrouter/vendor/model-x","label":"Model X","paid":true,"available":true,
             "cost":{"input_per_mtok":0.5,"output_per_mtok":1.5,"currency":"USD"},"cost_note":"Billed by the provider"}],
            "defaults":{"chat":"local-chat","code_executor":"local-coder","code_planner":"local-coder"}}""")
        val r = a.registry("chat")
        assertEquals("/v1/models/registry", seen.last().url.encodedPath)
        assertEquals("chat", seen.last().url.parameters["use"])
        assertEquals(listOf(false, true), r.results.map { it.paid })
        assertEquals(1.5, r.results[1].cost?.outputPerMtok)
        assertEquals("local-chat", r.defaults["chat"])
        // SPEC §73 fields are optional: an older server's rows parse with the defaults
        assertEquals(false, r.results[1].cloud)
        assertEquals(null, r.results[1].vendor)

        val u = api(body = """{"total":{"amount":0.0123,"currency":"USD"},"by_model":[],"month":{"amount":1.5,"currency":"USD"}}""")
            .paidUsage("c1")
        assertEquals("/v1/models/paid/usage", seen.last().url.encodedPath)
        assertEquals("c1", seen.last().url.parameters["ref"])
        assertEquals(0.0123, u.total?.amount)
    }

    @Test fun usageAsksForTheWindowTheViewAndTheScopeAndAnOlderServerHasNone() = runTest {
        val r = api(body = """{"days":7,"group":"model","scope":"me","rows":[{"key":"local-a","messages":3}],"total":{"messages":3}}""").usage(7, "model")
        assertEquals("/v1/usage", seen.last().url.encodedPath)
        assertEquals("7", seen.last().url.parameters["days"])
        assertEquals("model", seen.last().url.parameters["group"])
        assertEquals("me", seen.last().url.parameters["scope"])
        assertEquals(3, r?.rows?.single()?.messages)
        assertEquals(null, api(HttpStatusCode.NotFound, """{"error":{"code":"usage.off","message":"off"}}""").usage(30, "day"))
    }

    @Test fun diskLowIsAnApiExceptionWithItsCode() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.InsufficientStorage, """{"error":{"code":"code.disk_low","message":"2.1 GB free, 10 GB needed"}}""")
                .create(CodeCreateRequest(mode = "worktree", task = "x", path = "demo-app"))
        }
        assertEquals(507, e.status)
        assertEquals("code.disk_low", e.code)
    }

    // SPEC §86: local forks of a main project
    @Test fun forksReadsTheListAndCleanupSendsTheProject() = runTest {
        val a = api(body = """{"project":"acme-care","default_branch":"main","counts":{"merged":1},
            "forks":[{"path":"wt-login","name":"wt-login","kind":"worktree","branch":"feat/login","state":"merged",
            "merged_by":"squash","last_commit":1760000000,"ahead":2,"behind":5,"dirty":false,"unpushed":2,
            "pr":{"number":7,"url":"https://forge.example/acme/acme-care/pull/7","state":"merged"},
            "cleanable":true,"blocked":[],"future_field":1}]}""")
        val d = a.forks("acme-care", fresh = true)
        assertEquals("/v1/code/forks", seen.last().url.encodedPath)
        assertEquals("acme-care", seen.last().url.parameters["project"])
        assertEquals("true", seen.last().url.parameters["fresh"])
        val f = d.forks.single()
        assertEquals("merged", f.state)
        assertEquals(7, f.pr!!.number)
        assertTrue(f.cleanable)
        assertEquals(1_760_000_000L, f.lastCommit)

        val b = api(body = """{"removed":[{"path":"wt-login","branch":"feat/login"}],"skipped":[{"path":"wt-x","reasons":["dirty"]}],"errors":[]}""")
        val r = b.cleanForks("acme-care", listOf("wt-login"))
        assertEquals("/v1/code/forks/cleanup", seen.last().url.encodedPath)
        val sent = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("acme-care", sent["project"]!!.jsonPrimitive.content)
        assertEquals("wt-login", sent["paths"]!!.toString().trim('[', ']', '"'))
        assertEquals(1, r.removed.size)
        assertEquals(listOf("dirty"), r.skipped.single().reasons)
    }

    // SPEC §112: new project creation
    @Test fun newProjectSendTheRequestBody() = runTest {
        val a = api(status = HttpStatusCode.Accepted, body = """{"key":"np_xyz","status":"approval_pending","kind":"scratch",
            "space_id":"personal:alice","name":"my-app","repo":{"full":"alice/my-app","url":"https://github.test/alice/my-app",
            "default_branch":"main","private":true},"upstream":null,"folder":"/projects/my-app","project_id":"proj_123",
            "chat_folder_id":"fold_456","session_id":null,"approval_id":"ap_789",
            "approval":{"id":"ap_789","title":"Create new project","body":"GitHub: Create repo alice/my-app","status":"pending",
            "can_approve":true,"nonce":"${"a".repeat(32)}"}}""")
        val r = a.newProject(io.github.enricof64.eri.shared.history.NewProjectRequest(
            kind = "scratch", name = "my-app", spaceId = "personal:alice", description = "My app",
            connectionId = "conn_123", repoOwner = null, private = true, license = null, gitignore = null,
            sourceUrl = null, gitInit = true, brainProject = true, openSession = false, task = null
        ))
        assertEquals("/v1/code/projects", seen.last().url.encodedPath)
        assertEquals("POST", seen.last().method.value)
        val sent = Json.parseToJsonElement(bodies.last()).jsonObject
        assertEquals("scratch", sent["kind"]!!.jsonPrimitive.content)
        assertEquals("my-app", sent["name"]!!.jsonPrimitive.content)
        assertEquals("personal:alice", sent["space_id"]!!.jsonPrimitive.content)
        assertEquals("conn_123", sent["connection_id"]!!.jsonPrimitive.content)
        assertEquals("approval_pending", r.status)
        assertEquals("np_xyz", r.key)
        assertEquals("ap_789", r.approvalId)
        assertEquals("pending", r.approval!!.status)
    }

    @Test fun newProjectStatusPolls() = runTest {
        val a = api(body = """{"key":"np_xyz","status":"done","kind":"scratch","space_id":"personal:alice",
            "name":"my-app","repo":{"full":"alice/my-app","url":"https://github.test/alice/my-app",
            "default_branch":"main","private":true},"upstream":null,"folder":"/projects/my-app","project_id":"proj_123",
            "chat_folder_id":"fold_456","session_id":"sess_abc","approval_id":null,"approval_status":"executed"}""")
        val r = a.newProjectStatus("np_xyz")
        assertEquals("/v1/code/projects/new/np_xyz", seen.last().url.encodedPath)
        assertEquals("GET", seen.last().method.value)
        assertEquals("done", r.status)
        assertEquals("sess_abc", r.sessionId)
    }

    // SPEC §126: the default space for «Nuovo progetto»
    @Test fun projectsSpaceReadsTheDefaultSpace() = runTest {
        val a = api(body = """{"space":{"id":"ws_01ABC","kind":"work","name":"Acme","source":"setting"}}""")
        val s = a.projectsSpace()
        assertEquals("/v1/code/projects/space", seen.last().url.encodedPath)
        assertEquals("GET", seen.last().method.value)
        assertEquals("ws_01ABC", s.id)
        assertEquals("work", s.kind)
        assertEquals("Acme", s.name)
        assertEquals("setting", s.source)
        assertTrue(s.isWork)
    }

    // SPEC §137: a shared file is streamed, with the session's auth, from its own route
    @Test fun downloadSharedStreamsTheBytes() = runTest {
        val payload = ByteArray(200_000) { (it % 251).toByte() }
        val a = CodeApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            respond(payload, HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/vnd.android.package-archive"))
        }))
        var got = ByteArray(0)
        var chunks = 0
        val n = a.downloadShared("s1", "0123456789ab") { b, len -> got += b.copyOf(len); chunks++ }
        assertEquals(payload.size.toLong(), n)
        assertTrue(payload.contentEquals(got))
        assertTrue(chunks >= 1)
        assertEquals("/v1/code/sessions/s1/shared/0123456789ab", seen.last().url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen.last().headers[HttpHeaders.Authorization])
    }

    @Test fun downloadSharedRefusesBadIdsAndReportsTheServersError() = runTest {
        val a = api(HttpStatusCode.NotFound, """{"error":{"code":"share.missing","message":"no such shared file"}}""")
        val before = seen.size
        val bad = assertFailsWith<BrainApiException> { a.downloadShared("s1", "../index") { _, _ -> } }
        assertEquals("share.missing", bad.code)
        assertEquals(before, seen.size)                       // never sent
        val e = assertFailsWith<BrainApiException> { a.downloadShared("s1", "0123456789ab") { _, _ -> } }
        assertEquals(404, e.status)
        assertEquals("share.missing", e.code)
    }

    // SPEC §147: the file browser — listing, preview and download, project and session
    @Test fun filesListsAProjectFolderAndASessionWorkspace() = runTest {
        val a = api(body = """{"project":{"id":"pr_01JAAAAAAAAAAAAAAAAAAAAAA1","name":"Acme"},"folders":["app"],"folder":"app",
            "path":"src","entries":[{"name":"main.kt","path":"src/main.kt","kind":"file","size":12,"modified":1,"mime":"",
            "locked":false,"ignored":false,"link":false},{"name":".env","path":"src/.env","kind":"file","locked":true}],
            "truncated":false,"extra":1}""")
        val src = CodeFiles.project("pr_01JAAAAAAAAAAAAAAAAAAAAAA1", folder = "app")!!
        val l = a.files(src, "src")
        assertEquals(2, l.entries.size)
        assertTrue(l.entries[1].locked)
        assertEquals("/v1/code/projects/pr_01JAAAAAAAAAAAAAAAAAAAAAA1/files", seen.last().url.encodedPath)
        assertEquals("src", seen.last().url.parameters["path"])
        assertEquals("app", seen.last().url.parameters["folder"])
        val ses = CodeFiles.session("c0ffee00c0ffee00", space = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0")!!
        a.files(ses)
        assertEquals("/v1/code/sessions/c0ffee00c0ffee00/files", seen.last().url.encodedPath)
        assertEquals("ws_01JABCDEFGHJKMNPQRSTVWXYZ0", seen.last().url.parameters["space"])
        assertNull(seen.last().url.parameters["path"])
        val before = seen.size
        assertFailsWith<BrainApiException> { a.files(ses, "../etc") }
        assertEquals(before, seen.size)                       // never sent
    }

    @Test fun downloadFileStreamsAndPreviewReportsTheCap() = runTest {
        val payload = ByteArray(150_000) { (it % 13).toByte() }
        val a = CodeApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            if (req.url.parameters["mode"] == "preview") {
                respond("""{"error":{"code":"browse.too_large","message":"too big"}}""", HttpStatusCode.PayloadTooLarge, json)
            } else {
                respond(payload, HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/vnd.android.package-archive"))
            }
        }))
        val src = CodeFiles.session("c0ffee00c0ffee00")!!
        var got = ByteArray(0)
        val n = a.downloadFile(src, "out/app.apk") { b, len -> got += b.copyOf(len) }
        assertEquals(payload.size.toLong(), n)
        assertTrue(payload.contentEquals(got))
        assertEquals("/v1/code/sessions/c0ffee00c0ffee00/file", seen.last().url.encodedPath)
        assertEquals("download", seen.last().url.parameters["mode"])
        assertEquals("out/app.apk", seen.last().url.parameters["path"])
        val e = assertFailsWith<BrainApiException> { a.filePreview(src, "big.log") }
        assertEquals(413, e.status)
        assertEquals("browse.too_large", e.code)
        val before = seen.size
        assertFailsWith<BrainApiException> { a.downloadFile(src, "") { _, _ -> } }
        assertEquals(before, seen.size)
    }
}
