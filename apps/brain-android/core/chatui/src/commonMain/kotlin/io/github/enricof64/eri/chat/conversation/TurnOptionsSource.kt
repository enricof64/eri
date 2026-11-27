package io.github.enricof64.eri.chat.conversation

/** What one turn carries when the host's composer owns the choices (see `ConversationViewModel.turnOptions`). */
data class HostTurn(
    val model: String? = null,
    val thinking: Boolean? = null,
    val reasoningLevel: String? = null,
    /** The next message is a deep research. */
    val deepResearch: Boolean = false,
)

/** The host's composer, as the view model reads it at each send. */
interface TurnOptionsSource {
    /** The choices the next turn carries. */
    fun current(): HostTurn

    /** A message was sent (or queued): the composer clears what lasts one message (Deep Search). */
    fun sent()
}
