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
