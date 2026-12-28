// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.model

import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.Citation
import io.github.enricof64.eri.shared.history.AskAnswer
import io.github.enricof64.eri.shared.history.AskRequest
import io.github.enricof64.eri.shared.history.TurnStatus
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

// Messaggi del WebSocket `/v1/assist/ws` — SPEC §1.3.
// Il discriminatore è il campo `type` (default di kotlinx.serialization), con i
// valori esatti del contratto in @SerialName. L'audio NON passa da qui: viaggia
// in frame binari.

@Serializable
enum class Risk {
    @SerialName("low") LOW,
    @SerialName("medium") MEDIUM,
    @SerialName("high") HIGH;

    fun atLeast(other: Risk): Boolean = ordinal >= other.ordinal
}

/** Uno strumento del telefono, come l'app lo annuncia nel `hello` (SPEC §1.6). */
@Serializable
data class DeviceToolSpec(
    val name: String,
    val description: String,
    /** JSON Schema degli argomenti. */
    val parameters: JsonObject,
    val risk: Risk = Risk.LOW,
)

@Serializable
enum class AssistMode {
    @SerialName("overlay") OVERLAY,
    @SerialName("app") APP,
    @SerialName("car") CAR,
    @SerialName("cover") COVER,
}

// ── Client → server ─────────────────────────────────────────────────────────

@Serializable
sealed class ClientMessage {

    @Serializable @SerialName("hello")
    data class Hello(
        @SerialName("device_id") val deviceId: String,
        @SerialName("app_version") val appVersion: String,
        val lang: String = "it",
        val mode: AssistMode = AssistMode.APP,
        @SerialName("device_tools") val deviceTools: List<DeviceToolSpec> = emptyList(),
        val tts: Boolean = true,
        @SerialName("audio_format") val audioFormat: String = "pcm16_16k",
        /** Solo se non si può mettere l'header Authorization all'handshake. */
        val token: String? = null,
        /** Riprende una sessione ancora viva (TTL 30 min) dello stesso token (server P1). */
        @SerialName("session_id") val sessionId: String? = null,
        /**
         * Which client is talking (SPEC §16.2/§16.5): the channel, hence the
         * category, of the conversations it creates. Absent = `assist`. The
         * chat app MUST send `chat`, or its turns land in the daily assistant
         * conversation.
         */
        val client: String? = null,
        /** Continue this conversation (history §16.2); 404 if not visible to the token. */
        @SerialName("conversation_id") val conversationId: String? = null,
        /**
         * The active WORK space (`ws_…`, SPEC §53.1/§56): the connection acts in it.
         * Null = the personal space, and the key is not sent at all (explicitNulls off).
         */
        @SerialName("space_id") val spaceId: String? = null,
        /**
         * SPEC §91: tentative `transcript` (final=false) while a voice turn is
         * spoken. Null = not sent (older servers, car mode): finals only.
         */
        val partials: Boolean? = null,
        /**
         * SPEC §263: the cards this client can DRAW (`["mail"]`: the email composer card). Without it the
         * server never makes a card for the connection (it tells the person to use a screen that can). Only a
         * screen that really draws the card declares it; null = not sent.
         */
        val cards: List<String>? = null,
        /**
         * SPEC §713: a TEMPORARY chat. The server keeps nothing of it (no conversation, no memory, no files). Null = not
         * sent (every normal chat). A client sends nothing before the server's `ready` says `ephemeral: true`: an older
         * server ignores the flag and would save the chat.
         */
        val ephemeral: Boolean? = null,
        /**
         * SPEC 1004: `"low"` asks for the low-data audio profile (Opus both ways). Null = not sent (standard). `audio_format`
         * stays `pcm16_16k`: an older server rejects any other value, and ignores this field.
         */
        val profile: String? = null,
        /** SPEC 1006: answers the assistant's incoming call (`ac_…`); the server checks it is this person's and still ringing. */
        @SerialName("call_id") val callId: String? = null,
    ) : ClientMessage()

