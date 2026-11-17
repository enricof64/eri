package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.CodeEventsSnapshot
import io.github.enricof64.eri.shared.history.CodeSession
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
}

/** The real backend: the active profile of [repository] (per person: the token is the person's own). */
class RepositoryCodeBackend(private val repository: BrainRepository) : CodeBackend {
    override suspend fun sessions(): List<CodeSession> = repository.code().sessions(limit = 100).results

    override suspend fun session(id: String): CodeSession = repository.code().session(id)

    override suspend fun snapshot(id: String, after: Int): CodeEventsSnapshot = repository.code().eventsSnapshot(id, after)

    override fun events(id: String, after: Int): Flow<JsonObject?> = flow { emitAll(repository.code().events(id, after)) }
}
