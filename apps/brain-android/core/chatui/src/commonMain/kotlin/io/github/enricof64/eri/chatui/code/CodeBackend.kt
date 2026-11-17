package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeModelChangeRequest
import io.github.enricof64.eri.shared.history.CodeModelInfo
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
    override suspend fun sessions(): List<CodeSession> = repository.code().sessions(limit = 100).results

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

    override suspend fun abort(id: String) { repository.code().abort(id) }

    override suspend fun resume(id: String) { repository.code().resume(id) }

    override suspend fun approval(approvalId: String): ApprovalRequest = repository.code().approval(approvalId)

    override suspend fun decide(id: String, key: String, decision: String, nonce: String, remember: Boolean) {
        repository.code().decide(id, key, decision, nonce, remember)
    }
}