    @Serializable @SerialName("context")
    data class Context(
        @SerialName("foreground_app") val foregroundApp: String? = null,
        @SerialName("screen_text") val screenText: String? = null,
        val location: GeoPoint? = null,
        val battery: Int? = null,
        @SerialName("local_time") val localTime: String? = null,
        val timezone: String? = null,
        /**
         * P6: `car` quando l'Assist gira sullo schermo dell'auto. Additivo: il
         * server di oggi copia tutte le chiavi di `context` e la scrive nella
         * riga «[Contesto: …; modalità car]»; risposte più brevi alla guida
         * sono un lavoro del server, non ancora fatto.
         */
        val mode: String? = null,
        /**
         * SPEC §189.30: the pill's tool profile, e.g. `phone` when ERI Phone opened
         * it (long press on its orb). Belongs to this message only: the server drops it
         * from the connection's context at the next `context`. Null = the normal pill.
         */
        val profile: String? = null,
        /** SPEC §189.30: the number on the opener's screen (the dialer's keypad, a contact). */
        @SerialName("subject_number") val subjectNumber: String? = null,
    ) : ClientMessage()

    @Serializable @SerialName("audio_start")
    data class AudioStart(@SerialName("turn_id") val turnId: String) : ClientMessage()

    @Serializable @SerialName("audio_end")
    data class AudioEnd(
        @SerialName("turn_id") val turnId: String,
        /** The conversation this spoken turn belongs to (a voice chat inside ERI Chat); null = the connection's. */
        @SerialName("conversation_id") val conversationId: String? = null,
        /** Explicit model (the chat's "Reason" toggle or model selector); honoured only if allowed. */
        val model: String? = null,
        /** Whether reasoning/thinking was requested; null = not sent. */
        val thinking: Boolean? = null,
        /** The reasoning level selected by the user; null = not sent. */
        @SerialName("reasoning_level") val reasoningLevel: String? = null,
        /** A temporary chat's branch (SPEC §713.15): the answer this spoken turn continues, or `root`; null = the connection's. */
        @SerialName("parent_id") val parentId: String? = null,
        /**
         * What the phone's speaker check (voice recognition) said about this turn: `user` | `other` | `unknown`;
         * null = no voice profile on this phone (not sent). The server lets a fact count as «said by the person»
         * only for `user`.
         */
        val speaker: String? = null,
    ) : ClientMessage()

    /**
     * SPEC §161: the user stopped talking for a moment (the VAD's silence
     * reached `VoiceConfig.pauseHintMs`) but the turn is still open. The
     * server transcribes what it has now and may answer [ServerMessage.Endpoint].
     * Sent only when `ready.features` lists `audio_pause`.
     */
    @Serializable @SerialName("audio_pause")
    data class AudioPause(@SerialName("turn_id") val turnId: String) : ClientMessage()

    /** SPEC §161: voice again after an [AudioPause]: the early transcript is stale. */
    @Serializable @SerialName("audio_resume")
    data class AudioResume(@SerialName("turn_id") val turnId: String) : ClientMessage()

    /**
     * SPEC §161: the user talked over the end of a spoken answer the server had
     * already finished (`done` arrived): only [playedMs] of its voice were heard.
     * Sent only when `ready.features` lists `played`.
     */
    @Serializable @SerialName("played")
    data class Played(
        @SerialName("turn_id") val turnId: String,
        @SerialName("played_ms") val playedMs: Long,
    ) : ClientMessage()

    /**
     * SPEC §224.2: measured on the phone, from the end of the user's speech (the
     * instant the local VAD closed it, the same one `audio_end` is sent at) to the
     * first sample of this turn's answer written to the audio output. Once per
     * turn, only when `ready.features` lists `first_audio`.
     */
    @Serializable @SerialName("first_audio")
    data class FirstAudio(
        @SerialName("turn_id") val turnId: String,
        @SerialName("speech_end_to_first_sample_ms") val speechEndToFirstSampleMs: Long,
    ) : ClientMessage()

