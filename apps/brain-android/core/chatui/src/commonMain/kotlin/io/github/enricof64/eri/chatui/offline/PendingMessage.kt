// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.offline

import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json

/**
 * Where a message that has not been confirmed by the server stands (SPEC §392).
 *
 * Nothing here ever expires: a message leaves the queue only when the server has it, or when the person cancels it.
 */
@Serializable
enum class PendingState {
    /** Sent through the open chat right now (the normal path); kept on disk only so a killed app can check it afterwards. */
    LIVE,
    /** Never reached the server (no connection when it was written): sent as soon as the server answers again. */
    QUEUED,
    /** The queue is sending it at this moment. */
    SENDING,
    /** May or may not have reached the server (the connection broke while sending, or the app was closed): looked up first, sent only if missing. */
    VERIFY,
    /** The server refused it, or it keeps failing for a reason waiting does not fix: the person chooses Retry or Cancel. */
    FAILED,
}

/**
 * One message waiting for the server. Everything the `text` frame needs is kept, so the re-send is byte-identical
 * (the server's idempotency key is the `turn_id` together with a hash of the text, SPEC §218.2).
 * [errorKind] is a [io.github.enricof64.eri.shared.net.ChatErrorKind] name and [errorCode] what to quote: the
 * sentence is made when it is drawn, in the language of that moment, never stored.
 */
@Serializable
data class PendingMessage(
    val turnId: String,
    /** The server conversation; null = a chat started offline, created before the first send. */
    val conversationId: String? = null,
    /** Groups the messages of one chat started offline (their chat does not exist yet). */
    val draftKey: String? = null,
    /** How to create that chat (project, agent, folders); null = a plain chat. */
    val create: ConversationCreate? = null,
    val text: String,
    val model: String? = null,
    val mode: String? = null,
    val thinking: Boolean? = null,
    val reasoningLevel: String? = null,
    val parentId: String? = null,
    val replyTo: String? = null,
    /** The newest `seq` the chat showed when the message was written: a stored copy must be newer than that. */
    val afterSeq: Int = 0,
    val createdAtMs: Long = 0,
    val state: PendingState = PendingState.QUEUED,
    /** Times the queue tried to deliver it. */
    val attempts: Int = 0,
    val errorKind: String? = null,
    val errorCode: String = "",
) {
    /** Messages of the same chat, in the order they must go. */
    val group: String get() = conversationId ?: draftKey ?: turnId

    /** Drawn under the chat (not [PendingState.LIVE], which is an ordinary bubble). */
    val visible: Boolean get() = state != PendingState.LIVE
}

/** The messages of one profile waiting for the server, kept in [kv] so a killed app does not lose them. */
class PendingStore(private val kv: KeyValueStorage, profileId: String) {
    private val key = "eri.chat.pending.v1.$profileId"
    private val ser = ListSerializer(PendingMessage.serializer())
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    fun all(): List<PendingMessage> {
        val raw = kv.getString(key) ?: return emptyList()
        return try { json.decodeFromString(ser, raw) } catch (_: Exception) {
            // unreadable: keep the bytes for a human, never overwrite them with an empty list
            kv.putString("$key.unreadable", raw)
            emptyList()
        }
    }

    private fun write(list: List<PendingMessage>) = kv.putString(key, if (list.isEmpty()) null else json.encodeToString(ser, list))

    /** Adds [m], or replaces the message of the same turn. */
    fun put(m: PendingMessage) = write(all().filterNot { it.turnId == m.turnId } + m)

    fun update(turnId: String, f: (PendingMessage) -> PendingMessage) =
        write(all().map { if (it.turnId == turnId) f(it) else it })

    fun updateAll(f: (PendingMessage) -> PendingMessage) = write(all().map(f))

    fun remove(turnId: String) = write(all().filterNot { it.turnId == turnId })

    /** The profile is gone: nothing of its queue stays on the device (not even an unreadable copy). */
    fun clear() { kv.putString(key, null); kv.putString("$key.unreadable", null) }

    /** The app was closed with messages in flight: whatever was being sent must be looked up before it is sent again. */
    fun recover() = updateAll { if (it.state == PendingState.LIVE || it.state == PendingState.SENDING) it.copy(state = PendingState.VERIFY) else it }
}

/** Is [m] already stored on the server, among [messages] (the newest page of its chat)? */
object PendingRules {
    /**
     * The server stores exactly the text sent; a turn with files gets a line naming them first, so the text may come last.
     * It must be newer than what the chat showed when the message was written, so an earlier «ok» is not taken for this one.
     */
    fun stored(m: PendingMessage, messages: List<UiMessage>): Boolean {
        val text = m.text.trim()
        if (text.isEmpty()) return false
        return messages.any { u ->
            u.role == Role.USER && !u.local && u.seq > m.afterSeq && u.text.trim().let { it == text || it.endsWith("\n$text") }
        }
    }
}
