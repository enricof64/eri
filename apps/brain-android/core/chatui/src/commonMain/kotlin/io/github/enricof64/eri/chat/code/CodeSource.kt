// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.code

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.CodeAdvisor
import io.github.enricof64.eri.shared.history.CodeModelChangeRequest
import io.github.enricof64.eri.shared.history.CodeCapabilities
import io.github.enricof64.eri.shared.history.CodeCatalog
import io.github.enricof64.eri.shared.history.CodeCli
import io.github.enricof64.eri.shared.history.CodeCatalogAll
import io.github.enricof64.eri.shared.history.CodeForgeConnection
import io.github.enricof64.eri.shared.history.CodePushTarget
import io.github.enricof64.eri.shared.history.CodeCheckResult
import io.github.enricof64.eri.shared.history.CodeCreateRequest
import io.github.enricof64.eri.shared.history.CodeDiff
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeFinishRequest
import io.github.enricof64.eri.shared.history.CodeFinishResult
import io.github.enricof64.eri.shared.history.CodeForkCleanup
import io.github.enricof64.eri.shared.history.CodeForkList
import io.github.enricof64.eri.shared.history.CodeModeResult
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.CodePlan
import io.github.enricof64.eri.shared.history.CodePlanDocs
import io.github.enricof64.eri.shared.history.CodePlanResponse
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.CodeProject
import io.github.enricof64.eri.shared.history.CodeProjectList
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeSpaceProject
import io.github.enricof64.eri.shared.history.CodeUnifiedProject
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.shared.history.NewProjectRequest
import io.github.enricof64.eri.shared.history.NewProjectResult
import io.github.enricof64.eri.shared.history.NewProjectForm
import io.github.enricof64.eri.shared.history.NewProjectFormLogic
import io.github.enricof64.eri.shared.history.NewProjectPhase
import io.github.enricof64.eri.shared.history.NewProjectSpace
import io.github.enricof64.eri.shared.history.NewProjectUi
import io.github.enricof64.eri.shared.net.NewProjectRunner
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** What the Code screens need from the server (SPEC §25); a fake in tests. */
interface CodeSource {
    suspend fun sessions(): List<CodeSession>
    suspend fun session(id: String): CodeSession
    /** SPEC §495: the events of a mirrored `eri` CLI session after [after] (read only). */
    suspend fun cliEvents(id: String, after: Int, limit: Int): io.github.enricof64.eri.shared.history.CodeCliEvents =
        io.github.enricof64.eri.shared.history.CodeCliEvents()
    /** SPEC §495: deletes a mirrored `eri` CLI session on the server. */
    suspend fun deleteCli(id: String) { throw UnsupportedOperationException() }
    /** SPEC §771: driving a QuERI session. An older server (or a fake) offers nothing: `enabled = false`. */
    suspend fun remoteConfig(): io.github.enricof64.eri.shared.history.RemoteConfig = io.github.enricof64.eri.shared.history.RemoteConfig()
    suspend fun remoteMachines(): List<io.github.enricof64.eri.shared.history.RemoteMachine> = emptyList()
    suspend fun remoteRequests(machineId: String): List<io.github.enricof64.eri.shared.history.RemoteRequest> = emptyList()
    suspend fun remoteMessage(machineId: String, body: JsonObject): io.github.enricof64.eri.shared.history.RemoteSent = throw UnsupportedOperationException()
    suspend fun remoteRevoke(machineId: String) { throw UnsupportedOperationException() }
    /** The live stream of a mirrored session (events, state, requests, acks); ends when the server closes it. */
    fun cliStream(id: String, after: Int): Flow<io.github.enricof64.eri.shared.history.RemoteFrame?> = kotlinx.coroutines.flow.emptyFlow()
    /** SPEC §779: the session board (default: the server has none). */
    suspend fun board(id: String): JsonObject = throw UnsupportedOperationException("board")
    suspend fun boardOps(id: String, rev: Int, ops: kotlinx.serialization.json.JsonArray): JsonObject = throw UnsupportedOperationException("board")
    suspend fun boardPreview(id: String, card: String, to: String): JsonObject = throw UnsupportedOperationException("board")
    suspend fun boardExport(id: String, target: String, preview: Boolean, confirmed: Boolean): JsonObject = throw UnsupportedOperationException("board")
    suspend fun projects(): CodeProjectList
    /** The picker (SPEC §28.1): projects with forge badges + connections; default = the plain folders. */
    suspend fun catalog(): CodeCatalog = CodeCatalog(projects = projects().results)
    /** The unified catalog (SPEC §28.2): personal space only, ERI Code owner only; default = null (older server). */
    suspend fun catalogAll(): CodeCatalogAll? = null
    /** SPEC §147: how ERI Code opens a project («Manda a ERI Code»); null = none / older server. */
    suspend fun checkout(projectId: String): io.github.enricof64.eri.shared.history.CodeCheckout? = null
    suspend fun models(): CodeModelList
    /** SPEC §73.3: the person's pinned cloud models: the SAME list as ERI Chat's picker (`pinned_models` of the chat preferences). */
    suspend fun pinnedModels(): List<String>? = null
    /** Saves the pins, in order; the server's answer comes back. */
    suspend fun setPinnedModels(ids: List<String>): List<String>? = ids
    suspend fun capabilities(): CodeCapabilities
    suspend fun create(body: CodeCreateRequest): CodeSession
    suspend fun snapshot(id: String, after: Int): CodeEventsSnapshot
    fun events(id: String, after: Int): Flow<JsonObject?>
    suspend fun message(id: String, text: String, delivery: String, attachments: List<String> = emptyList())
    /** SPEC §25.18: store a phone file in the session's workspace (`.uploads/`). */
    suspend fun uploadFile(id: String, name: String, bytes: ByteArray): JsonObject
    /** SPEC §25.18: the bytes of an uploaded file (the images in the chat). */
    suspend fun fileBytes(id: String, name: String): ByteArray
    /** SPEC §137: a file the agent shared, streamed into [sink]; the bytes written. */
    suspend fun downloadShared(id: String, fileId: String, sink: suspend (ByteArray, Int) -> Unit): Long =
        throw UnsupportedOperationException()
    /** SPEC §147: one folder of the session's workspace, read-only. */
    suspend fun files(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String):
        io.github.enricof64.eri.shared.history.CodeFileList = throw UnsupportedOperationException()
    suspend fun filePreview(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String): ByteArray =
        throw UnsupportedOperationException()
    suspend fun downloadFile(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String,
                             sink: suspend (ByteArray, Int) -> Unit): Long = throw UnsupportedOperationException()
    suspend fun resume(id: String)
    suspend fun abort(id: String)
    /** «Compatta ora»: the agent condenses its context (the result arrives on the event stream). */
    suspend fun compact(id: String)
    /**
     * `!<command>` (SPEC §27.10): the owner's bypass — brain-assist's already-deployed
     * `POST .../direct-exec`, same execution path as `host_exec`, minus the phone-approval
     * wait. The answer is `{output}` or `{error}` (hostops' own shape), never a chat turn.
     */
    suspend fun directExec(id: String, command: String): JsonObject = throw UnsupportedOperationException()
    suspend fun diff(id: String): CodeDiff
    suspend fun check(id: String): CodeCheckResult
    suspend fun finish(id: String, body: CodeFinishRequest): CodeFinishResult
    suspend fun delete(id: String)
    suspend fun approval(approvalId: String): ApprovalRequest
    suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean = false)
    suspend fun merge(sessionId: String): JsonObject = throw UnsupportedOperationException()
    suspend fun extend(sessionId: String): JsonObject = throw UnsupportedOperationException()
    /** The plan and its documents (SPEC §25.16). */
    suspend fun plan(id: String): CodePlanResponse
    /** `approve` | `revise` | `reject`; the server's answer (`plan`, `started`). */
    suspend fun reviewPlan(id: String, action: String, feedback: String): JsonObject
    /**
     * Ticket #42: the unified code mode, at any time from the composer chip (the one switch).
     * `full_auto` answers `{status: "approval_pending", approval_id}` instead of switching at once.
     */
    suspend fun setCodeMode(id: String, codeMode: String, planTasks: Boolean?, openspecInit: Boolean?, confirmed: Boolean?): CodeModeResult
    /** Work sessions (SPEC §55.3): `project` | `private`; its author or a space owner/admin. */
    suspend fun setVisibility(id: String, visibility: String): CodeSession = throw UnsupportedOperationException()
    /** SPEC §125: `POST /v1/code/sessions/{id}/model`, between prompts. */
    suspend fun setModel(id: String, body: CodeModelChangeRequest): CodeSession = throw UnsupportedOperationException()
    /** SPEC §193: `POST /v1/code/sessions/{id}/advisor`. */
    suspend fun setAdvisor(id: String, enabled: Boolean, model: String?): CodeAdvisor = throw UnsupportedOperationException()
    /** Request or revoke server access (SPEC §27.9). */
    suspend fun hostAccess(id: String, enable: Boolean, reason: String = ""): JsonObject = throw UnsupportedOperationException()
    /** «Revoca internet» (SPEC §138.2). */
    suspend fun revokeNet(id: String): JsonObject = throw UnsupportedOperationException()
    /** SPEC §86: the local forks of a main project folder. */
    suspend fun forks(project: String, fresh: Boolean = false): CodeForkList = CodeForkList()
    /** SPEC §86: remove the merged, clean forks ([paths] empty = all of them). */
    suspend fun cleanForks(project: String, paths: List<String>): CodeForkCleanup = CodeForkCleanup()
    /** SPEC §112: create a new project (scratch, fork, or local). */
    suspend fun newProject(body: NewProjectRequest): NewProjectResult = throw UnsupportedOperationException()
    /** SPEC §112: where a creation stands. */
    suspend fun newProjectStatus(key: String): NewProjectResult = throw UnsupportedOperationException()
    /** SPEC §112: the forge connections (personal, or of work space [spaceId]). */
    suspend fun connections(spaceId: String?): List<CodeForgeConnection> = emptyList()
    /** «Approva» / «Nega» on an approval card (`/v1/app/approvals/{id}`). */
    suspend fun decideApproval(approvalId: String, decision: String, nonce: String) { throw UnsupportedOperationException() }
    /** SPEC §126: the personal context's default space for «Nuovo progetto»; null = older server (personal). */
    suspend fun projectsSpace(): NewProjectSpace? = null
    /** SPEC §126: the person's spaces (personal + work), for the «Dove» picker; empty = no picker. */
    suspend fun spaces(): List<NewProjectSpace> = emptyList()
    /** `web_base` of `GET /v1/integrations`: turns a dashboard path into an https link; null = none. */
    suspend fun webBase(): String? = null
}