    /**
     * A voice call just opened: ask the server for its spoken opening («Hello, I'm listening»). The server answers like
     * a turn (`audio_start`, voice frames, `audio_end`, `done`) or with a bare `done` when the person turned the
     * greeting off. Sent once per call, only when `ready.features` lists `greet` ([WsProtocol.FEATURE_GREET]).
     * [hour] is the phone's local hour 0..23 (the server has no clock of the person's).
     */
    @Serializable @SerialName("greet")
    data class Greet(
        @SerialName("turn_id") val turnId: String,
        val hour: Int? = null,
    ) : ClientMessage()

    @Serializable @SerialName("text")
    data class Text(
        @SerialName("turn_id") val turnId: String,
        val text: String,
        /** The conversation this turn belongs to (history §16.2); null = the connection's. */
        @SerialName("conversation_id") val conversationId: String? = null,
        /** Parent message: an edit makes a new branch; `"root"` = a new first message. Null = the current leaf. */
        @SerialName("parent_id") val parentId: String? = null,
        /** Explicit model (e.g. a "reason" toggle); the server honours it only if allowed. */
        val model: String? = null,
        /** Answer to a question card (SPEC §22): the server rebuilds the text from it. */
        @SerialName("ask_answer") val askAnswer: AskAnswer? = null,
        /** Composer mode (SPEC §29.1): [MODE_DEEP_RESEARCH] = the «Deep Search» toggle; null = a normal turn. */
        val mode: String? = null,
        /** Whether reasoning/thinking was requested; null = not sent. */
        val thinking: Boolean? = null,
        /** The reasoning level selected by the user; null = not sent. */
        @SerialName("reasoning_level") val reasoningLevel: String? = null,
        /** SPEC §165: a share from another app (this turn only); null = a normal turn. */
        val share: TurnShare? = null,
        /** SPEC §350.2: the id of the earlier message of this conversation this turn answers; null = not a reply. Never on offline or voice turns. */
        @SerialName("reply_to") val replyTo: String? = null,
        /** SPEC §712: with [mode] = [MODE_IMAGE], the image model the person picked (an alias the server validates); null = the server's default. */
        @SerialName("image_model") val imageModel: String? = null,
        /** The agent of this turn (SPEC §17, §713.13): only a TEMPORARY chat sends it (a stored chat's agent is the conversation's). Null = not sent. */
        @SerialName("agent_id") val agentId: String? = null,
        /** SPEC §838: the card the person just finished; the server writes the text of the turn from the card row (this one is empty). */
        @SerialName("secret_card_id") val secretCardId: String? = null,
    ) : ClientMessage() {
        companion object {
            /** The server queues a cited deep research on this message (SPEC §29.1). */
            const val MODE_DEEP_RESEARCH = "deep_research"
            /** The server draws the message as an image prompt instead of answering it (SPEC §712). */
            const val MODE_IMAGE = "image"
        }
    }

    /** A small attached file, before the `text` of the same turn (SPEC §13.1). */
    @Serializable @SerialName("file")
    data class File(
        @SerialName("turn_id") val turnId: String,
        val name: String,
        val mime: String,
        @SerialName("data_b64") val dataB64: String,
    ) : ClientMessage()

    /** A larger file in pieces: `file_start` → `file_chunk`… → `file_end` (SPEC §13.1). */
    @Serializable @SerialName("file_start")
    data class FileStart(
        @SerialName("turn_id") val turnId: String,
        val name: String,
        val mime: String,
        val size: Long,
    ) : ClientMessage()

    /** At most 1 MB decoded each. */
    @Serializable @SerialName("file_chunk")
    data class FileChunk(@SerialName("turn_id") val turnId: String, @SerialName("data_b64") val dataB64: String) : ClientMessage()

    @Serializable @SerialName("file_end")
    data class FileEnd(@SerialName("turn_id") val turnId: String) : ClientMessage()

    /** Detach the connection from its conversation (and close the memory episode, §14). */
    @Serializable @SerialName("end_session")
    data object EndSession : ClientMessage()

