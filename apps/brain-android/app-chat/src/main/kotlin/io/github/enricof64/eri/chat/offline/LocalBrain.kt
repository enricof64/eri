package io.github.enricof64.eri.chat.offline

import io.github.enricof64.eri.shared.localbrain.CacheSearchRequest
import io.github.enricof64.eri.shared.localbrain.CacheSnippet
import io.github.enricof64.eri.shared.localbrain.LocalBrainError
import io.github.enricof64.eri.shared.localbrain.LocalBrainStatus
import io.github.enricof64.eri.shared.localbrain.LocalGenerateDone
import io.github.enricof64.eri.shared.localbrain.LocalGenerateRequest
import kotlinx.coroutines.flow.Flow

/** Whether the borrowed local brain (Second Brain's model + brain cache) can answer. */
sealed interface LocalAvailability {
    data class Ready(val status: LocalBrainStatus) : LocalAvailability
    /** Second Brain is not installed (or signed with another key, or too old to lend its model). */
    data object NotInstalled : LocalAvailability
    /** Second Brain is there but its local model is not downloaded (or is switched off). */
    data object NoModel : LocalAvailability
}

sealed interface LocalGenEvent {
    data class Text(val piece: String) : LocalGenEvent
    data class Done(val done: LocalGenerateDone) : LocalGenEvent
    data class Failed(val error: LocalBrainError) : LocalGenEvent
}

/**
 * The local brain as ERI Chat sees it (SPEC §16.9). The real one talks to
 * Second Brain's `LocalBrainService` ([MessengerLocalBrain]); tests use a fake.
 */
interface LocalBrain {
    suspend fun availability(): LocalAvailability
    suspend fun search(request: CacheSearchRequest): List<CacheSnippet>
    /** Streams the answer; cancelling the collection cancels the generation on the provider. */
    fun generate(request: LocalGenerateRequest): Flow<LocalGenEvent>

    /**
     * Dictation offline: Second Brain's on-device speech-to-text. PCM16 mono
     * 16 kHz in, text out; null = not available here (Second Brain missing or
     * too old, or its offline voice pack not installed). Throws if it failed.
     */
    suspend fun transcribe(pcm: ShortArray, lang: String?): String? = null
}

/** Where a turn goes. */
enum class ChatRoute {
    SERVER,
    /** The phone's model, with the brain cache. */
    LOCAL,
    /** Offline and nothing local to answer with: say how to get it. */
    LOCAL_NOT_INSTALLED,
    LOCAL_NO_MODEL,
}

/**
 * The routing rule of ERI Chat: the server whenever [io.github.enricof64.eri.shared.net.ServerReachability]
 * says it is reachable (the same rule as Second Brain's Assist), else the
 * borrowed local brain if it can answer. Never both: an offline turn is not
 * re-run on the server, it is only stored there later.
 */
object OfflineRouter {
    fun decide(serverReachable: Boolean, local: LocalAvailability?): ChatRoute = when {
        serverReachable -> ChatRoute.SERVER
        local is LocalAvailability.Ready -> ChatRoute.LOCAL
        local is LocalAvailability.NoModel -> ChatRoute.LOCAL_NO_MODEL
        else -> ChatRoute.LOCAL_NOT_INSTALLED
    }
}