/** The real one: the API of the ACTIVE profile. */
class ApiCodeSource(
    private val repository: BrainRepository,
    private val sections: suspend () -> SectionsApi? = { null },
) : CodeSource {
    private suspend fun api() = repository.code()
    override suspend fun sessions() = api().sessions(includeCli = true).results
    override suspend fun cliEvents(id: String, after: Int, limit: Int) = api().cliEvents(id, after, limit)
    override suspend fun deleteCli(id: String) { api().deleteCli(id) }
    override suspend fun remoteConfig() = api().remoteConfig()
    override suspend fun remoteMachines() = api().remoteMachines()
    override suspend fun remoteRequests(machineId: String) = api().remoteRequests(machineId)
    override suspend fun remoteMessage(machineId: String, body: JsonObject) = api().remoteMessage(machineId, body)
    override suspend fun remoteRevoke(machineId: String) { api().remoteRevoke(machineId) }
    override fun cliStream(id: String, after: Int): Flow<io.github.enricof64.eri.shared.history.RemoteFrame?> =
        flow { emitAll(api().cliStream(id, after)) }
    override suspend fun session(id: String) = api().session(id)
    override suspend fun projects() = api().projects()
    override suspend fun catalog() = api().catalog()
    override suspend fun catalogAll() = api().catalogAll()
    override suspend fun checkout(projectId: String) = api().checkout(projectId)
    override suspend fun models() = api().models()
    override suspend fun pinnedModels() = repository.history().chatPrefs().pinnedModels
    override suspend fun setPinnedModels(ids: List<String>): List<String>? {
        val history = repository.history()
        // the PUT always carries «show thinking»: send the person's own value, change only the pins (as ERI Chat's picker does)
        val showThinking = history.chatPrefs().showThinking
        return history.setChatPrefs(io.github.enricof64.eri.shared.history.ChatPrefs(showThinking, pinnedModels = ids)).pinnedModels
    }
    override suspend fun capabilities() = api().capabilities()
    override suspend fun create(body: CodeCreateRequest) = api().create(body)
    override suspend fun snapshot(id: String, after: Int) = api().eventsSnapshot(id, after)
    override fun events(id: String, after: Int): Flow<JsonObject?> = flow { emitAll(api().events(id, after)) }
    override suspend fun message(id: String, text: String, delivery: String, attachments: List<String>) {
        api().message(id, text, delivery, attachments)
    }

    override suspend fun uploadFile(id: String, name: String, bytes: ByteArray): JsonObject =
        api().uploadFile(id, name, bytes)

    override suspend fun fileBytes(id: String, name: String): ByteArray = api().fileBytes(id, name)
    override suspend fun downloadShared(id: String, fileId: String, sink: suspend (ByteArray, Int) -> Unit): Long =
        api().downloadShared(id, fileId, sink)
    override suspend fun files(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String) = api().files(src, path)
    override suspend fun filePreview(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String) = api().filePreview(src, path)
    override suspend fun downloadFile(src: io.github.enricof64.eri.shared.history.CodeFileSource, path: String,
                                      sink: suspend (ByteArray, Int) -> Unit) = api().downloadFile(src, path, sink)
    override suspend fun resume(id: String) { api().resume(id) }
    override suspend fun abort(id: String) { api().abort(id) }
    override suspend fun compact(id: String) { api().compact(id) }
    override suspend fun directExec(id: String, command: String): JsonObject = api().directExec(id, command)
    override suspend fun diff(id: String) = api().diff(id)
    override suspend fun check(id: String) = api().check(id)
    override suspend fun finish(id: String, body: CodeFinishRequest) = api().finish(id, body)
    override suspend fun delete(id: String) = api().delete(id)
    override suspend fun approval(approvalId: String) = api().approval(approvalId)
    override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) { api().decide(id, key, decision, nonce, remember) }
    override suspend fun merge(sessionId: String) = api().merge(sessionId)
    override suspend fun extend(sessionId: String) = api().extend(sessionId)
    override suspend fun plan(id: String) = api().plan(id)
    override suspend fun board(id: String) = api().board(id)
    override suspend fun boardOps(id: String, rev: Int, ops: kotlinx.serialization.json.JsonArray) = api().boardOps(id, rev, ops)
    override suspend fun boardPreview(id: String, card: String, to: String) = api().boardPreview(id, card, to)
    override suspend fun boardExport(id: String, target: String, preview: Boolean, confirmed: Boolean) = api().boardExport(id, target, preview, confirmed)
    override suspend fun reviewPlan(id: String, action: String, feedback: String) = api().reviewPlan(id, action, feedback)
    override suspend fun setCodeMode(id: String, codeMode: String, planTasks: Boolean?, openspecInit: Boolean?, confirmed: Boolean?) =
        api().setCodeMode(id, codeMode, planTasks, openspecInit, confirmed)
    override suspend fun setVisibility(id: String, visibility: String) = repository.spacesApi().setSessionVisibility(id, visibility)
    override suspend fun setModel(id: String, body: CodeModelChangeRequest) = api().setModel(id, body)
    override suspend fun setAdvisor(id: String, enabled: Boolean, model: String?) = api().setAdvisor(id, enabled, model)
    override suspend fun hostAccess(id: String, enable: Boolean, reason: String) = api().hostAccess(id, enable, reason)
    override suspend fun revokeNet(id: String) = api().revokeNet(id)
    override suspend fun forks(project: String, fresh: Boolean) = api().forks(project, fresh)
    override suspend fun cleanForks(project: String, paths: List<String>) = api().cleanForks(project, paths)
    override suspend fun newProject(body: NewProjectRequest) = api().newProject(body)
    override suspend fun newProjectStatus(key: String) = api().newProjectStatus(key)
    override suspend fun connections(spaceId: String?) = api().connections(spaceId)
    override suspend fun decideApproval(approvalId: String, decision: String, nonce: String) {
        api().decideApproval(approvalId, decision, nonce)
    }
    override suspend fun projectsSpace() = api().projectsSpace()
    override suspend fun spaces(): List<NewProjectSpace> =
        repository.spacesApi().list().spaces.map { NewProjectSpace(id = it.id, kind = it.kind, name = it.name) }
    override suspend fun webBase(): String? = sections()?.integrations()?.webBase
}