    @Serializable @SerialName("screenshot")
    data class Screenshot(
        @SerialName("turn_id") val turnId: String,
        val mime: String = "image/jpeg",
        @SerialName("data_b64") val dataB64: String,
        /** P3: `screen` | `camera` | `gallery` (vedi `assist.vision.ImageSource`); assente = `screen`. */
        val source: String? = null,
    ) : ClientMessage()

    @Serializable @SerialName("action_result")
    data class ActionResult(
        val id: String,
        val ok: Boolean,
        val result: JsonElement? = null,
        val error: String? = null,
    ) : ClientMessage()

    @Serializable @SerialName("cancel")
    data class Cancel(@SerialName("turn_id") val turnId: String) : ClientMessage()

    @Serializable @SerialName("ping")
    data object Ping : ClientMessage()

    /**
     * Re-attach to a turn still running for this conversation (SPEC §16.8),
     * after the socket closed mid-answer. The server answers [ServerMessage.TurnState].
     */
    @Serializable @SerialName("attach")
    data class Attach(@SerialName("conversation_id") val conversationId: String) : ClientMessage()

    /**
     * What the client shows (SPEC §26.3): `visible = false` when the app goes to
     * background or leaves the conversation screen. Approval requests shown in
     * this conversation then reach the phone as a push instead.
     */
    @Serializable @SerialName("view")
    data class View(
        @SerialName("conversation_id") val conversationId: String? = null,
        val visible: Boolean = true,
    ) : ClientMessage()
}

// ── Server → client ─────────────────────────────────────────────────────────

@Serializable
data class WsProfile(
    @SerialName("user_id") val userId: String,
    @SerialName("display_name") val displayName: String? = null,
)

@Serializable
sealed class ServerMessage {

    @Serializable @SerialName("ready")
    data class Ready(
        @SerialName("session_id") val sessionId: String,
        val profile: WsProfile? = null,
        @SerialName("server_version") val serverVersion: String? = null,
        @SerialName("conversation_id") val conversationId: String? = null,
        /** SPEC §161: client messages this server understands beyond §1.3 (`audio_pause`, `played`). */
        val features: List<String> = emptyList(),
        /** SPEC §713: this connection IS a temporary chat (the answer to `hello.ephemeral`). False from a server that does not know it. */
        val ephemeral: Boolean = false,
        /** SPEC 1004: the audio profile in force and its two legs; null from a server that predates it (stay on PCM). */
        val audio: ReadyAudio? = null,
    ) : ServerMessage()

    /**
     * SPEC §161: answer to [ClientMessage.AudioPause] — what the user said so far
     * reads as a finished request ([complete] true: close the turn after a
     * shorter silence) or clearly not ([complete] false: wait longer).
     */
    @Serializable @SerialName("endpoint")
    data class Endpoint(
        @SerialName("turn_id") val turnId: String,
        val complete: Boolean? = null,
        @SerialName("stt_ms") val sttMs: Long? = null,
    ) : ServerMessage()

    @Serializable @SerialName("transcript")
    data class Transcript(
        @SerialName("turn_id") val turnId: String,
        val text: String,
        val final: Boolean = false,
    ) : ServerMessage()

    @Serializable @SerialName("status")
    data class Status(@SerialName("turn_id") val turnId: String? = null, val text: String) : ServerMessage()

    @Serializable @SerialName("text_delta")
    data class TextDelta(@SerialName("turn_id") val turnId: String, val delta: String) : ServerMessage()

    @Serializable @SerialName("text_done")
    data class TextDone(@SerialName("turn_id") val turnId: String, val text: String) : ServerMessage()

    /** Annuncia i frame binari PCM16 mono che seguono. */
    @Serializable @SerialName("audio_start")
    data class AudioStart(
        @SerialName("turn_id") val turnId: String,
        @SerialName("sample_rate") val sampleRate: Int = 24_000,
        /** SPEC 1004: `opus` = the next binary frames are Opus packets (one per message); null/`pcm16` = raw PCM16. */
        val codec: String? = null,
        val bitrate: Int? = null,
        @SerialName("frame_ms") val frameMs: Int? = null,
    ) : ServerMessage()

