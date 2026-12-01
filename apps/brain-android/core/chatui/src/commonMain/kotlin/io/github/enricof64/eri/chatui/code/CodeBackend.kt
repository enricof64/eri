// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.CodeCapabilities
import io.github.enricof64.eri.shared.history.CodeCatalog
import io.github.enricof64.eri.shared.history.CodeCliEvents
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeDiff
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeFileList
import io.github.enricof64.eri.shared.history.CodeFinishRequest
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.NewProjectRequest
import io.github.enricof64.eri.shared.history.NewProjectResult
import io.github.enricof64.eri.shared.history.NewProjectSpace
import io.github.enricof64.eri.shared.history.CodeFinishResult
import io.github.enricof64.eri.shared.history.CodeModeResult
import io.github.enricof64.eri.shared.history.CodeFileSource
import io.github.enricof64.eri.shared.history.CodeModelChangeRequest
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodePlanResponse
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.model.ApprovalRequest
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.serialization.json.JsonObject

/**
 * What ERI Code's pages read from the server: the same `/v1/code` calls as Android's `CodeSource`
 * ([io.github.enricof64.eri.shared.net.CodeApi]). A fake in tests and for the iOS screenshots.
 */
interface CodeBackend {
    /** The person's sessions, newest first. */
    suspend fun sessions(): List<CodeSession>

    /** The events of a mirrored `eri` CLI session after [after] (`GET /v1/code/cli/sessions/{id}/events`); read only (SPEC §495). */
    suspend fun cliEvents(id: String, after: Int, limit: Int): CodeCliEvents = CodeCliEvents()

    /** Deletes a mirrored `eri` CLI session on the server. */
    suspend fun deleteCli(id: String) { throw UnsupportedOperationException() }

    /** One session with its live fields. */
    suspend fun session(id: String): CodeSession

    /** The events after [after] without waiting: the history of a session when it opens. */
    suspend fun snapshot(id: String, after: Int): CodeEventsSnapshot

    /**
     * The live stream from [after] (null = a keep-alive). It ends when the server closes it: the caller reconnects from the
     * last seq it saw. `view=1` is sent, so the server shows this session's approvals here instead of pushing them:
     * the caller must cancel it when the page or the app is not in front.
     */
    fun events(id: String, after: Int): Flow<JsonObject?>

    /** Sends a message: `prompt` (a new prompt) or `follow_up` (queued behind the one running); [attachments] = names already uploaded. */
    suspend fun message(id: String, text: String, delivery: String, attachments: List<String> = emptyList())

    /** Stores a phone file in the session's workspace (`.uploads/`); the same name replaces the previous one. */
    suspend fun uploadFile(id: String, name: String, bytes: ByteArray)

    /** The models Code can use (`GET /v1/code/models`); the pickers fold the thinking variants. */
    suspend fun models(): List<CodeModelInfo>

    /** Changes the executor and / or its reasoning option between prompts; the answer is the session as it is now. */
    suspend fun setModel(id: String, model: String?, reasoning: String?): CodeSession

    /** The folders a session can start on (`GET /v1/code/catalog`; an older server has only `/v1/code/projects`, which `CodeApi` falls back to). */
    suspend fun catalog(): CodeCatalog

    /** Starts a session (`POST /v1/code/sessions`); without a task it opens EMPTY and the first message is the task (SPEC §28.5). */
    suspend fun create(body: CodeCreateRequest): CodeSession

    /** The forge connections (`GET /v1/code/connections`): the person's own, or those of work space [spaceId] (SPEC §112). */
    suspend fun connections(spaceId: String?): List<CodeForgeConnection> = emptyList()

    /** «New project» (`POST /v1/code/projects`, SPEC §112): idempotent by the server's key, so a retry never duplicates. */
    suspend fun newProject(body: NewProjectRequest): NewProjectResult = throw UnsupportedOperationException()

