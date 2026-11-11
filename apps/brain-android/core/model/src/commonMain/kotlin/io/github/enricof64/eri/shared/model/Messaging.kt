package io.github.enricof64.eri.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Roadmap items 5 ("on-demand audio transcription + summary") and 7 ("proactive 'who you
// haven't replied to'") — SPEC §1.2's messaging AI endpoints, all under brain-assist.

/** `POST /v1/messaging/summarize` body: either a long text message's own body, or the transcript
 * [io.github.enricof64.eri.shared.notes.Transcript] already returned from
 * `POST /v1/messaging/transcribe` — caller's choice, both go through this same endpoint. */
@Serializable
data class MessageSummaryRequest(val text: String)

/** `POST /v1/messaging/summarize` response. 1-3 Italian sentences. The server never errors on an
 * LLM failure — always 200, with a truncated-text fallback summary in that case, so the client
 * needs no special-case handling for "the model is down". */
@Serializable
data class MessageSummaryResponse(val summary: String = "")

/** One row of `GET /v1/messaging/pending-replies` (roadmap item 7): a room Enrico hasn't replied
 * to, oldest-first, capped server-side at 5. Every field defaulted — same "an older/newer server
 * can add or omit a field without breaking an already-installed app" convention as the rest of
 * this file. */
@Serializable
data class PendingReply(
    @SerialName("room_id") val roomId: String = "",
    @SerialName("contact_name") val contactName: String = "",
    @SerialName("hours_since") val hoursSince: Double = 0.0,
    val gloss: String = "",
)

// ── chat assist panel: Riassunto / Chiedi a ERI / Bozza di risposta ─────────
// `POST /v1/messaging/chat-summary|chat-ask|chat-draft-reply` (`brain-assist/assist/messaging.py`'s
// `ChatMessageIn`/`ChatContextBody` family) — the open conversation's own recent messages,
// uploaded by the app (the bot never resolves a Matrix room itself, same reasoning as every other
// messaging-AI endpoint in this file). `sender` is required (`min_length=1` server-side) even on
// a `fromMe=true` row, which the server ignores in favour of a literal "Me" label either way — see
// [io.github.enricof64.eri.messaggi.ui.buildChatAssistMessages] for the one call site that builds
// this list.

/** One message row, as `ChatMessageIn` on the server expects it. [fromMe] carries
 * `@SerialName("from_me")` deliberately (no project-wide snake_case naming strategy is configured
 * — see [PendingReply]'s own explicit annotations above): an un-annotated `fromMe` would silently
 * decode as an unknown field server-side and leave every row looking like it came from someone
 * else, with no error to surface that mistake. */
@Serializable
data class ChatAssistMessage(
    val sender: String,
    val body: String = "",
    @SerialName("from_me") val fromMe: Boolean = false,
)

/** `POST /v1/messaging/chat-summary` body ("Riassunto"). */
@Serializable
data class ChatSummaryRequest(val messages: List<ChatAssistMessage>)

/** Same truncated-text-fallback-on-LLM-failure contract as [MessageSummaryResponse]. */
@Serializable
data class ChatSummaryResponse(val summary: String = "")

/** `POST /v1/messaging/chat-ask` body ("Chiedi a ERI"): a free-form [question] about the open
 * conversation, answered by a real read-only tool-using turn — expect ~57s of real latency
 * (`messaging.py`'s own doc), not a quick LLM call like [ChatSummaryRequest]'s. */
@Serializable
data class ChatAskRequest(val messages: List<ChatAssistMessage>, val question: String)

@Serializable
data class ChatAskResponse(val answer: String = "")

/** `POST /v1/messaging/chat-draft-reply` body ("Bozza di risposta"): [instruction] is optional
 * free-text steering ("più breve", "dì che non posso venire"). Same ~57s latency as
 * [ChatAskRequest] — also a real tool-using turn, just prompted to draft text instead of answer a
 * question. */
@Serializable
data class ChatDraftReplyRequest(val messages: List<ChatAssistMessage>, val instruction: String? = null)

@Serializable
data class ChatDraftReplyResponse(val draft: String = "")

// ── inbox-wide ask (header orb panel) ────────────────────────────────────────
// `POST /v1/messaging/inbox-ask` — [ChatAskRequest]'s inbox-level sibling: NO `messages` field,
// unlike every other request above. The app uploads nothing here; the server gathers its own
// context across the same overdue rooms `GET /v1/messaging/pending-replies` already selects
// (`brain-assist/assist/messaging.py`'s `_selected_candidates`), one short transcript per room.

/** `POST /v1/messaging/inbox-ask` body: a free-form [question] about the user's pending
 * conversations as a whole, not one open room. */
@Serializable
data class InboxAskRequest(val question: String)

@Serializable
data class InboxAskResponse(val answer: String = "")