    @Serializable @SerialName("audio_end")
    data class AudioEnd(@SerialName("turn_id") val turnId: String) : ServerMessage()

    /**
     * SPEC §224.5: the server expects a slow tool for this turn and suggests how
     * long the phone waits before its «one moment» cue ([afterMs]). At most one
     * per turn; only when the server runs with the cue hint on.
     */
    @Serializable @SerialName("ack_hint")
    data class AckHint(
        @SerialName("turn_id") val turnId: String? = null,
        @SerialName("after_ms") val afterMs: Long = 0,
        val tool: String? = null,
    ) : ServerMessage()

    @Serializable @SerialName("device_action")
    data class DeviceActionRequest(
        val id: String,
        @SerialName("turn_id") val turnId: String? = null,
        val name: String,
        val args: JsonObject = JsonObject(emptyMap()),
        val risk: Risk = Risk.LOW,
        @SerialName("confirm_text") val confirmText: String? = null,
    ) : ServerMessage() {
        fun toDeviceAction() = DeviceAction(id, turnId, name, args, risk, confirmText)
    }

    @Serializable @SerialName("done")
    data class Done(
        @SerialName("turn_id") val turnId: String,
        @SerialName("expect_followup") val expectFollowup: Boolean = false,
        val timings: Timings? = null,
        /** Risposta a un `cancel` (server P1): il turno è stato interrotto. */
        val cancelled: Boolean = false,
        /** Trascrizione vuota: il server non ha chiamato il modello (server P1). */
        val empty: Boolean = false,
        /** History §16.2: the conversation and the stored answer of this turn. */
        @SerialName("conversation_id") val conversationId: String? = null,
        @SerialName("message_id") val messageId: String? = null,
        /** Artifacts stored during this turn (SPEC §18.1), already announced by [ArtifactStored]. */
        val artifacts: List<ArtifactRef> = emptyList(),
        /** Project files the answer used (SPEC §21.4). */
        val citations: List<Citation> = emptyList(),
        /** Question card that ended the turn (SPEC §22): the answer is the next turn. */
        val ask: AskRequest? = null,
        /** In-chat timers started or changed in this turn (SPEC §33). */
        val timers: List<io.github.enricof64.eri.shared.history.ChatTimer> = emptyList(),
        /** How full the context is after this turn (SPEC §34.4): the composer's ring. */
        val context: io.github.enricof64.eri.shared.history.ChatContext? = null,
        /** Numbered sources the answer cites with `[n]` (SPEC §37.1); absent when none. */
        val sources: List<io.github.enricof64.eri.shared.history.ChatSource> = emptyList(),
        /** SPEC §263: the email card ERI prepared in this turn (id + nonce); the person's click sends it. */
        @SerialName("mail_card") val mailCard: io.github.enricof64.eri.shared.mail.MailCardRef? = null,
        /** SPEC §838: the secure setup card ERI asked for in this turn (id + nonce + kind); the person types the key into it, never into the chat. */
        @SerialName("secret_card") val secretCard: io.github.enricof64.eri.shared.secretcard.SecretCardWire? = null,
    ) : ServerMessage()

    /**
     * The older turns were condensed into a summary before this turn's model
     * call (SPEC §34.2): a subtle divider «Conversazione condensata».
     */
    @Serializable @SerialName("context_condensed")
    data class ContextCondensed(
        @SerialName("turn_id") val turnId: String? = null,
        @SerialName("conversation_id") val conversationId: String? = null,
        @SerialName("dropped_turns") val droppedTurns: Int = 0,
        val reason: String? = null,
        @SerialName("summary_chars") val summaryChars: Int = 0,
    ) : ServerMessage()

    /** A timer was started or changed during the turn (SPEC §33): shown live, before `done`. */
    @Serializable @SerialName("timer")
    data class TimerUpdated(
        @SerialName("turn_id") val turnId: String? = null,
        val timer: io.github.enricof64.eri.shared.history.ChatTimer,
    ) : ServerMessage()

