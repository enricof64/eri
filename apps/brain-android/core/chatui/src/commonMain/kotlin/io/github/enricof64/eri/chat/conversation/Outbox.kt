// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.AskAnswer
import kotlinx.serialization.Serializable

/**
 * A message the user sent that the server has not stored yet (SPEC §16.8.1).
 *
 * Field report 2026-10-14: a message sent while brain-assist was being
 * recreated by a deploy never ran; back in the app, the conversation was
 * reloaded from the server and the message was gone. The server stores the
 * question only together with its answer, so the phone keeps it here — on
 * disk, it survives the process being killed in the background — until the
 * conversation shows it, and sends it again (same `turn_id`: the server never
 * answers it twice) when it does not.
 */
@Serializable
data class OutboxEntry(
    val turnId: String,
    val conversationId: String,
    val text: String,
    val parentId: String? = null,
    val model: String? = null,
    val askAnswer: AskAnswer? = null,
    val mode: String? = null,
    val thinking: Boolean? = null,
    val reasoningLevel: String? = null,
    /** Attachments went with it. They are not kept: such a message is never re-sent by itself. */
    val hadFiles: Boolean = false,
    val sentAtMs: Long = 0,
    /** Times it was sent (the first send included). */
    val attempts: Int = 1,
    /** SPEC §350: the message this turn answers; sent again with it. */
    val replyTo: String? = null,
    /** SPEC §712: the image model of an image-mode message; sent again with it. */
    val imageModel: String? = null,
)

/** Where the entries live: SharedPreferences in the app ([io.github.enricof64.eri.chat.data.PrefsOutboxStore]). */
interface OutboxStore {
    fun load(): List<OutboxEntry>
    fun save(entries: List<OutboxEntry>)
}

/** Process-only store (tests, previews). */
class MemoryOutboxStore : OutboxStore {
    private var entries: List<OutboxEntry> = emptyList()
    override fun load(): List<OutboxEntry> = entries
    override fun save(entries: List<OutboxEntry>) { this.entries = entries }
}

/** What to do with a pending message once its conversation has been reloaded from the server. */
enum class OutboxAction {
    /** The server has it: forget it. */
    DELIVERED,
    /** The server never got it (or lost it in a restart): send it again, same turn id. */
    RESEND,
    /** Too old, sent too often, or it had attachments: give it back to the user in the composer. */
    RESTORE,
}

object Outbox {
    /** A message older than this is not sent again by itself: the user may no longer mean it. */
    const val RESEND_WINDOW_MS = 10 * 60 * 1000L
    /** Sends in total (the first one included) before the message is handed back instead. */
    const val MAX_ATTEMPTS = 3
    /** Kept at most this long on the device, whatever happens. */
    const val MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000L
    private const val RECENT_USER_MESSAGES = 6

    /**
     * Whether the reloaded [messages] contain the question. The server stores
     * exactly the text sent (a question-card answer is rewritten by the server
     * into the same text the app sends); a turn with files gets a line naming
     * them first, so the text may come last.
     */
    fun stored(entry: OutboxEntry, messages: List<UiMessage>): Boolean {
        val text = entry.text.trim()
        if (text.isEmpty()) return true               // files only: nothing to recognise it by
        return messages.filter { it.role == Role.USER && !it.local }
            .takeLast(RECENT_USER_MESSAGES)
            .any { m -> m.text.trim().let { it == text || it.endsWith("\n$text") } }
    }

    fun decide(entry: OutboxEntry, messages: List<UiMessage>, nowMs: Long): OutboxAction = when {
        stored(entry, messages) -> OutboxAction.DELIVERED
        !entry.hadFiles && entry.attempts < MAX_ATTEMPTS && nowMs - entry.sentAtMs in 0..RESEND_WINDOW_MS ->
            OutboxAction.RESEND
        else -> OutboxAction.RESTORE
    }

    /** [entry] replaces the one of the same turn; entries older than [MAX_AGE_MS] are dropped. */
    fun put(entries: List<OutboxEntry>, entry: OutboxEntry, nowMs: Long): List<OutboxEntry> =
        entries.filter { it.turnId != entry.turnId && nowMs - it.sentAtMs < MAX_AGE_MS } + entry

    /** The newest pending message of [conversationId]. */
    fun of(entries: List<OutboxEntry>, conversationId: String): OutboxEntry? =
        entries.filter { it.conversationId == conversationId }.maxByOrNull { it.sentAtMs }
}
