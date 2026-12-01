// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.chat.code.CodeSource
import io.github.enricof64.eri.shared.history.CodeCapabilities
import io.github.enricof64.eri.shared.history.CodeCatalog
import io.github.enricof64.eri.shared.history.CodeCheckResult
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeDiff
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeFileList
import io.github.enricof64.eri.shared.history.CodeFileSource
import io.github.enricof64.eri.shared.history.CodeFinishRequest
import io.github.enricof64.eri.shared.history.CodeFinishResult
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.CodeModeResult
import io.github.enricof64.eri.shared.history.CodeModelChangeRequest
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.CodePlanResponse
import io.github.enricof64.eri.shared.history.CodeProjectList
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.history.NewProjectRequest
import io.github.enricof64.eri.shared.history.NewProjectResult
import kotlinx.coroutines.flow.Flow
import kotlinx.serialization.json.JsonObject

/**
 * A [CodeSource] (what Android's `CodeViewModel` needs) over a [CodeBackend] (what the iOS Code area uses today), for the
 * development fixture and the fakes of the tests; the real app uses `ApiCodeSource(repository)`. What a backend does not
 * offer (the direct `!` commands, forks, the advisor, merge and extend, deleting a session, the shared files) throws or
 * answers empty like the interface's own defaults.
 */
class BackendCodeSource(private val backend: CodeBackend) : CodeSource {
    override suspend fun sessions(): List<CodeSession> = backend.sessions()
    override suspend fun session(id: String): CodeSession = backend.session(id)
    override suspend fun cliEvents(id: String, after: Int, limit: Int) = backend.cliEvents(id, after, limit)
    override suspend fun deleteCli(id: String) = backend.deleteCli(id)
    override suspend fun projects(): CodeProjectList = CodeProjectList(results = backend.catalog().projects)
    override suspend fun catalog(): CodeCatalog = backend.catalog()
    override suspend fun models(): CodeModelList = CodeModelList(results = backend.models())
    override suspend fun capabilities(): CodeCapabilities = backend.capabilities()
    override suspend fun create(body: CodeCreateRequest): CodeSession = backend.create(body)
    override suspend fun snapshot(id: String, after: Int): CodeEventsSnapshot = backend.snapshot(id, after)
    override fun events(id: String, after: Int): Flow<JsonObject?> = backend.events(id, after)
    override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) = backend.message(id, text, delivery, attachments)
    override suspend fun uploadFile(id: String, name: String, bytes: ByteArray): JsonObject { backend.uploadFile(id, name, bytes); return JsonObject(emptyMap()) }
    override suspend fun fileBytes(id: String, name: String): ByteArray = throw UnsupportedOperationException("file bytes")
    override suspend fun files(src: CodeFileSource, path: String): CodeFileList = backend.files(src, path)
    override suspend fun filePreview(src: CodeFileSource, path: String): ByteArray = backend.filePreview(src, path)
    override suspend fun resume(id: String) = backend.resume(id)
    override suspend fun abort(id: String) = backend.abort(id)
    override suspend fun compact(id: String): Unit = throw UnsupportedOperationException("compact")
    override suspend fun diff(id: String): CodeDiff = backend.diff(id)
    override suspend fun check(id: String): CodeCheckResult = throw UnsupportedOperationException("check")
    override suspend fun finish(id: String, body: CodeFinishRequest): CodeFinishResult = backend.finish(id, body)
    override suspend fun delete(id: String): Unit = throw UnsupportedOperationException("delete")
    override suspend fun approval(approvalId: String): ApprovalRequest = backend.approval(approvalId)
    override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) = backend.decide(id, key, decision, nonce, remember)
    override suspend fun plan(id: String): CodePlanResponse = backend.plan(id)
    override suspend fun board(id: String): JsonObject = backend.board(id)
    override suspend fun boardOps(id: String, rev: Int, ops: kotlinx.serialization.json.JsonArray): JsonObject = backend.boardOps(id, rev, ops)
    override suspend fun boardPreview(id: String, card: String, to: String): JsonObject = backend.boardPreview(id, card, to)
    override suspend fun boardExport(id: String, target: String, preview: Boolean, confirmed: Boolean): JsonObject = backend.boardExport(id, target, preview, confirmed)
    override suspend fun reviewPlan(id: String, action: String, feedback: String): JsonObject = backend.reviewPlan(id, action, feedback)
    override suspend fun setCodeMode(id: String, codeMode: String, planTasks: Boolean?, openspecInit: Boolean?, confirmed: Boolean?): CodeModeResult =
        backend.setCodeMode(id, codeMode, openspecInit, confirmed)
    override suspend fun setModel(id: String, body: CodeModelChangeRequest): CodeSession = backend.setModel(id, body.model, body.reasoning)
    override suspend fun revokeNet(id: String): JsonObject { backend.revokeNet(id); return JsonObject(emptyMap()) }
    override suspend fun newProject(body: NewProjectRequest): NewProjectResult = backend.newProject(body)
    override suspend fun newProjectStatus(key: String): NewProjectResult = backend.newProjectStatus(key)
    override suspend fun connections(spaceId: String?): List<CodeForgeConnection> = backend.connections(spaceId)
    override suspend fun decideApproval(approvalId: String, decision: String, nonce: String) = backend.decideApproval(approvalId, decision, nonce)
    override suspend fun projectsSpace() = backend.projectsSpace()
    override suspend fun spaces() = backend.spaces()
}
