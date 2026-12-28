// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.assist.vision.ImageAttachment
import io.github.enricof64.eri.shared.model.ActionResultRequest
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.AskRequest
import io.github.enricof64.eri.shared.model.GifStatus
import io.github.enricof64.eri.shared.model.GifUploadRequest
import io.github.enricof64.eri.shared.model.GifUploaded
import io.github.enricof64.eri.shared.model.AssistRequest
import io.github.enricof64.eri.shared.model.AssistResponse
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.ChatAskRequest
import io.github.enricof64.eri.shared.model.ChatAskResponse
import io.github.enricof64.eri.shared.model.ChatAssistMessage
import io.github.enricof64.eri.shared.model.ChatDraftReplyRequest
import io.github.enricof64.eri.shared.model.ChatDraftReplyResponse
import io.github.enricof64.eri.shared.model.ChatSummaryRequest
import io.github.enricof64.eri.shared.model.ChatSummaryResponse
import io.github.enricof64.eri.shared.model.Contact
import io.github.enricof64.eri.shared.model.GifPage
import io.github.enricof64.eri.shared.model.InboxAskRequest
import io.github.enricof64.eri.shared.model.InboxAskResponse
import io.github.enricof64.eri.shared.model.JournalCreate
import io.github.enricof64.eri.shared.model.MessagesProactivePrefs
import io.github.enricof64.eri.shared.model.ScheduleAcceptRequest
import io.github.enricof64.eri.shared.model.ScheduleCardRequest
import io.github.enricof64.eri.shared.model.ScheduleCardResponse
import io.github.enricof64.eri.shared.model.SuggestionAcceptRequest
import io.github.enricof64.eri.shared.model.SuggestionAccepted
import io.github.enricof64.eri.shared.model.SuggestionResponse
import io.github.enricof64.eri.shared.model.ScheduleEnrichRequest
import io.github.enricof64.eri.shared.model.ScheduleEnrichResponse
import io.github.enricof64.eri.shared.model.ScheduleEventEdit
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.Me
import io.github.enricof64.eri.shared.model.Memory
import io.github.enricof64.eri.shared.model.MemoryCreate
import io.github.enricof64.eri.shared.model.MessageSummaryRequest
import io.github.enricof64.eri.shared.model.MessageSummaryResponse
import io.github.enricof64.eri.shared.model.PendingReply
import io.github.enricof64.eri.shared.model.PhoneSmsBatchRequest
import io.github.enricof64.eri.shared.model.PhoneSmsBatchResult
import io.github.enricof64.eri.shared.model.PhoneSmsErased
import io.github.enricof64.eri.shared.model.PhoneSmsItem
import io.github.enricof64.eri.shared.model.PhoneSmsStatus

import io.github.enricof64.eri.shared.model.BridgeInfo
import io.github.enricof64.eri.shared.model.BridgeList
import io.github.enricof64.eri.shared.model.BridgeLoginRequest
import io.github.enricof64.eri.shared.model.BridgeLoginStep
import io.github.enricof64.eri.shared.model.BridgeRelinkRequest
import io.github.enricof64.eri.shared.model.BridgeRelinkStep
import io.github.enricof64.eri.shared.model.BridgeStatus
import io.github.enricof64.eri.shared.model.PreferredLoginResult
import io.github.enricof64.eri.shared.model.TaskCreate
import io.github.enricof64.eri.shared.model.TaskUpdate
import io.github.enricof64.eri.shared.model.Today
import io.github.enricof64.eri.shared.model.TodayParser
import io.github.enricof64.eri.shared.model.extractList
import io.github.enricof64.eri.shared.notes.Transcript
import io.github.enricof64.eri.shared.push.ApnsRegistration
import io.github.enricof64.eri.shared.push.CheckinAnswer
import io.github.enricof64.eri.shared.push.NotificationAck
import io.github.enricof64.eri.shared.push.ApnsUnregistration
import io.github.enricof64.eri.shared.push.PushRegistration
import io.github.enricof64.eri.shared.push.PushSendResult
import io.github.enricof64.eri.shared.push.PushStatus
import io.github.enricof64.eri.shared.push.PushTestRequest
import io.github.enricof64.eri.shared.push.PushUnregistration
import io.github.enricof64.eri.shared.share.FileUpload
import io.ktor.client.HttpClient
import io.ktor.client.call.body
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.forms.formData
import io.ktor.client.request.forms.submitFormWithBinaryData
import io.ktor.client.request.get
import io.ktor.client.request.parameter
import io.ktor.client.request.post
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.Headers
import io.ktor.http.HttpHeaders
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Errore di una chiamata a brain-assist. `status = 0` vuol dire: rete. */
open class BrainApiException(
    val status: Int,
    val code: String,
    override val message: String,
    cause: Throwable? = null,
) : Exception(message, cause) {
    val isAuth: Boolean get() = status == 401 || status == 403
    val isNetwork: Boolean get() = status == 0
}

