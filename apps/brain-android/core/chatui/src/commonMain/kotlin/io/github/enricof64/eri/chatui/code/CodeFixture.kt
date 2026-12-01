// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.history.CodeCatalog
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeDiff
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeFileEntry
import io.github.enricof64.eri.shared.history.CodeFileList
import io.github.enricof64.eri.shared.history.CodeFileSource
import io.github.enricof64.eri.shared.history.CodeFileStat
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.model.ApprovalRequest
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Invented sessions for the iOS app's `-eriDevFixture` run and for tests: no real project, branch or person. */
class FixtureCodeBackend : CodeBackend {
    private fun now(): Double = kotlin.time.Clock.System.now().epochSeconds.toDouble()

    private val all = listOf(
        CodeSession(id = "fx-code-1", conversationId = "fx-code", title = "Add a retry to the sync client", path = "acme-sync", branch = "eri/retry-sync", mode = "worktree",
            status = CodeStatus.RUNNING, updated = now() - 90, model = "qwen-27b", lastText = "Reading the client and its tests."),
        CodeSession(id = "fx-code-2", title = "Fix the date picker on small screens", path = "acme-app", branch = "eri/date-picker", mode = "worktree",
            status = CodeStatus.WAITING_APPROVAL, approvals = mapOf("r1" to "ap-fixture-1"), updated = now() - 1200, spaceId = "ws_fixture", lastText = "I want to run the test suite."),
        CodeSession(id = "fx-code-3", title = "Document the export format", path = "acme-docs", branch = "eri/export-docs", mode = "worktree",
            status = CodeStatus.FINISHED, updated = now() - 90_000, prUrl = "https://example.invalid/pr/12", lastText = "Done: the format is documented."),
        CodeSession(id = "fx-code-4", title = "Speed up the nightly job", path = "acme-jobs", branch = "eri/nightly", mode = "direct",
            status = CodeStatus.ERROR, updated = now() - 400_000),
    )

    override suspend fun sessions(): List<CodeSession> = all
    override suspend fun session(id: String): CodeSession =
        if (id == "fx-code-new") CodeSession(id = id, mode = created?.mode ?: "worktree", path = created?.path, status = CodeStatus.IDLE, awaitingFirstMessage = true, updated = now())
        else all.first { it.id == id }

    override suspend fun snapshot(id: String, after: Int): CodeEventsSnapshot =
        CodeEventsSnapshot(seq = history(id).size, events = history(id).filter { (it["seq"].toString().toIntOrNull() ?: 0) > after })

    /** Nothing new ever arrives: the fixture's sessions are frozen at the moment of the screenshot. */
    override fun events(id: String, after: Int): Flow<JsonObject?> = flow { awaitCancellation() }

    override suspend fun catalog(): CodeCatalog = CodeCatalog(projects = listOf(
        CodeProject(path = "acme-sync", git = true, kind = "repo", branch = "main", dirty = false),
        CodeProject(path = "acme-app", git = true, kind = "repo", branch = "main", dirty = true, projectId = "pr_FIXTURE"),
        CodeProject(path = "scratch-notes", git = false, kind = "folder"),
    ))

    /** What the last create asked for (tests and screenshots). */
    var created: CodeCreateRequest? = null

    override suspend fun create(body: CodeCreateRequest): CodeSession {
        created = body
        return CodeSession(id = "fx-code-new", mode = body.mode, path = body.path, status = CodeStatus.IDLE, awaitingFirstMessage = true, updated = now())
    }

    override suspend fun diff(id: String): CodeDiff = CodeDiff(
        base = "main",
        files = listOf(CodeFileStat("docs/export.md", 4, 1, "modified"), CodeFileStat("docs/example.json", 3, 0, "added")),
        diff = FIXTURE_DIFF,
    )

    override suspend fun files(src: CodeFileSource, path: String): CodeFileList = CodeFileList(
        path = path,
        entries = if (path.isEmpty()) listOf(
            CodeFileEntry("docs", "docs", "dir", modified = 1),
            CodeFileEntry("src", "src", "dir", modified = 1),
            CodeFileEntry("README.md", "README.md", "file", 312, 1, "text/markdown"),
            CodeFileEntry("build.gradle", "build.gradle", "file", 1800, 1, "text/plain"),
            CodeFileEntry(".gitignore", ".gitignore", "file", 40, 1, "text/plain", ignored = true),
        ) else listOf(
            CodeFileEntry("export.md", "$path/export.md", "file", 700, 1, "text/markdown"),
            CodeFileEntry("example.json", "$path/example.json", "file", 120, 1, "application/json"),
        ),
    )