    /** The state of a creation (`GET /v1/code/projects/new/{key}`). */
    suspend fun newProjectStatus(key: String): NewProjectResult = throw UnsupportedOperationException()

    /** «Approve» / «Deny» of the creation's approval card (`POST /v1/app/approvals/{id}`); [decision] is `approve` or `deny`. */
    suspend fun decideApproval(approvalId: String, decision: String, nonce: String) { throw UnsupportedOperationException() }

    /** The space a new project lands in by default (`GET /v1/code/projects/space`); null = the server has none. */
    suspend fun projectsSpace(): NewProjectSpace? = null

    /** The person's spaces (personal + work), for the «Where» picker of a new project (SPEC §126). */
    suspend fun spaces(): List<NewProjectSpace> = emptyList()

    /** The changes of the session against its base (unified diff + per-file stats). */
    suspend fun diff(id: String): CodeDiff

    /** One folder of the session's workspace ([path] relative, "" = root): the read-only file browser. */
    suspend fun files(src: CodeFileSource, path: String): CodeFileList

    /** A file's preview bytes (the server caps them: 413 `browse.too_large`, 415 `browse.binary`). */
    suspend fun filePreview(src: CodeFileSource, path: String): ByteArray

    /** Where a draft PR / a new repository can go (`GET /v1/code/capabilities`); an older server: nothing offered. */
    suspend fun capabilities(): CodeCapabilities = CodeCapabilities()

    /** «Keep», «Discard», «Push + draft PR», «Publish» (`POST /v1/code/sessions/{id}/finish`): the PR and the publish answer `approval_pending`. */
    suspend fun finish(id: String, body: CodeFinishRequest): CodeFinishResult = throw UnsupportedOperationException()

    /** Switches the code mode (`POST /v1/code/sessions/{id}/code-mode`); `full_auto` answers `approval_pending` and waits for the phone. */
    suspend fun setCodeMode(id: String, codeMode: String, openspecInit: Boolean?, confirmed: Boolean?): CodeModeResult = throw UnsupportedOperationException()

    /** Reviews the proposed plan: `approve` | `revise` (with feedback) | `reject` (`POST /v1/code/sessions/{id}/plan/review`); the answer carries the new `plan`. */
    suspend fun reviewPlan(id: String, action: String, feedback: String): JsonObject = throw UnsupportedOperationException()

    /** The plan and its Markdown documents (`GET /v1/code/sessions/{id}/plan`): 404 `code.plan_none` = no plan yet. */
    suspend fun plan(id: String): CodePlanResponse = CodePlanResponse()

    /** The session board (SPEC §779); an older backend has none. */
    suspend fun board(id: String): JsonObject = throw UnsupportedOperationException("board")
    suspend fun boardOps(id: String, rev: Int, ops: kotlinx.serialization.json.JsonArray): JsonObject = throw UnsupportedOperationException("board")
    suspend fun boardPreview(id: String, card: String, to: String): JsonObject = throw UnsupportedOperationException("board")
    suspend fun boardExport(id: String, target: String, preview: Boolean, confirmed: Boolean): JsonObject = throw UnsupportedOperationException("board")

    /** «Revoke internet» (`POST /v1/code/sessions/{id}/net-access`, SPEC §138.2): it only takes power away, no approval. */
    suspend fun revokeNet(id: String) { throw UnsupportedOperationException() }

    /** Stops the run in flight. */
    suspend fun abort(id: String)

    /** «Resume»: a stopped or interrupted session goes on. */
    suspend fun resume(id: String)

    /** One phone approval; the nonce is there only for a token allowed to approve (403 otherwise). */
    suspend fun approval(approvalId: String): ApprovalRequest

    /** Approves or denies [key] (a runner request id, or `start`) of the session; [remember] = «approve for the session». */
    suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean)
}

/** The real backend: the active profile of [repository] (per person: the token is the person's own). */
class RepositoryCodeBackend(private val repository: BrainRepository) : CodeBackend {
    override suspend fun sessions(): List<CodeSession> = repository.code().sessions(limit = 100, includeCli = true).results