/**
 * Client REST di `brain-assist` (SPEC §1.2) per UN profilo: un host, un token.
 * Tutte le chiamate passano dal gateway; l'app non parla mai con eri-brain-api.
 */
class BrainApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    suspend fun health(): Boolean = runCatching {
        http.get("$baseUrl/health").status.isSuccess()
    }.getOrDefault(false)

    suspend fun me(): Me = getJson("/v1/me", Me.serializer())

    /** `PUT /v1/me/assistant-name` `{"name": str|null}`; null = follow the instance default. 422 = invalid name (stable code in the exception). */
    suspend fun putAssistantName(name: String?) {
        val body = buildJsonObject { put("name", name?.let { JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull) }
        call { http.put("$baseUrl/v1/me/assistant-name") { auth(); contentType(ContentType.Application.Json); setBody(BrainJson.encodeToString(JsonObject.serializer(), body)) } }   // the body is not needed: me() is re-read
    }

    /**
     * Exchanges a one-time pairing code (QR of «Collega l'app», 5 minutes,
     * single use) for the profile's token. Called WITHOUT a token: build this
     * client with an empty one. 404 `pairing.invalid` = wrong, used or expired.
     */
    suspend fun redeemPairing(code: String): PairingRedeemed =
        postJson("/v1/app/pair", PairingRedeemIn(code), PairingRedeemIn.serializer(), PairingRedeemed.serializer())

    suspend fun today(): Today = TodayParser.parse(getJson("/v1/app/today", JsonObject.serializer()))

    suspend fun ask(query: String, limit: Int? = null): JsonObject =
        postJson("/v1/app/ask", AskRequest(query, limit), AskRequest.serializer(), JsonObject.serializer())

    suspend fun memories(query: String? = null, limit: Int = 30): List<Memory> =
        getList("/v1/app/memories", Memory.serializer(), "results", "memories") {
            if (!query.isNullOrBlank()) parameter("q", query)
            parameter("limit", limit)
        }

    suspend fun addMemory(body: MemoryCreate): JsonElement =
        postJson("/v1/app/memories", body, MemoryCreate.serializer(), JsonElement.serializer())

    suspend fun journal(limit: Int = 20): List<JournalEntry> =
        getList("/v1/app/journal", JournalEntry.serializer(), "results", "entries") { parameter("limit", limit) }

    suspend fun addJournal(body: JournalCreate): JsonElement =
        postJson("/v1/app/journal", body, JournalCreate.serializer(), JsonElement.serializer())

    suspend fun tasks(): List<BrainTask> = getList("/v1/app/tasks", BrainTask.serializer(), "tasks")

    suspend fun addTask(body: TaskCreate): JsonElement =
        postJson("/v1/app/tasks", body, TaskCreate.serializer(), JsonElement.serializer())

    suspend fun updateTask(id: String, body: TaskUpdate): JsonElement =
        postJson("/v1/app/tasks/$id", body, TaskUpdate.serializer(), JsonElement.serializer())

    suspend fun calendar(from: String? = null, to: String? = null): List<CalendarEvent> =
        getList("/v1/app/calendar", CalendarEvent.serializer(), "events") {
            from?.let { parameter("from", it) }
            to?.let { parameter("to", it) }
        }

    suspend fun contacts(query: String? = null): List<Contact> =
        getList("/v1/app/contacts", Contact.serializer(), "contacts") {
            if (!query.isNullOrBlank()) parameter("q", query)
        }

    /**
     * `GET /v1/app/offline-pack` (SPEC 898): the pocket pack as raw JSON, decoded by `:core:sync` (the pack's models live there).
     * [since] is the `cursor` of an earlier pack (incremental pull); null = a full pack. 422 `offline_pack.bad_cursor` = ask again without it.
     */
    suspend fun offlinePack(since: String? = null): JsonObject =
        getJson("/v1/app/offline-pack", JsonObject.serializer()) { if (!since.isNullOrBlank()) parameter("since", since) }

    suspend fun contact(id: String): JsonObject = getJson("/v1/app/contacts/$id", JsonObject.serializer())

    /** Un turno testuale dell'Assist (percorso REST). */
    suspend fun assist(request: AssistRequest): AssistResponse =
        postJson("/v1/assist", request, AssistRequest.serializer(), AssistResponse.serializer())

    /**
     * P3: turno testuale con un'immagine (SPEC §1.2/§1.3). Multipart:
     * `json` = lo stesso corpo di [assist] (anche `session_id`, `text`, `model`
     * come campi a sé, per chi legge solo quelli), `image` = il JPEG,
     * `source` = `screen`|`camera`|`gallery`.
     */
    suspend fun assistWithImage(request: AssistRequest, image: ImageAttachment): AssistResponse = decode(call {
        http.submitFormWithBinaryData(
            url = "$baseUrl/v1/assist",
            formData = formData {
                append("json", BrainJson.encodeToString(AssistRequest.serializer(), request))
                request.sessionId?.let { append("session_id", it) }
                append("text", request.text)
                request.model?.let { append("model", it) }
                append("source", image.source.wire)
                append("image", image.jpeg, Headers.build {
                    append(HttpHeaders.ContentType, "image/jpeg")
                    append(HttpHeaders.ContentDisposition, "filename=\"${image.source.wire}.jpg\"")
                })
            },
        ) { auth() }
    }, AssistResponse.serializer())

    /**
     * Condividi con ERI: turno con uno o più FILE (SPEC §13). Multipart: `json`
     * come [assistWithImage], più un campo `file` per ciascun file (nome e tipo
     * nella parte; il tipo vero lo decide il server dai byte).
     */
    suspend fun assistWithFiles(request: AssistRequest, files: List<FileUpload>): AssistResponse = decode(call {
        http.submitFormWithBinaryData(
            url = "$baseUrl/v1/assist",
            formData = formData {
                append("json", BrainJson.encodeToString(AssistRequest.serializer(), request))
                request.sessionId?.let { append("session_id", it) }
                append("text", request.text)
                request.model?.let { append("model", it) }
                for (f in files) {
                    append("file", f.bytes, Headers.build {
                        append(HttpHeaders.ContentType, f.mime)
                        append(HttpHeaders.ContentDisposition, "filename=\"${multipartName(f.name)}\"")
                    })
                }
            },
        ) { auth() }
    }, AssistResponse.serializer())

    /** Risultato di una device_action: il server continua il turno e risponde. */
    suspend fun assistActionResult(request: ActionResultRequest): AssistResponse =
        postJson("/v1/assist/action_result", request, ActionResultRequest.serializer(), AssistResponse.serializer())

    /**
     * P9: «Nuova conversazione». Il server chiude subito la conversazione e
     * ne scrive la memoria (riassunto + fatti) senza aspettare l'inattività.
     */
    suspend fun assistEnd(sessionId: String): JsonObject =
        postJson(
            "/v1/assist/end",
            buildJsonObject { put("session_id", sessionId) },
            JsonObject.serializer(),
            JsonObject.serializer(),
        )

    // ── notifiche UnifiedPush (SPEC §4.A) ────────────────────────────────────

    /** Registra (o aggiorna) l'endpoint UnifiedPush di questo profilo su questo telefono. */
    suspend fun registerPush(body: PushRegistration): JsonObject =
        postJson("/v1/app/push/register", body, PushRegistration.serializer(), JsonObject.serializer())

    suspend fun unregisterPush(body: PushUnregistration): JsonObject =
        decode(call {
            http.delete("$baseUrl/v1/app/push/register") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(PushUnregistration.serializer(), body))
            }
        }, JsonObject.serializer())

    /** SPEC §775: these pushes reached this app (the delivery measure; best effort). */
    suspend fun ackNotifications(ids: List<String>, platform: String? = null, shownAt: Double? = null): JsonObject =
        postJson("/v1/app/notifications/ack", NotificationAck(ids, platform, shownAt), NotificationAck.serializer(), JsonObject.serializer())

    /**
     * The assistant rings the person (brain-assist docs/operate/urgent-call.md): what this phone tells the server about a call it was
     * rung for, `answered`, `declined` or `missed`. 404 `urgent_call.not_found` = not this person's or not a call; 409 = it had expired.
     */
    suspend fun urgentCallResult(callId: String, outcome: String): JsonObject {
        require(io.github.enricof64.eri.shared.push.UrgentCall.validId(callId)) { "bad call id" }
        return postJson("/v1/app/urgent-call/$callId/result", UrgentCallResultBody(outcome), UrgentCallResultBody.serializer(), JsonObject.serializer())
    }

    /**
     * The assistant phones the person's ERI Phone (SPEC 1006): what this phone tells the server about a ring it did NOT answer,
     * `declined` or `missed`. (An answer is not reported here: opening the voice socket with `hello.call_id` is the answer.)
     */
    suspend fun assistantCallResult(callId: String, outcome: String): JsonObject {
        require(io.github.enricof64.eri.shared.push.AssistantCalls.validId(callId)) { "bad call id" }
        return postJson("/v1/app/assistant-call/$callId/result", UrgentCallResultBody(outcome), UrgentCallResultBody.serializer(), JsonObject.serializer())
    }

    /** The person's urgent-call policy as the server applies it (quiet hours, daily limit, cooldown). 404 `urgent_call.off` = the server has the feature off. */
    suspend fun urgentCallSettings(): JsonObject = getJson("/v1/app/urgent-call/settings", JsonObject.serializer())

    /** SPEC §775: the answer of a check-in notification button (`yes`, `no`, `snooze`), without opening the app. [id] is a checked `[A-Za-z0-9_-]` id. */
    suspend fun answerCheckin(id: String, answer: String): JsonObject =
        postJson("/v1/checkins/$id/answer", CheckinAnswer(answer), CheckinAnswer.serializer(), JsonObject.serializer())

    /** SPEC §460: registers the APNs token of this iPhone app (501 when the server has no Apple key). */
    suspend fun registerApns(body: ApnsRegistration): JsonObject =
        postJson("/v1/app/push/apns/register", body, ApnsRegistration.serializer(), JsonObject.serializer())

    suspend fun unregisterApns(body: ApnsUnregistration): JsonObject =
        decode(call {
            http.delete("$baseUrl/v1/app/push/apns/register") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(ApnsUnregistration.serializer(), body))
            }
        }, JsonObject.serializer())

    /** Chiede al server una notifica di prova verso i dispositivi dell'utente. */
    suspend fun testPush(deviceId: String? = null, app: String? = null): PushSendResult =
        postJson("/v1/app/push/test", PushTestRequest(deviceId, app), PushTestRequest.serializer(), PushSendResult.serializer())

    /**
     * Health of THIS phone's registration (token revoked, registered with
     * another token, deliveries failing): `healthy=false` → re-register.
     */
    suspend fun pushStatus(deviceId: String, app: String? = null): PushStatus =
        getJson("/v1/app/push/status", PushStatus.serializer()) {
            parameter("device_id", deviceId)
            if (app != null) parameter("app", app)
        }

    // ── messaging AI (ERI Messaggi, roadmap items 5+7) ───────────────────────

    /**
     * On-demand voice-note transcript (roadmap item 5): `POST /v1/messaging/transcribe`,
     * multipart. [eventId] is the message's own Matrix event id — sent as a QUERY parameter via
     * [parameter], never concatenated into the path: a real event id contains `$`/`/`/`+`/`=`,
     * which [HttpRequestBuilder.parameter] encodes correctly and a hand-built path string would
     * not. Cached server-side by (profile, event_id, content hash) — safe to call again on a
     * re-tap of the same bubble. 422 `audio.empty`, 413 `audio.too_large` (~25MB), 502
     * `stt.unreachable`/`stt.error` all surface as a [BrainApiException] with that `code`.
     */
    suspend fun transcribeMessage(eventId: String, audio: ByteArray, mime: String, fileName: String, lang: String? = "it"): String =
        decode(call {
            http.submitFormWithBinaryData(
                url = "$baseUrl/v1/messaging/transcribe",
                formData = formData {
                    lang?.takeIf { it.isNotBlank() }?.let { append("lang", it) }
                    append("audio", audio, Headers.build {
                        append(HttpHeaders.ContentType, mime)
                        append(HttpHeaders.ContentDisposition, "filename=\"${multipartName(fileName)}\"")
                    })
                },
            ) { auth(); parameter("event_id", eventId) }
        }, Transcript.serializer()).text

    /**
     * On-demand 1-3 sentence Italian summary (roadmap item 5) of either a long text message's own
     * body, or a transcript [transcribeMessage] already returned — caller's choice, both go
     * through this one endpoint: `POST /v1/messaging/summarize`, [eventId] again as a query
     * parameter. The server never errors on an LLM failure (always 200, with a truncated-text
     * fallback) — only 422 `text.empty` for blank [text], which the caller should simply avoid
     * sending in the first place.
     */
    suspend fun summarizeMessage(eventId: String, text: String): String = decode(call {
        http.post("$baseUrl/v1/messaging/summarize") {
            auth()
            parameter("event_id", eventId)
            contentType(ContentType.Application.Json)
            setBody(BrainJson.encodeToString(MessageSummaryRequest.serializer(), MessageSummaryRequest(text)))
        }
    }, MessageSummaryResponse.serializer()).summary

    /**
     * Roadmap item 7: rooms the owner hasn't replied to, oldest-first, already capped at 5 server-
     * side — a plain JSON array, unlike every other list on this client (`extractList`/[getList]
     * exist because most brain-assist list endpoints wrap theirs in an object key; this one does
     * not). 403 `scope.primary_only` on a non-primary profile and 503
     * `messaging.matrix_not_configured`/`messaging.owner_not_configured` on a misconfigured
     * server both surface as a [BrainApiException] with that `code` — neither is a network
     * problem, so [BrainApiException.isNetwork] stays false for both.
     */
    suspend fun pendingReplies(): List<PendingReply> =
        getJson("/v1/messaging/pending-replies", ListSerializer(PendingReply.serializer()))

    // ── GIFs (ERI Messaggi): proxied by brain-assist, the phone never talks to the provider ──

    /** Whether the server has GIF search configured: `GET /v1/gifs/status` is 200 when it is, 501 (or 404 on a
     * server that predates it) when not — then the app hides its GIF button. Any other failure is thrown. */
    suspend fun gifsAvailable(): Boolean = try {
        call { http.get("$baseUrl/v1/gifs/status") { auth() } }
        true
    } catch (e: BrainApiException) {
        if (e.status == 404 || e.status == 501) false else throw e
    }

    /** The GIF feature's status (`server_upload`: the server can upload a picked GIF itself), or `null` when it is off. */
    suspend fun gifsStatus(): GifStatus? = try {
        getJson("/v1/gifs/status", GifStatus.serializer())
    } catch (e: BrainApiException) {
        if (e.status == 404 || e.status == 501) null else throw e
    }

    /** `POST /v1/gifs/upload`: the server downloads the GIF at [path] and uploads it to the homeserver (SPEC §708). */
    suspend fun gifUpload(path: String): GifUploaded =
        postJson("/v1/gifs/upload", GifUploadRequest(path), GifUploadRequest.serializer(), GifUploaded.serializer())

    suspend fun gifsSearch(query: String, page: Int = 1): GifPage =
        getJson("/v1/gifs/search", GifPage.serializer()) { parameter("q", query); parameter("page", page) }

    suspend fun gifsTrending(page: Int = 1): GifPage =
        getJson("/v1/gifs/trending", GifPage.serializer()) { parameter("page", page) }

    /** A GIF (or its preview) through the server's own proxy; only `/v1/gifs/media/…` paths are accepted. */
    suspend fun gifBytes(path: String): ByteArray {
        require(path.startsWith("/v1/gifs/media/")) { "not a GIF proxy path" }
        return call { http.get("$baseUrl$path") { auth() } }.body()
    }

    // ── chat assist panel (Riassunto / Chiedi a ERI / Bozza di risposta) ─────

    /** "Riassumi": `POST /v1/messaging/chat-summary`. Same narrow, tool-less, always-200 shape as
     * [summarizeMessage] — fast, no special loading UI needed beyond the normal one. */
    suspend fun chatSummary(messages: List<ChatAssistMessage>): String =
        postJson("/v1/messaging/chat-summary", ChatSummaryRequest(messages), ChatSummaryRequest.serializer(), ChatSummaryResponse.serializer()).summary

    /**
     * "Chiedi a ERI": `POST /v1/messaging/chat-ask`. A real tool-using turn —
     * `messaging.py`'s own doc measures ~57s for one. [brainHttpClient]'s 90s default timeout
     * already covers that; the caller still needs its own loading/progress state (this is not
     * made to look instant at this layer).
     */
    suspend fun chatAsk(messages: List<ChatAssistMessage>, question: String): String =
        postJson("/v1/messaging/chat-ask", ChatAskRequest(messages, question), ChatAskRequest.serializer(), ChatAskResponse.serializer()).answer

    /** "Bozza di risposta": `POST /v1/messaging/chat-draft-reply`, same ~57s latency as [chatAsk].
     * [instruction] is optional steering text. Returns TEXT ONLY — the caller decides whether/when
     * to load it into the composer; this never sends anything. */
    suspend fun chatDraftReply(messages: List<ChatAssistMessage>, instruction: String? = null): String =
        postJson(
            "/v1/messaging/chat-draft-reply", ChatDraftReplyRequest(messages, instruction),
            ChatDraftReplyRequest.serializer(), ChatDraftReplyResponse.serializer(),
        ).draft

    /**
     * Inbox-wide "Chiedi a ERI" (header orb panel): `POST /v1/messaging/inbox-ask`. [chatAsk]'s
     * sibling for a question that spans several pending conversations instead of one open
     * room — no `messages` to upload here, the server gathers its own context across the same
     * overdue rooms [pendingReplies] already surfaces. Same ~57s real-turn latency, same
     * [brainHttpClient] 90s timeout covering it, same 403 `scope.primary_only` (single Matrix
     * account, primary-user-only — see `messaging.py`'s own doc) as [pendingReplies].
     */
    suspend fun inboxAsk(question: String): String =
        postJson("/v1/messaging/inbox-ask", InboxAskRequest(question), InboxAskRequest.serializer(), InboxAskResponse.serializer()).answer

    /**
     * #268 follow-up: `GET /v1/messaging/preferred-login?room_id=`. Only ever called for a room
     * already known to be bridged on more than one of the owner's own accounts
     * ([combinedAccountLabel]'s doc in app-messaggi) — resolves which one mautrix-whatsapp is
     * actually sending through right now, instead of showing both. [roomId] goes through
     * [HttpRequestBuilder.parameter] (same reasoning as [transcribeMessage]'s own `event_id`: a
     * real Matrix room id contains `!`/`:`, which that encodes correctly and a hand-built path
     * would not). 403 `scope.primary_only` (single Matrix account, primary-user-only — same as
     * [pendingReplies]) surfaces as a [BrainApiException]; the caller (app-messaggi) treats THAT,
     * any other thrown exception, AND every [PreferredLoginResult.status] other than `"set"` the
     * same way: fall back to the honest combined label, never assert one.
     */
    suspend fun preferredLogin(roomId: String): PreferredLoginResult =
        getJson("/v1/messaging/preferred-login", PreferredLoginResult.serializer()) { parameter("room_id", roomId) }

    // ── SMS read from the phone, copied to the person's own server (SPEC §360.7) ──

    /** `POST /v1/messaging/phone-sms`: at most 200 messages per call; idempotent, so a batch that
     * was interrupted can simply be sent again. */
    suspend fun phoneSmsBatch(messages: List<PhoneSmsItem>): PhoneSmsBatchResult =
        postJson("/v1/messaging/phone-sms", PhoneSmsBatchRequest(messages), PhoneSmsBatchRequest.serializer(), PhoneSmsBatchResult.serializer())

    suspend fun phoneSmsStatus(): PhoneSmsStatus = getJson("/v1/messaging/phone-sms/status", PhoneSmsStatus.serializer())

    /** Right to erasure: deletes every phone SMS the server holds for this profile. */
    suspend fun phoneSmsErase(): PhoneSmsErased =
        decode(call { http.delete("$baseUrl/v1/messaging/phone-sms") { auth() } }, PhoneSmsErased.serializer())

    // ── calendar card (SPEC §361) ───────────────────────────────────────────

    /** `POST /v1/proactive/schedule-card`: the last gated messages of ONE chat -> a card or none. */
    suspend fun scheduleCard(req: ScheduleCardRequest): ScheduleCardResponse =
        postJson("/v1/proactive/schedule-card", req, ScheduleCardRequest.serializer(), ScheduleCardResponse.serializer())

    /** The person's tap: creates the event (in the calendar of the edit, else the card's). Returns its uid. */
    suspend fun acceptScheduleCard(id: String, edit: ScheduleEventEdit): String =
        postJson("/v1/proactive/events/$id/accept", ScheduleAcceptRequest(true, edit), ScheduleAcceptRequest.serializer(), JsonObject.serializer())
            .let { ((it["event"] as? JsonObject)?.get("action") as? JsonObject)?.get("event_uid")?.let { u -> (u as? JsonPrimitive)?.content } ?: "" }

    /** `POST /v1/proactive/message-card` (SPEC §362.7): the other cards of ONE chat; asked only when [scheduleCard] gave none. */
    suspend fun messageCard(req: ScheduleCardRequest): SuggestionResponse =
        postJson("/v1/proactive/message-card", req, ScheduleCardRequest.serializer(), SuggestionResponse.serializer())

    /** The person's tap on a suggestion: runs it with the (edited) [fields]. Returns the uid of what it created, if any. */
    suspend fun acceptSuggestion(id: String, fields: Map<String, String>): SuggestionAccepted =
        postJson("/v1/proactive/events/$id/accept", SuggestionAcceptRequest(true, fields), SuggestionAcceptRequest.serializer(), JsonObject.serializer())
            .let {
                val a = (it["event"] as? JsonObject)?.get("action") as? JsonObject
                SuggestionAccepted(
                    eventUid = (a?.get("event_uid") as? JsonPrimitive)?.content.orEmpty(),
                    undoable = (a?.get("undoable") as? JsonPrimitive)?.content != "false",
                )
            }

    /** «Completa con ERI» (SPEC §362.6): address and public contact details for a place name. Creates nothing. */
    suspend fun enrichScheduleCard(id: String, query: String): ScheduleEnrichResponse =
        postJson("/v1/proactive/events/$id/enrich", ScheduleEnrichRequest(query), ScheduleEnrichRequest.serializer(), ScheduleEnrichResponse.serializer())

    suspend fun dismissScheduleCard(id: String) {
        postJson("/v1/proactive/events/$id/dismiss", JsonObject(emptyMap()), JsonObject.serializer(), JsonObject.serializer())
    }

    suspend fun undoScheduleCard(id: String) {
        postJson("/v1/proactive/events/$id/undo", JsonObject(emptyMap()), JsonObject.serializer(), JsonObject.serializer())
    }

    /** `GET /v1/proactive/prefs`, only what the Messaggi switches need. */
    suspend fun messagesProactive(): MessagesProactivePrefs =
        getJson("/v1/proactive/prefs", MessagesProactivePrefs.serializer())

    /** `PUT /v1/proactive/prefs` with a partial body. */
    suspend fun putProactivePrefs(patch: JsonObject): MessagesProactivePrefs =
        decode(call { http.put("$baseUrl/v1/proactive/prefs") { auth(); contentType(ContentType.Application.Json); setBody(BrainJson.encodeToString(JsonObject.serializer(), patch)) } }, MessagesProactivePrefs.serializer())

    /** `GET /v1/messaging/bridge-status`: is the Google Messages (SMS/RCS) bridge still paired?
     * Primary-profile only (403 `scope.primary_only` otherwise), like [pendingReplies]. */
    suspend fun messagingBridgeStatus(): BridgeStatus =
        getJson("/v1/messaging/bridge-status", BridgeStatus.serializer())

    // Re-link relay (EXPERIMENT, SPEC §352). Same owner-only gate as [messagingBridgeStatus].
    suspend fun bridgeRelinkStart(): BridgeRelinkStep = relink("start", BridgeRelinkRequest())

    /** Sends the Google cookies ONCE ([raw] = the `Cookie` header the WebView holds, or whatever
     * the owner pasted). Never log or retain [raw]. */
    suspend fun bridgeRelinkCookies(flow: String, raw: String): BridgeRelinkStep =
        relink("cookies", BridgeRelinkRequest(flow = flow, raw = raw))

    /** Long poll (the server waits up to ~80 s for the emoji tap): `done` or `pending` (ask again). */
    suspend fun bridgeRelinkWait(flow: String): BridgeRelinkStep = relink("wait", BridgeRelinkRequest(flow = flow))

    suspend fun bridgeRelinkCancel(flow: String) {
        relink("cancel", BridgeRelinkRequest(flow = flow))
    }

    private suspend fun relink(action: String, body: BridgeRelinkRequest): BridgeRelinkStep =
        postJson("/v1/messaging/bridge-relink/$action", body, BridgeRelinkRequest.serializer(), BridgeRelinkStep.serializer())

    // Bridges: status and guided login (SPEC §719). Same owner-only gate as [messagingBridgeStatus].
    /** `GET /v1/messaging/bridges`: the bridges this server offers (empty when none is configured). */
    suspend fun messagingBridges(): List<BridgeInfo> = getJson("/v1/messaging/bridges", BridgeList.serializer()).bridges

    suspend fun bridgeLoginStart(bridgeId: String, method: String): BridgeLoginStep =
        bridgeLogin(bridgeId, "login/start", BridgeLoginRequest(method = method))

    /** Sends what the owner typed (or the WebView's cookies as [raw]) ONCE. Never log or retain it. */
    suspend fun bridgeLoginStep(bridgeId: String, flow: String, values: Map<String, String>? = null, raw: String? = null): BridgeLoginStep =
        bridgeLogin(bridgeId, "login/step", BridgeLoginRequest(flow = flow, values = values, raw = raw))

    /** Long poll (<= ~80 s) while the owner approves elsewhere: `done`, `pending` (ask again) or a next step. */
    suspend fun bridgeLoginWait(bridgeId: String, flow: String): BridgeLoginStep =
        bridgeLogin(bridgeId, "login/wait", BridgeLoginRequest(flow = flow))

    suspend fun bridgeLoginCancel(bridgeId: String, flow: String) {
        bridgeLogin(bridgeId, "login/cancel", BridgeLoginRequest(flow = flow))
    }

    /** Unlinks the owner's account on the bridge (the account on the other side is untouched). */
    suspend fun bridgeLogout(bridgeId: String) {
        bridgeLogin(bridgeId, "logout", BridgeLoginRequest(confirm = true))
    }

    private suspend fun bridgeLogin(bridgeId: String, action: String, body: BridgeLoginRequest): BridgeLoginStep {
        require(bridgeId.isNotEmpty() && bridgeId.all { it.isLetterOrDigit() || it == '-' || it == '_' }) { "bad bridge id" }
        return postJson("/v1/messaging/bridges/$bridgeId/$action", body, BridgeLoginRequest.serializer(), BridgeLoginStep.serializer())
    }

    // ── meccanica ───────────────────────────────────────────────────────────

    private suspend fun <T> getJson(
        path: String,
        ser: KSerializer<T>,
        block: HttpRequestBuilder.() -> Unit = {},
    ): T = decode(call { http.get("$baseUrl$path") { auth(); block() } }, ser)

    private suspend fun <B, T> postJson(path: String, body: B, bodySer: KSerializer<B>, ser: KSerializer<T>): T =
        decode(call {
            http.post("$baseUrl$path") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(bodySer, body))
            }
        }, ser)

    private suspend fun <T> getList(
        path: String,
        ser: KSerializer<T>,
        vararg keys: String,
        block: HttpRequestBuilder.() -> Unit = {},
    ): List<T> {
        val el = getJson(path, JsonElement.serializer(), block)
        val arr = extractList(el, *keys)
        return try {
            BrainJson.decodeFromJsonElement(ListSerializer(ser), arr)
        } catch (e: Exception) {
            throw BrainApiException(200, "decode", "Risposta di $path in un formato inatteso: ${e.message}", e)
        }
    }

    private fun HttpRequestBuilder.auth() { if (token.isNotEmpty()) bearerAuth(token) }

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "errore di rete", e)
        }
        if (!resp.status.isSuccess()) {
            val text = runCatching { resp.bodyAsText() }.getOrDefault("")
            val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
            throw BrainApiException(
                status = resp.status.value,
                code = detail?.code ?: "http_${resp.status.value}",
                message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
            )
        }
        return resp
    }

    private suspend fun <T> decode(resp: HttpResponse, ser: KSerializer<T>): T {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(ser, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Risposta in un formato inatteso: ${e.message}", e)
        }
    }
}

/** Nome del file dentro `Content-Disposition`: niente virgolette né a capo (il resto passa in UTF-8). */
internal fun multipartName(name: String): String =
    name.replace(Regex("[\"\\\\\r\n]"), "_").ifBlank { "file" }

@kotlinx.serialization.Serializable
data class UrgentCallResultBody(val outcome: String)

@kotlinx.serialization.Serializable
data class PairingRedeemIn(val code: String)

/** What `POST /v1/app/pair` returns: the token, shown to this phone only, once. */
@kotlinx.serialization.Serializable
data class PairingRedeemed(
    val token: String,
    /** The token's name in eri-brain-api (`app-alice-pixel`). */
    val name: String? = null,
    /** The label the dashboard suggested for the profile («Alice · Pixel»). */
    val label: String? = null,
) {
    override fun toString(): String = "PairingRedeemed(token=${token.take(10)}…, name=$name, label=$label)"
}