    /**
     * A version of an artifact was stored during the turn (SPEC §18.1): sent as
     * soon as it is saved, before `text_done`, so a client can show it live.
     */
    @Serializable @SerialName("artifact")
    data class ArtifactStored(
        @SerialName("turn_id") val turnId: String? = null,
        val artifact: ArtifactRef,
    ) : ServerMessage()

    /**
     * One step of the turn's timeline (SPEC §23), live. [replay] = re-sent on
     * `attach`: an interim `text` step then must not clear the snapshot's text.
     */
    @Serializable @SerialName("step")
    data class Step(
        @SerialName("turn_id") val turnId: String? = null,
        val step: io.github.enricof64.eri.shared.history.ChatStep,
        val replay: Boolean = false,
    ) : ServerMessage()

    /**
     * A piece of the model's thought (SPEC §37.2), coalesced by the server:
     * [delta] is appended to the text of the `reasoning` step [id] of the turn.
     * The final step (`status: ok`) replaces it.
     */
    @Serializable @SerialName("reasoning_delta")
    data class ReasoningDelta(
        @SerialName("turn_id") val turnId: String? = null,
        val id: String = "",
        val delta: String = "",
    ) : ServerMessage()

    @Serializable @SerialName("error")
    data class Error(
        @SerialName("turn_id") val turnId: String? = null,
        val code: String = "error",
        val message: String = "",
    ) : ServerMessage()

    @Serializable @SerialName("pong")
    data object Pong : ServerMessage()

    /** The conversation of a turn is known (SPEC §16.8): from here on it can be re-attached. */
    @Serializable @SerialName("turn_started")
    data class TurnStarted(
        @SerialName("turn_id") val turnId: String,
        @SerialName("conversation_id") val conversationId: String,
    ) : ServerMessage()

    /**
     * Answer to [ClientMessage.Attach] (SPEC §16.8): `streaming` with the text so
     * far (the stream of [turnId] continues on this socket), or how the turn ended.
     */
    @Serializable @SerialName("turn_state")
    data class TurnState(
        @SerialName("conversation_id") val conversationId: String? = null,
        val status: String = TurnStatus.NONE,
        @SerialName("turn_id") val turnId: String? = null,
        val text: String = "",
        @SerialName("status_text") val statusText: String = "",
        @SerialName("user_text") val userText: String = "",
        val error: String? = null,
    ) : ServerMessage() {
        fun toStatus() = TurnStatus(conversationId, status, turnId, text, statusText, userText, error)
    }

    /**
     * An approval asked from the conversation this client shows (SPEC §26.3):
     * a card with Approva/Nega. [ApprovalCard.nonce] is present only when this
     * client's token can approve; otherwise «Approva sul telefono».
     */
    @Serializable @SerialName("approval_request")
    data class ApprovalRequested(
        @SerialName("conversation_id") val conversationId: String? = null,
        val approval: ApprovalCard,
        val replay: Boolean = false,
    ) : ServerMessage()

    /** The request was decided / executed / expired: update the card. */
    @Serializable @SerialName("approval_update")
    data class ApprovalUpdated(
        @SerialName("conversation_id") val conversationId: String? = null,
        val approval: ApprovalCard,
    ) : ServerMessage()

    /**
     * The conversation on screen changed outside this client's stream (SPEC
     * §153.1): a background job's report, the «[Lavoro in background finito]»
     * entry, an approval outcome, a turn another device streamed. Reload it
     * (or attach to the turn that is running there).
     */
    @Serializable @SerialName("conversation_updated")
    data class ConversationUpdated(
        @SerialName("conversation_id") val conversationId: String,
        val reason: String = "",
        @SerialName("message_id") val messageId: String? = null,
        @SerialName("turn_id") val turnId: String? = null,
        /** SPEC §915: reason `board_update` carries the chat board's compact snapshot (a card changed): draw it, no reload. */
        @SerialName("board_id") val boardId: String? = null,
        val board: io.github.enricof64.eri.shared.history.BoardSnapshot? = null,
    ) : ServerMessage()

    @Serializable @SerialName("session_ended")
    data class SessionEnded(@SerialName("memory_queued") val memoryQueued: Boolean = false) : ServerMessage()

