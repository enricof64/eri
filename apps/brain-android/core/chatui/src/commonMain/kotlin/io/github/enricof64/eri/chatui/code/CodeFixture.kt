package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus

/** Invented sessions for the iOS app's `-eriDevFixture` run and for tests: no real project, branch or person. */
class FixtureCodeBackend : CodeBackend {
    private fun now(): Double = kotlin.time.Clock.System.now().epochSeconds.toDouble()

    private val all = listOf(
        CodeSession(id = "fx-code-1", title = "Add a retry to the sync client", path = "acme-sync", branch = "eri/retry-sync", mode = "worktree",
            status = CodeStatus.RUNNING, updated = now() - 90, model = "qwen-27b", lastText = "Reading the client and its tests."),
        CodeSession(id = "fx-code-2", title = "Fix the date picker on small screens", path = "acme-app", branch = "eri/date-picker", mode = "worktree",
            status = CodeStatus.WAITING_APPROVAL, updated = now() - 1200, spaceId = "ws_fixture", lastText = "I want to run the test suite."),
        CodeSession(id = "fx-code-3", title = "Document the export format", path = "acme-docs", branch = "eri/export-docs", mode = "worktree",
            status = CodeStatus.FINISHED, updated = now() - 90_000, prUrl = "https://example.invalid/pr/12", lastText = "Done: the format is documented."),
        CodeSession(id = "fx-code-4", title = "Speed up the nightly job", path = "acme-jobs", branch = "eri/nightly", mode = "direct",
            status = CodeStatus.ERROR, updated = now() - 400_000),
    )

    override suspend fun sessions(): List<CodeSession> = all
    override suspend fun session(id: String): CodeSession = all.first { it.id == id }
}
