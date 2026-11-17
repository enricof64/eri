package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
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
        CodeSession(id = "fx-code-1", title = "Add a retry to the sync client", path = "acme-sync", branch = "eri/retry-sync", mode = "worktree",
            status = CodeStatus.RUNNING, updated = now() - 90, model = "qwen-27b", lastText = "Reading the client and its tests."),
        CodeSession(id = "fx-code-2", title = "Fix the date picker on small screens", path = "acme-app", branch = "eri/date-picker", mode = "worktree",
            status = CodeStatus.WAITING_APPROVAL, approvals = mapOf("r1" to "ap-fixture-1"), updated = now() - 1200, spaceId = "ws_fixture", lastText = "I want to run the test suite."),
        CodeSession(id = "fx-code-3", title = "Document the export format", path = "acme-docs", branch = "eri/export-docs", mode = "worktree",
            status = CodeStatus.FINISHED, updated = now() - 90_000, prUrl = "https://example.invalid/pr/12", lastText = "Done: the format is documented."),
        CodeSession(id = "fx-code-4", title = "Speed up the nightly job", path = "acme-jobs", branch = "eri/nightly", mode = "direct",
            status = CodeStatus.ERROR, updated = now() - 400_000),
    )

    override suspend fun sessions(): List<CodeSession> = all
    override suspend fun session(id: String): CodeSession = all.first { it.id == id }

    override suspend fun snapshot(id: String, after: Int): CodeEventsSnapshot =
        CodeEventsSnapshot(seq = history(id).size, events = history(id).filter { (it["seq"].toString().toIntOrNull() ?: 0) > after })

    /** Nothing new ever arrives: the fixture's sessions are frozen at the moment of the screenshot. */
    override fun events(id: String, after: Int): Flow<JsonObject?> = flow { awaitCancellation() }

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
