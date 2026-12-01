// SPDX-License-Identifier: AGPL-3.0-only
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

/** One row of `GET /v1/messaging/pending-replies` (roadmap item 7): a room the owner hasn't replied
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

// ── preferred login for an ambiguous bridged portal (#268 follow-up) ───────
// `GET /v1/messaging/preferred-login?room_id=` — called ONLY for a room already known to be
// ambiguous (more than one of the owner's own accounts bridged into it, e.g. the real "Amore"
// group — see `combinedAccountLabel`'s own doc in app-messaggi for the #268 fix this resolves
// the honest way, instead of guessing). `brain-assist/assist/messaging.py`'s own doc explains
// where the fact comes from (`matrix-login-proxy`, a dedicated read-only sidecar over
// mautrix-whatsapp's own Postgres) and why it was never readable from this client before.

/** `GET /v1/messaging/preferred-login` response. [status]: `"set"` ([loginId] filled — the one
 * login actually sending right now), `"not_set"` (bridged on more than one account, nobody has
 * run `!wa set-preferred-login` yet — the common case for a freshly-ambiguous room), `"ambiguous"`
 * (the bridge's own invariant broke) or `"unknown_room"`. `"unknown"` is what the server itself
 * returns, with a 200, on any proxy misconfiguration/outage — never an error status — but is also
 * the default here so an unrecognised future value decodes instead of throwing (every field
 * defaulted, same convention as [PendingReply]). Every status OTHER than `"set"` means "do not
 * pick one": the caller falls back to the honest combined label exactly as it does on a network
 * error or a thrown [io.github.enricof64.eri.shared.net.BrainApiException]. */
@Serializable
data class PreferredLoginResult(
    val status: String = "unknown",
    @SerialName("login_id") val loginId: String? = null,
)

// ── SMS read from the phone, copied to the person's own server (SPEC §360.7) ──

/** One SMS of the phone's own provider, as uploaded to `POST /v1/messaging/phone-sms`. */
@Serializable
data class PhoneSmsItem(
    val key: String,
    val address: String = "",
    /** `in` or `out`. */
    val direction: String,
    val body: String,
    @SerialName("ts_ms") val tsMs: Long,
    @SerialName("is_mms") val isMms: Boolean = false,
)

@Serializable
data class PhoneSmsBatchRequest(val messages: List<PhoneSmsItem>)

/** `received` = sent, `stored` = kept (blank bodies are dropped), `inserted` = new on the server (a re-sent batch: 0). */
@Serializable
data class PhoneSmsBatchResult(val received: Int = 0, val stored: Int = 0, val inserted: Int = 0)

@Serializable
data class PhoneSmsStatus(
    val count: Int = 0,
    @SerialName("last_message_ms") val lastMessageMs: Long = 0,
    @SerialName("last_sync_ms") val lastSyncMs: Long = 0,
)

@Serializable
data class PhoneSmsErased(val deleted: Int = 0)

// ── Google Messages (SMS/RCS) bridge health ─────────────────────────────────
// `GET /v1/messaging/bridge-status`: mautrix-gmessages is paired with the owner's Google account
// and Google unpairs it every few weeks; the messages then silently stop arriving. The server
// reads the bridge's provisioning API (the app never sees its secret or any login id).

/** `GET /v1/messaging/bridge-status` response. [status]: `"connected"`, `"disconnected"` (the
 * owner has to re-link: [canRelink]) or `"unknown"` (not configured, unreachable, reconnecting:
 * the app shows nothing). [reason] is the bridge's own coarse error code, never personal data.
 * Every field defaulted so an unrecognised future value decodes instead of throwing. */
@Serializable
data class BridgeStatus(
    val status: String = "unknown",
    val reason: String = "",
    @SerialName("can_relink") val canRelink: Boolean = false,
)

// ── Google Messages re-link relay (EXPERIMENT; SPEC §352) ───────────────────
// `POST /v1/messaging/bridge-relink/{start,cookies,wait,cancel}`. The cookies go to the server
// once, over TLS, in the body of the `cookies` call; the server forwards them to the bridge and
// keeps nothing. Never log, store or put a [BridgeRelinkRequest] in an exception message.

/** One body for all four calls: `start` sends `{}`, `cookies` sends [raw] (a `Cookie:` header
 * string, a cURL command or a JSON object, parsed server-side) or [cookies], `wait`/`cancel`
 * send only [flow]. */