    /**
     * Un `type` che questa versione dell'app non conosce (server più nuovo).
     * Non arriva mai dal server con questo nome: lo costruisce [WsCodec].
     */
    @Serializable @SerialName("__unknown")
    data class Unknown(val originalType: String? = null, val raw: JsonObject? = null) : ServerMessage()
}

/** Codifica e decodifica dei messaggi WS, tollerante verso il futuro. */
object WsCodec {
    fun encode(message: ClientMessage): String =
        BrainJson.encodeToString(ClientMessage.serializer(), message)

    fun decodeServer(text: String): ServerMessage {
        val obj = runCatching { BrainJson.parseToJsonElement(text) as JsonObject }.getOrNull()
            ?: return ServerMessage.Unknown(null, null)
        val type = (obj["type"] as? JsonPrimitive)?.contentOrNull
        return try {
            BrainJson.decodeFromJsonElement(ServerMessage.serializer(), obj)
        } catch (e: SerializationException) {
            ServerMessage.Unknown(type, obj)
        } catch (e: IllegalArgumentException) {
            ServerMessage.Unknown(type, obj)
        }
    }

    /** Solo per i test e per un eventuale server finto in-app. */
    fun encodeServer(message: ServerMessage): String =
        BrainJson.encodeToString(ServerMessage.serializer(), message)

    fun decodeClient(text: String): ClientMessage =
        BrainJson.decodeFromString(ClientMessage.serializer(), text)
}

/**
 * Protocol facts about a server restart (SPEC §217/§219), shared by every client.
 *
 * What the wire really carries: a restarting server closes the socket with
 * [CLOSE_SERVICE_RESTART] (1012), and one that a new turn races in on first sends
 * `error server.restarting`. `interrupted` is NOT a stream error: it is
 * `turn_state.error` of a turn the restart cut (attach, `GET …/turn`).
 */
object WsProtocol {
    /** `ready.features`: the client may send [ClientMessage.FirstAudio]. */
    const val FEATURE_FIRST_AUDIO = "first_audio"
    /** `ready.features`: the client may send [ClientMessage.Greet] when a voice call opens. */
    const val FEATURE_GREET = "greet"
    const val ERROR_RESTARTING = "server.restarting"
    const val ERROR_INTERRUPTED = "interrupted"
    /** The WebSocket close code of «service restart» (RFC 6455 registry). */
    const val CLOSE_SERVICE_RESTART: Short = 1012
    /** `error action.unexpected`: an `action_result` the server has no turn for. */
    const val ERROR_ACTION_UNEXPECTED = "action.unexpected"

    /** A server (or the close) saying «I am restarting»: not a failure of the turn. */
    fun isRestart(code: String?): Boolean = code == ERROR_RESTARTING || code == ERROR_INTERRUPTED

    /** The synthetic message a client sees when the socket closes with 1012. */
    fun restartingMessage(): ServerMessage.Error =
        ServerMessage.Error(turnId = null, code = ERROR_RESTARTING, message = "")
}


/** SPEC 1004: one direction of the audio in force (`up` = phone to server, `down` = server to phone). */
@Serializable
data class AudioLeg(
    val codec: String? = null,
    val rate: Int? = null,
    val channels: Int? = null,
    val bitrate: Int? = null,
    @SerialName("frame_ms") val frameMs: Int? = null,
    val dtx: Boolean? = null,
)

/** SPEC 1004: `ready.audio`. [profile] is what is in force (`standard` | `low`); the client switches codec only when it says `low`. */
@Serializable
data class ReadyAudio(
    val profile: String = "standard",
    val up: AudioLeg? = null,
    val down: AudioLeg? = null,
    val available: JsonElement? = null,
) {
    /** Both legs are Opus at the rates this client implements (16 kHz up, 24 kHz down). */
    val lowDataUsable: Boolean
        get() = profile == "low" && up?.codec == "opus" && down?.codec == "opus" && (up.rate ?: 16_000) == 16_000 && (down.rate ?: 24_000) == 24_000
}
