package io.github.enricof64.eri.chatui.code

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.CodeSession

/**
 * What ERI Code's pages read from the server: the same `/v1/code` calls as Android's `CodeSource`
 * ([io.github.enricof64.eri.shared.net.CodeApi]). A fake in tests and for the iOS screenshots.
 */
interface CodeBackend {
    /** The person's sessions, newest first. */
    suspend fun sessions(): List<CodeSession>

    /** One session with its live fields. */
    suspend fun session(id: String): CodeSession
}

/** The real backend: the active profile of [repository] (per person: the token is the person's own). */
class RepositoryCodeBackend(private val repository: BrainRepository) : CodeBackend {
    override suspend fun sessions(): List<CodeSession> = repository.code().sessions(limit = 100).results

    override suspend fun session(id: String): CodeSession = repository.code().session(id)
}