@Serializable
data class BridgeRelinkRequest(
    val flow: String? = null,
    val cookies: Map<String, String>? = null,
    val raw: String? = null,
)

/** The server's answer. [step]: `cookies` (sign in to Google at [loginUrl], then send the
 * cookies), `emoji` (show [emoji] big: the owner taps it in Google Messages on the phone),
 * `pending` (still waiting for the tap: ask `wait` again) or `done`. */
@Serializable
data class BridgeRelinkStep(
    val flow: String = "",
    val step: String = "",
    @SerialName("login_url") val loginUrl: String = "",
    val fields: List<String> = emptyList(),
    val emoji: String = "",
)

// ── Bridges: status and guided login (SPEC §719, `assist/bridge_provisioning.py`) ──────────
// `GET /v1/messaging/bridges` and `POST /v1/messaging/bridges/{id}/login/{start,step,wait,cancel}|logout`.
// Everything is decoded tolerantly (unknown keys ignored, every field defaulted). Passwords, 2FA codes and
// cookies ride in [BridgeLoginRequest.values]/[BridgeLoginRequest.raw] ONCE, over TLS: never log, store or put
// a [BridgeLoginRequest] in an exception message.

/** One bridge the server offers. [status]: `connected`, `expired`, `not_linked`, `unknown`. [account] is the
 * bridge's display name for the login (the Instagram handle), never a credential. */
@Serializable
data class BridgeInfo(
    val id: String = "",
    val name: String = "",
    val status: String = "unknown",
    val reason: String = "",
    val account: String = "",
    @SerialName("login_methods") val loginMethods: List<String> = emptyList(),
    @SerialName("can_logout") val canLogout: Boolean = false,
)

@Serializable
data class BridgeList(val bridges: List<BridgeInfo> = emptyList())

@Serializable
data class BridgeLoginRequest(
    val method: String? = null,
    val flow: String? = null,
    val values: Map<String, String>? = null,
    val raw: String? = null,
    val confirm: Boolean? = null,
)

/** One field of an `input` step. [kind] is the bridge's own field type (`username`, `password`, `2fa_code`, ...). */
@Serializable
data class BridgeLoginField(
    val id: String = "",
    val kind: String = "text",
    val label: String = "",
    val description: String = "",
    val required: Boolean = true,
)

/** The next thing the owner has to do. [step]: `input` (ask [fields]), `cookies` (sign in at [loginUrl], then send
 * the cookies named in [cookieFields]), `wait` (approve elsewhere; [display] `emoji|code|nothing`), `pending` (poll
 * again), `done`. */
@Serializable
data class BridgeLoginStep(
    val flow: String = "",
    val step: String = "",
    val instructions: String = "",
    val fields: List<BridgeLoginField> = emptyList(),
    @SerialName("login_url") val loginUrl: String = "",
    @SerialName("user_agent") val userAgent: String = "",
    @SerialName("wait_url_pattern") val waitUrlPattern: String = "",
    val display: String = "",
    val data: String = "",
)

// ── GIF search (ERI Messaggi) ───────────────────────────────────────────────
// `GET /v1/gifs/search|trending` on brain-assist (`assist/gifs.py`): the server talks to the GIF provider,
// the phone only ever talks to brain-assist. [url]/[previewUrl] are paths on THAT server
// (`/v1/gifs/media/<token>`), never a provider address.

@Serializable
data class GifItem(
    val id: String = "",
    val title: String = "",
    val mime: String = "image/gif",
    val width: Int? = null,
    val height: Int? = null,
    val url: String = "",
    @SerialName("preview_url") val previewUrl: String = "",
    /** Optional (SPEC §708): format (`gif`, `webp`, `mp4`) -> proxy path of that file; empty on an older server. */
    val urls: Map<String, String> = emptyMap(),
)

/** `GET /v1/gifs/status`: [serverUpload] true when the server can upload a picked GIF to the homeserver itself. */
@Serializable
data class GifStatus(val enabled: Boolean = true, @SerialName("server_upload") val serverUpload: Boolean = false)

/** `POST /v1/gifs/upload` body. */
@Serializable
data class GifUploadRequest(val path: String)

/** `POST /v1/gifs/upload` answer: the file is already on the homeserver at [mxc]. */
@Serializable
data class GifUploaded(val mxc: String, val size: Long = 0, val mime: String = "", val filename: String = "")

@Serializable
data class GifPage(
    val items: List<GifItem> = emptyList(),
    @SerialName("has_next") val hasNext: Boolean = false,
)