    override suspend fun cliEvents(id: String, after: Int, limit: Int): CodeCliEvents = repository.code().cliEvents(id, after, limit)

    override suspend fun deleteCli(id: String) { repository.code().deleteCli(id) }

    override suspend fun session(id: String): CodeSession = repository.code().session(id)

    override suspend fun snapshot(id: String, after: Int): CodeEventsSnapshot = repository.code().eventsSnapshot(id, after)

    override fun events(id: String, after: Int): Flow<JsonObject?> = flow { emitAll(repository.code().events(id, after)) }

    override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) {
        repository.code().message(id, text, delivery, attachments)
    }

    override suspend fun uploadFile(id: String, name: String, bytes: ByteArray) { repository.code().uploadFile(id, name, bytes) }

    override suspend fun models(): List<CodeModelInfo> = repository.code().models().results

    override suspend fun setModel(id: String, model: String?, reasoning: String?): CodeSession =
        repository.code().setModel(id, CodeModelChangeRequest(model = model, reasoning = reasoning))

    override suspend fun catalog(): CodeCatalog = repository.code().catalog()

    override suspend fun create(body: CodeCreateRequest): CodeSession = repository.code().create(body)

    override suspend fun connections(spaceId: String?): List<CodeForgeConnection> = repository.code().connections(spaceId)

    override suspend fun newProject(body: NewProjectRequest): NewProjectResult = repository.code().newProject(body)

    override suspend fun newProjectStatus(key: String): NewProjectResult = repository.code().newProjectStatus(key)

    override suspend fun decideApproval(approvalId: String, decision: String, nonce: String) {
        repository.code().decideApproval(approvalId, decision, nonce)
    }

    override suspend fun projectsSpace(): NewProjectSpace? = repository.code().projectsSpace()

    override suspend fun spaces(): List<NewProjectSpace> =
        repository.spacesApi().list().spaces.map { NewProjectSpace(id = it.id, kind = it.kind, name = it.name) }

    override suspend fun diff(id: String): CodeDiff = repository.code().diff(id)

    override suspend fun files(src: CodeFileSource, path: String): CodeFileList = repository.code().files(src, path)

    override suspend fun filePreview(src: CodeFileSource, path: String): ByteArray = repository.code().filePreview(src, path)

    override suspend fun capabilities(): CodeCapabilities = repository.code().capabilities()

    override suspend fun finish(id: String, body: CodeFinishRequest): CodeFinishResult = repository.code().finish(id, body)

    override suspend fun setCodeMode(id: String, codeMode: String, openspecInit: Boolean?, confirmed: Boolean?): CodeModeResult =
        repository.code().setCodeMode(id, codeMode, planTasks = null, openspecInit = openspecInit, confirmed = confirmed)

    override suspend fun reviewPlan(id: String, action: String, feedback: String): JsonObject = repository.code().reviewPlan(id, action, feedback)

    override suspend fun plan(id: String): CodePlanResponse = repository.code().plan(id)
    override suspend fun board(id: String): JsonObject = repository.code().board(id)
    override suspend fun boardOps(id: String, rev: Int, ops: kotlinx.serialization.json.JsonArray): JsonObject = repository.code().boardOps(id, rev, ops)
    override suspend fun boardPreview(id: String, card: String, to: String): JsonObject = repository.code().boardPreview(id, card, to)
    override suspend fun boardExport(id: String, target: String, preview: Boolean, confirmed: Boolean): JsonObject = repository.code().boardExport(id, target, preview, confirmed)

    override suspend fun revokeNet(id: String) { repository.code().revokeNet(id) }

    override suspend fun abort(id: String) { repository.code().abort(id) }

    override suspend fun resume(id: String) { repository.code().resume(id) }

    override suspend fun approval(approvalId: String): ApprovalRequest = repository.code().approval(approvalId)

    override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) {
        repository.code().decide(id, key, decision, nonce, remember)
    }
}