    override suspend fun filePreview(src: CodeFileSource, path: String): ByteArray = when {
        path.endsWith(".md") -> "# Export format\n\nOne **JSON** document per day:\n\n```json\n{ \"day\": \"2026-01-01\", \"items\": [] }\n```\n".encodeToByteArray()
        else -> "plugins {\n    id 'java'\n}\n\nrepositories {\n    mavenCentral()\n}\n".encodeToByteArray()
    }

    /** What the fixture's actions recorded, for tests and screenshots. */
    val sent = mutableListOf<String>()
    var decided: String? = null

    override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) { sent += "$delivery:$text" }
    override suspend fun uploadFile(id: String, name: String, bytes: ByteArray) {}
    override suspend fun models(): List<CodeModelInfo> = listOf(
        CodeModelInfo(id = "qwen-27b", label = "Qwen 27B", kind = "local", codeRoles = listOf("executor"), reasoningOptions = listOf("off", "low", "medium", "high"),
            startReasoning = "medium"),
        CodeModelInfo(id = "gemma-31b", label = "Gemma 31B", kind = "local", codeRoles = listOf("executor")),
        CodeModelInfo(id = "sonnet", label = "Claude Sonnet", kind = "paid", paid = true, cloud = true, vendor = "anthropic", codeRoles = listOf("executor"),
            reasoningOptions = listOf("off", "low", "high"), startReasoning = "low"),
    )
    override suspend fun setModel(id: String, model: String?, reasoning: String?): CodeSession = all.first { it.id == id }.copy(model = model ?: "qwen-27b")
    override suspend fun abort(id: String) {}
    override suspend fun resume(id: String) {}
    override suspend fun approval(approvalId: String): ApprovalRequest =
        ApprovalRequest(id = approvalId, status = "pending", text = "run the test suite", nonce = "fixture-nonce", expires = now() + 600)
    override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) { decided = "$key:$decision" }

    private fun history(id: String): List<JsonObject> = when (id) {
        "fx-code-1" -> running()
        "fx-code-2" -> waiting()
        "fx-code-3" -> finished()
        "fx-code-new" -> emptyList()
        else -> emptyList()
    }

    private fun ev(seq: Int, type: String, f: kotlinx.serialization.json.JsonObjectBuilder.() -> Unit = {}) =
        buildJsonObject { put("seq", seq); put("type", type); f() }

    private fun tool(seq: Int, id: String, name: String, args: String, status: String) = ev(seq, "step") {
        put("step", buildJsonObject { put("id", id); put("kind", "tool"); put("name", name); put("args", args); put("status", status) })
    }

    private fun running() = listOf(
        ev(1, "status") { put("status", "running") },
        ev(2, "user_message") { put("text", "Add a retry with backoff to the sync client and a test for it.") },
        tool(3, "t1", "read", "src/sync/client.kt", "ok"),
        tool(4, "t2", "grep", "RetryPolicy", "ok"),
        tool(5, "t3", "edit", "src/sync/client.kt", "running"),
        ev(6, "text_delta") { put("delta", "I found the client and will wrap the request in a retry with **exponential backoff**:\n\n```kotlin\nrepeat(3) { attempt ->\n    runCatching { send() }.onSuccess { return it }\n    delay(100L shl attempt)\n}\n```") },
    )

    private fun waiting() = listOf(
        ev(1, "status") { put("status", "waiting_approval") },
        ev(2, "user_message") { put("text", "Fix the date picker on small screens.") },
        tool(3, "t1", "read", "ui/DatePicker.kt", "ok"),
        tool(4, "t2", "edit", "ui/DatePicker.kt", "ok"),
        ev(5, "approval_pending") { put("request_id", "r1"); put("reason", "run the test suite"); put("tool", "bash"); put("args", "./gradlew test") },
    )

    private fun finished() = listOf(
        ev(1, "user_message") { put("text", "Document the export format.") },
        tool(2, "t1", "read", "docs/export.md", "ok"),
        tool(3, "t2", "write", "docs/export.md", "ok"),
        ev(4, "file_changed") { put("path", "docs/export.md"); put("added", 42); put("removed", 3) },
        ev(5, "done") { put("status", "ok"); put("text", "Done: the export format is documented, with an example for each field.") },
        ev(6, "finished") { put("action", "pr"); put("branch", "eri/export-docs"); put("pr_url", "https://example.invalid/pr/12") },
    )
}

private val FIXTURE_DIFF = """diff --git a/docs/export.md b/docs/export.md
index 1111111..2222222 100644
--- a/docs/export.md
+++ b/docs/export.md
@@ -1,4 +1,7 @@
 # Export format
-Describes the export.
+Describes the export: one JSON document per day.
+
+Every field is optional unless it says otherwise.
+See `example.json`.
 
 ## Fields
diff --git a/docs/example.json b/docs/example.json
new file mode 100644
--- /dev/null
+++ b/docs/example.json
@@ -0,0 +1,3 @@
+{
+  "day": "2026-01-01"
+}
"""
