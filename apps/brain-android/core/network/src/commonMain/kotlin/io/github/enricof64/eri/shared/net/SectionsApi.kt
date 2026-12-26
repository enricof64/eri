// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.AlertChat
import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.model.BatchRequest
import io.github.enricof64.eri.shared.model.BatchResponse
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalList
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.CallList
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.shared.model.CallerContactCreate
import io.github.enricof64.eri.shared.model.CallerContactCreated
import io.github.enricof64.eri.shared.model.CallerIndexResponse
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.shared.model.Birthdays
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactNoteCreate
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.CurrentLocation
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.FileSearch
import io.github.enricof64.eri.shared.model.InboxCountResult
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.InboxReadResult
import io.github.enricof64.eri.shared.model.InboxUnread
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.model.IntegrationsParser
import io.github.enricof64.eri.shared.model.GraphEntity
import io.github.enricof64.eri.shared.model.GraphSearch
import io.github.enricof64.eri.shared.model.JournalAudioResult
import io.github.enricof64.eri.shared.model.JournalCreate
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.LocationSharing
import io.github.enricof64.eri.shared.model.LocationSharingUpdate
import io.github.enricof64.eri.shared.model.LocationTrack
import io.github.enricof64.eri.shared.model.MemoryAdd
import io.github.enricof64.eri.shared.model.MemoryFacets
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryPatch
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.shared.model.MemoryReview
import io.github.enricof64.eri.shared.model.UseDocument
import io.github.enricof64.eri.shared.model.PhotoDays
import io.github.enricof64.eri.shared.model.PhotosOfDay
import io.github.enricof64.eri.shared.model.SystemParser
import io.github.enricof64.eri.shared.model.SystemStatus
import io.github.enricof64.eri.shared.model.TaskCreate
import io.github.enricof64.eri.shared.model.TaskProject
import io.github.enricof64.eri.shared.model.TaskUpdate
import io.github.enricof64.eri.shared.model.extractList
import io.github.enricof64.eri.shared.news.NewsFeedbackResult
import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsPrefs
import io.github.enricof64.eri.shared.news.NewsRefreshResult
import io.github.enricof64.eri.shared.news.NewsStatus
import io.github.enricof64.eri.shared.news.NewsStory
import io.github.enricof64.eri.shared.news.NewsSubtopicsUpdate
import kotlinx.serialization.Serializable
import io.ktor.client.HttpClient
import io.ktor.client.plugins.timeout
import io.ktor.client.request.HttpRequestBuilder
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.delete
import io.ktor.client.request.forms.formData
import io.ktor.client.request.forms.submitFormWithBinaryData
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.parameter
import io.ktor.client.request.patch
import io.ktor.client.request.post
import io.ktor.client.request.preparePost
import io.ktor.client.request.put
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsChannel
import io.ktor.client.statement.bodyAsText
import io.ktor.client.statement.readRawBytes
import io.ktor.http.ContentType
import io.ktor.http.Headers
import io.ktor.http.HttpHeaders
import io.ktor.http.contentType
import io.ktor.http.encodeURLPathPart
import io.ktor.http.isSuccess
import io.ktor.utils.io.readAvailable
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/** Request body for news feedback */
@Serializable
private data class NewsFeedbackRequest(val action: String)

/**
 * Client delle sezioni dell'app (Memorie, Diario, Documenti, Task, Contatti,
 * Mappa + Foto, Grafo, Sistema) — SPEC §1.2, aggiunte del 2026-10-06 sera.
 *
 * Classe a parte rispetto a [BrainApi] (stesso host, stesso token, stessa
 * gestione degli errori in [BrainApiException]): le sezioni crescono per
 * conto loro senza toccare il client dell'Assist.
 */
class SectionsApi(
    serverUrl: String,
    private val token: String,
    private val http: HttpClient,
    /**
     * The work space this client reads (SPEC §131): the Work shell's memory and
     * journal view names it; null = personal. It goes as `X-Brain-Space` only on
     * the per-space paths ([SpaceRules.secondBrainSendsHeader]).
     */
    private val space: String? = null,
) {
    val baseUrl: String = normalizeServerUrl(serverUrl)

    // ── Memorie ─────────────────────────────────────────────────────────────
    suspend fun memories(q: MemoryQuery): List<MemoryItem> =
        getList("/v1/app/memory-list", MemoryItem.serializer(), "results") {
            if (q.text.isNotBlank()) parameter("q", q.text.trim())
            q.userId?.let { parameter("user_id", it) }
            q.category?.let { parameter("category", it) }
            q.tag?.let { parameter("tag", it) }
            parameter("limit", q.limit)
        }

    suspend fun memoryFacets(userId: String? = null): MemoryFacets =
        getJson("/v1/app/memory-facets", MemoryFacets.serializer()) { userId?.let { parameter("user_id", it) } }

    suspend fun memory(id: String): MemoryItem = getJson("/v1/app/memories/${seg(id)}", MemoryItem.serializer())

    suspend fun addMemory(body: MemoryAdd): JsonElement =
        send("/v1/app/memories", Verb.POST, body, MemoryAdd.serializer(), JsonElement.serializer())

    suspend fun updateMemory(id: String, text: String, confirm: Boolean = false): JsonElement =
        send("/v1/app/memories/${seg(id)}", Verb.PATCH, MemoryPatch(text, confirm.takeIf { it }), MemoryPatch.serializer(), JsonElement.serializer())

    // SPEC §166: review — the same eri-brain-api actions the web «Memorie» tab uses
    suspend fun confirmMemory(id: String): JsonElement =
        decode(call { http.post("$baseUrl/v1/app/memories/${seg(id)}/confirm") { auth() } }, JsonElement.serializer())

    suspend fun useDocument(id: String, docId: String?): JsonElement =
        send("/v1/app/memories/${seg(id)}/use-document", Verb.POST, UseDocument(docId), UseDocument.serializer(), JsonElement.serializer())

    suspend fun memoryReview(userId: String? = null): MemoryReview =
        getJson("/v1/app/memory-review", MemoryReview.serializer()) { userId?.let { parameter("user_id", it) } }

    /** «Cosa so di te su X»: facts with provenance, checked against the documents on the topic. */
    suspend fun memoryAbout(q: String, userId: String? = null, limit: Int = 20): List<MemoryItem> =
        getList("/v1/app/memory-about", MemoryItem.serializer(), "results") {
            parameter("q", q.trim())
            userId?.let { parameter("user_id", it) }
            parameter("limit", limit)
        }

    suspend fun deleteMemory(id: String): JsonElement =
        decode(call { http.delete("$baseUrl/v1/app/memories/${seg(id)}") { auth() } }, JsonElement.serializer())

    // ── Diario ──────────────────────────────────────────────────────────────
    suspend fun journal(limit: Int = 60, userId: String? = null): List<JournalEntry> =
        getList("/v1/app/journal", JournalEntry.serializer(), "results") {
            parameter("limit", limit)
            userId?.let { parameter("user_id", it) }
        }

    suspend fun addJournal(body: JournalCreate): JsonElement =
        send("/v1/app/journal", Verb.POST, body, JournalCreate.serializer(), JsonElement.serializer())

    /** Diario vocale: l'audio (m4a/ogg/wav) va al server, che trascrive e analizza. */
    suspend fun addJournalAudio(
        audio: ByteArray,
        filename: String,
        mime: String,
        date: String? = null,
        analyze: Boolean = true,
    ): JournalAudioResult = decode(call {
        http.submitFormWithBinaryData(
            url = "$baseUrl/v1/app/journal/audio",
            formData = formData {
                append("audio", audio, Headers.build {
                    append(HttpHeaders.ContentType, mime)
                    append(HttpHeaders.ContentDisposition, "filename=\"${filename.replace("\"", "")}\"")
                })
                date?.let { append("date", it) }
                append("analyze", analyze.toString())
            },
        ) { auth() }
    }, JournalAudioResult.serializer())

    // ── Documenti ───────────────────────────────────────────────────────────
    suspend fun searchFiles(query: String, source: String? = null, limit: Int = 20): FileSearch =
        getJson("/v1/app/files/search", FileSearch.serializer()) {
            parameter("q", query.trim())
            source?.let { parameter("source", it) }
            parameter("limit", limit)
        }

    suspend fun file(docId: String, userId: String? = null, source: String? = null): FileDoc =
        getJson("/v1/app/files/doc", FileDoc.serializer()) {
            parameter("doc_id", docId)
            userId?.let { parameter("user_id", it) }
            source?.let { parameter("source", it) }
        }

    // ── Task ────────────────────────────────────────────────────────────────
    suspend fun tasks(done: Boolean = false): List<BrainTask> =
        getList("/v1/app/tasks", BrainTask.serializer(), "tasks") { parameter("done", done) }

    suspend fun taskProjects(): List<TaskProject> =
        getList("/v1/app/tasks/projects", TaskProject.serializer(), "projects")

    suspend fun addTask(body: TaskCreate): JsonElement =
        send("/v1/app/tasks", Verb.POST, body, TaskCreate.serializer(), JsonElement.serializer())

    suspend fun updateTask(id: String, body: TaskUpdate): JsonElement =
        send("/v1/app/tasks/${seg(id)}", Verb.POST, body, TaskUpdate.serializer(), JsonElement.serializer())

    // ── Contatti ────────────────────────────────────────────────────────────
    suspend fun contacts(query: String? = null, limit: Int = 100): List<ContactSummary> =
        getList("/v1/app/contacts", ContactSummary.serializer(), "contacts") {
            if (!query.isNullOrBlank()) parameter("q", query.trim())
            parameter("limit", limit)
        }

    suspend fun contact(id: String): ContactDetail = getJson("/v1/app/contacts/${seg(id)}", ContactDetail.serializer())

    suspend fun addContactNote(id: String, body: String): JsonElement =
        send("/v1/app/contacts/${seg(id)}/notes", Verb.POST, ContactNoteCreate(body), ContactNoteCreate.serializer(), JsonElement.serializer())

    suspend fun birthdays(days: Int = 30): Birthdays =
        getJson("/v1/app/birthdays", Birthdays.serializer()) { parameter("days", days) }

    // ── Mappa + foto ────────────────────────────────────────────────────────
    suspend fun currentLocation(): CurrentLocation = getJson("/v1/app/location/current", CurrentLocation.serializer())

    suspend fun track(from: String, to: String, maxPoints: Int = 4000): LocationTrack =
        getJson("/v1/app/location/points", LocationTrack.serializer()) {
            parameter("from", from); parameter("to", to); parameter("max_points", maxPoints)
        }

    /** Consenso alla condivisione della MIA posizione con la famiglia. */
    suspend fun locationSharing(): LocationSharing =
        getJson("/v1/app/location/sharing", LocationSharing.serializer())

    suspend fun setLocationSharing(body: LocationSharingUpdate): LocationSharing =
        send("/v1/app/location/sharing", Verb.PUT, body, LocationSharingUpdate.serializer(), LocationSharing.serializer())

    suspend fun photoDays(limit: Int = 120): PhotoDays =
        getJson("/v1/app/photos/days", PhotoDays.serializer()) { parameter("limit", limit) }

    suspend fun photosOfDay(date: String): PhotosOfDay = getJson("/v1/app/photos/day/${seg(date)}", PhotosOfDay.serializer())

    /** Miniatura (byte JPEG/WebP) via proxy: la chiave Immich non arriva mai al telefono. */
    suspend fun photoThumb(id: String, preview: Boolean = false): ByteArray = call {
        http.get("$baseUrl/v1/app/photos/thumb/${seg(id)}") {
            auth()
            parameter("size", if (preview) "preview" else "thumbnail")
        }
    }.readRawBytes()

    // ── Grafo ───────────────────────────────────────────────────────────────
    suspend fun graphSearch(q: String, limit: Int = 40): GraphSearch =
        getJson("/v1/app/graph/search", GraphSearch.serializer()) { parameter("q", q.trim()); parameter("limit", limit) }

    suspend fun graphEntity(name: String, limit: Int = 30): GraphEntity =
        getJson("/v1/app/graph/entity", GraphEntity.serializer()) { parameter("name", name); parameter("limit", limit) }

    // ── Sistema ─────────────────────────────────────────────────────────────
    suspend fun system(): SystemStatus = SystemParser.parse(getJson("/v1/app/system", JsonObject.serializer()))

    suspend fun integrations(): Integrations = IntegrationsParser.parse(getJson("/v1/integrations", JsonObject.serializer()))

    // ── Servizi (2026-10-07): Finanza, Salute, Wiki, Meteo, Calendario ──────
    /** Patrimonio e conti; con `historyDays` > 0 anche l'andamento (più lento: ~14 chiamate a Wealthfolio, in cache 15 min). */
    suspend fun finance(historyDays: Int = 180): io.github.enricof64.eri.shared.model.Finance =
        getJson("/v1/app/finance", io.github.enricof64.eri.shared.model.Finance.serializer()) { parameter("history_days", historyDays) }

    suspend fun health(limit: Int = 30): io.github.enricof64.eri.shared.model.Health =
        getJson("/v1/app/health", io.github.enricof64.eri.shared.model.Health.serializer()) { parameter("limit", limit) }

    suspend fun wikiNotebooks(): List<io.github.enricof64.eri.shared.model.WikiNotebook> =
        getJson("/v1/app/wiki/notebooks", io.github.enricof64.eri.shared.model.WikiNotebooks.serializer()).notebooks

    suspend fun wikiDocs(notebook: String, path: String = "/"): io.github.enricof64.eri.shared.model.WikiDocs =
        getJson("/v1/app/wiki/docs", io.github.enricof64.eri.shared.model.WikiDocs.serializer()) {
            parameter("notebook", notebook); parameter("path", path)
        }

    suspend fun wikiSearch(q: String, limit: Int = 25): io.github.enricof64.eri.shared.model.WikiSearch =
        getJson("/v1/app/wiki/search", io.github.enricof64.eri.shared.model.WikiSearch.serializer()) {
            parameter("q", q.trim()); parameter("limit", limit)
        }

    suspend fun wikiDoc(id: String): io.github.enricof64.eri.shared.model.WikiDoc =
        getJson("/v1/app/wiki/doc/${seg(id)}", io.github.enricof64.eri.shared.model.WikiDoc.serializer())

    /** Meteo: senza coordinate il server usa l'ultima posizione nota (o casa). */
    suspend fun weather(lat: Double? = null, lon: Double? = null): io.github.enricof64.eri.shared.model.Weather =
        getJson("/v1/app/weather", io.github.enricof64.eri.shared.model.Weather.serializer()) {
            if (lat != null && lon != null) { parameter("lat", lat); parameter("lon", lon) }
        }

    /**
     * Lock screen (SPEC §850.5): one question for the server's closed, read-only toolset. [categories] are the
     * ones the person allowed from the lock screen; the server can only narrow them further.
     */
    suspend fun lockedAsk(question: String, categories: List<String>): LockedAskResult =
        send("/v1/app/locked-ask", Verb.POST, LockedAskBody(question, categories), LockedAskBody.serializer(), LockedAskResult.serializer())

    /**
     * Lock screen: a GENERAL question, no voice proof. The server answers with a fixed read-only tool set and a prompt
     * with no persona, no owner name and no personal data (`/v1/app/locked-general`); an older server answers 404, which
     * the caller treats as "unlock".
     */
    suspend fun lockedGeneral(question: String): LockedAskResult =
        send("/v1/app/locked-general", Verb.POST, LockedGeneralBody(question), LockedGeneralBody.serializer(), LockedAskResult.serializer())

    // ── Voice test sessions (SPEC §850.7): while the test switch is on ───────────
    /** One recorded test file (`voce-YYYYMMDD-HHMMSS.wav` or `.log.txt`): raw bytes, the name in `X-File-Name`. */
    suspend fun voiceTestUpload(name: String, bytes: ByteArray): VoiceTestUploaded =
        decode(call {
            http.post("$baseUrl/v1/app/voice-test/files") {
                auth()
                header("X-File-Name", name)
                contentType(ContentType.Application.OctetStream)
                setBody(bytes)
                timeout { requestTimeoutMillis = 10 * 60_000L; socketTimeoutMillis = 10 * 60_000L }
            }
        }, VoiceTestUploaded.serializer())

    suspend fun voiceTestList(): VoiceTestList =
        getJson("/v1/app/voice-test/files", VoiceTestList.serializer())

    suspend fun voiceTestDelete(name: String) {
        call { http.delete("$baseUrl/v1/app/voice-test/files/${seg(name)}") { auth() } }
    }

    /**
     * Voice profile (SPEC §850.6): the caller's own, one per person, shared by all of their devices. Embeddings only.
     * Null when the server has none (404).
     */
    suspend fun voiceProfile(): VoiceProfileGot? = try {
        getJson("/v1/app/voice-profile", VoiceProfileGot.serializer())
    } catch (e: BrainApiException) {
        if (e.status == 404) null else throw e
    }

    /** Uploads the profile; the server merges by language (newest wins) unless [replace], and returns the result. */
    suspend fun putVoiceProfile(profile: VoiceProfileWire, replace: Boolean = false): VoiceProfileGot =
        send("/v1/app/voice-profile", Verb.PUT, VoiceProfilePut(profile, replace), VoiceProfilePut.serializer(), VoiceProfileGot.serializer())

    /** Deletes the profile on the server for good. */
    suspend fun deleteVoiceProfile(): JsonElement =
        decode(call { http.delete("$baseUrl/v1/app/voice-profile") { auth() } }, JsonElement.serializer())

    // ── Voice profile document + wake-word spec (docs/dev/voice-profile.md) ──

    /**
     * The person's whole voice profile. With [since] (the version the device already has) the server answers
     * 304 when nothing changed. 404 = nothing stored, with the counter in `X-Voice-Profile-Version`.
     */
    suspend fun voiceProfileDoc(since: Long? = null): VoiceProfileRead {
        val resp = rawCall { http.get("$baseUrl/v1/me/voice-profile") { auth(); if (since != null && since > 0) parameter("since", since) } }
        return when (resp.status.value) {
            304 -> VoiceProfileRead.NotModified(since ?: 0)
            404 -> VoiceProfileRead.None(resp.headers["X-Voice-Profile-Version"]?.toLongOrNull() ?: 0)
            in 200..299 -> VoiceProfileRead.Doc(decode(resp, VoiceProfileDoc.serializer()))
            else -> throw failure(resp)
        }
    }

    /**
     * Replaces (or, with null, removes) ONLY the wake-word half; the speaker half is not named in the body,
     * so it is left alone. [ifMatchVersion] makes the write fail with 412 `voice_profile.version` when another
     * device wrote first.
     */
    suspend fun putWakeWordHalf(wake: WakeWordWire?, ifMatchVersion: Long?): VoiceProfileDoc {
        val body = kotlinx.serialization.json.buildJsonObject {
            put("wakeWord", if (wake == null) kotlinx.serialization.json.JsonNull else BrainJson.encodeToJsonElement(WakeWordWire.serializer(), wake))
        }
        return decode(call {
            http.put("$baseUrl/v1/me/voice-profile") {
                auth()
                if (ifMatchVersion != null && ifMatchVersion > 0) header("If-Match", "\"v$ifMatchVersion\"")
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(JsonElement.serializer(), body))
            }
        }, VoiceProfileDoc.serializer())
    }

    /** The keyword spec for the caller's assistant name, or for the candidate [name] (preview). */
    suspend fun wakeWordSpec(name: String? = null): WakeWordSpecWire =
        getJson("/v1/me/wake-word", WakeWordSpecWire.serializer()) { if (name != null) parameter("name", name) }

    /** Eventi fra `from` e `to` (ISO), ricorrenze già espanse dal server. */
    suspend fun calendar(from: String, to: String): io.github.enricof64.eri.shared.model.CalendarRange =
        getJson("/v1/app/calendar", io.github.enricof64.eri.shared.model.CalendarRange.serializer()) {
            parameter("from", from); parameter("to", to)
        }

    // ── Chiamate (P7) ───────────────────────────────────────────────────────
    /** Indice numero → contatto per la scheda chiamante (offline). 503 `caller.index_unavailable` se il server non è pronto. */
    suspend fun callerIndex(userId: String? = null): CallerIndexResponse =
        getJson("/v1/app/caller/index", CallerIndexResponse.serializer()) { userId?.let { parameter("user_id", it) } }

    /** Scheda completa del chiamante (note, attività, task aperti, «l'ultima volta»). */
    suspend fun caller(number: String, userId: String? = null, timeoutMs: Long? = null): CallerInfo =
        getJson("/v1/app/caller", CallerInfo.serializer()) {
            parameter("number", number)
            userId?.let { parameter("user_id", it) }
            timeoutMs?.let { t -> timeout { requestTimeoutMillis = t; connectTimeoutMillis = t } }
        }

    /** ERI Telefono (SPEC §189.12): online lookup of an unknown number; 403 `caller.lookup_off` when the setting is off. */
    suspend fun callerLookup(number: String, timeoutMs: Long? = null): io.github.enricof64.eri.shared.model.CallerLookup =
        getJson("/v1/app/caller/lookup", io.github.enricof64.eri.shared.model.CallerLookup.serializer()) {
            parameter("number", number)
            timeoutMs?.let { t -> timeout { requestTimeoutMillis = t; connectTimeoutMillis = t } }
        }

    suspend fun createCallerContact(body: CallerContactCreate): CallerContactCreated =
        send("/v1/app/caller/contact", Verb.POST, body, CallerContactCreate.serializer(), CallerContactCreated.serializer())

    /**
     * Manda una registrazione (multipart). 202 = in coda, 200 con `duplicate` =
     * il server l'aveva già: per l'app sono entrambi «fatto».
     */
    suspend fun uploadCall(
        audio: ByteArray,
        filename: String,
        mime: String,
        direction: String,
        number: String?,
        timestamp: String,
        durationS: Double? = null,
    ): CallRecord = decode(call {
        http.submitFormWithBinaryData(
            url = "$baseUrl/v1/calls",
            formData = formData {
                append("file", audio, Headers.build {
                    append(HttpHeaders.ContentType, mime)
                    append(HttpHeaders.ContentDisposition, "filename=\"${filename.replace("\"", "")}\"")
                })
                append("filename", filename)
                append("direction", direction)
                number?.let { append("number", it) }
                append("timestamp", timestamp)
                durationS?.let { append("duration_s", it.toString()) }
            },
        ) {
            auth()
            // un'ora di audio su una rete lenta: il limite generale (90 s) non basta
            timeout { requestTimeoutMillis = 15 * 60_000L; socketTimeoutMillis = 120_000L }
        }
    }, CallRecord.serializer())

    /**
     * A note about a call (the after-call popup): [text] (typed or dictated) and/or an [audio] file the server
     * transcribes. [clientId] is the phone's own id for the note — the server answers 200 `duplicate` for a
     * repeat, so the outbox can retry freely.
     */
    suspend fun uploadCallNote(
        clientId: String,
        number: String?,
        direction: String,
        startedAt: String,
        durationS: Double? = null,
        mode: String = "typed",
        outcome: String? = null,
        text: String? = null,
        audio: ByteArray? = null,
        audioName: String = "note.m4a",
        audioMime: String = "audio/mp4",
    ): CallRecord = decode(call {
        http.submitFormWithBinaryData(
            url = "$baseUrl/v1/calls/notes",
            formData = formData {
                if (audio != null) append("file", audio, Headers.build {
                    append(HttpHeaders.ContentType, audioMime)
                    append(HttpHeaders.ContentDisposition, "filename=\"${audioName.replace("\"", "")}\"")
                })
                append("client_id", clientId)
                append("direction", direction)
                number?.let { append("number", it) }
                append("started_at", startedAt)
                append("mode", mode)
                outcome?.let { append("outcome", it) }
                text?.let { append("text", it) }
                durationS?.let { append("duration_s", it.toString()) }
            },
        ) {
            auth()
            timeout { requestTimeoutMillis = 5 * 60_000L; socketTimeoutMillis = 120_000L }
        }
    }, CallRecord.serializer())

    suspend fun calls(limit: Int = 50): List<CallRecord> =
        getJson("/v1/calls", CallList.serializer()) { parameter("limit", limit) }.calls

    suspend fun callDetail(id: String): CallRecord = getJson("/v1/calls/${seg(id)}", CallRecord.serializer())

    /** Annulla il salvataggio (nota/attività Monica e voce del diario tolte). */
    suspend fun undoCall(id: String): CallRecord =
        send("/v1/calls/${seg(id)}/undo", Verb.POST, JsonObject(emptyMap()), JsonObject.serializer(), CallRecord.serializer())

    suspend fun deleteCall(id: String): JsonElement =
        decode(call { http.delete("$baseUrl/v1/calls/${seg(id)}") { auth() } }, JsonElement.serializer())

    // ── Notifiche (archivio) ────────────────────────────────────────────────

    /** Una pagina dell'archivio, più recenti prima; `before` = `nextBefore` della pagina precedente. */
    suspend fun notifications(unread: Boolean = false, category: String? = null, before: Double? = null, limit: Int = 50): InboxPage =
        getJson("/v1/app/notifications", InboxPage.serializer()) {
            if (unread) parameter("unread", true)
            category?.let { parameter("category", it) }
            before?.let { parameter("before", it) }
            parameter("limit", limit)
        }

    /** The unread count; [app] (SPEC §792) = only the rows pushed to that app (`brain|chat|notes|tasks`): the iOS icon badge. */
    suspend fun notificationsUnread(app: String? = null): Int =
        getJson("/v1/app/notifications/unread-count", InboxUnread.serializer()) {
            app?.let { parameter("app", it) }
        }.unread

    suspend fun markNotificationRead(id: String): InboxReadResult =
        send("/v1/app/notifications/${seg(id)}/read", Verb.POST, JsonObject(emptyMap()), JsonObject.serializer(), InboxReadResult.serializer())

    suspend fun markAllNotificationsRead(): InboxCountResult =
        send("/v1/app/notifications/read-all", Verb.POST, JsonObject(emptyMap()), JsonObject.serializer(), InboxCountResult.serializer())

    /** «Riprendi in chat» (SPEC 705): opens (or reopens) the conversation of an infra alert, seeded server side. */
    suspend fun resumeAlertInChat(eventId: String): AlertChat =
        send("/v1/proactive/events/${seg(eventId)}/chat", Verb.POST, JsonObject(emptyMap()), JsonObject.serializer(), AlertChat.serializer())

    suspend fun deleteNotification(id: String): InboxCountResult =
        decode(call { http.delete("$baseUrl/v1/app/notifications/${seg(id)}") { auth() } }, InboxCountResult.serializer())

    // ── News (ERI News) ─────────────────────────────────────────────────────

    suspend fun newsStatus(): NewsStatus = getJson("/v1/news/status", NewsStatus.serializer())

    suspend fun newsItems(includeLow: Boolean = false, includeHidden: Boolean = false, section: String? = null, limit: Int = 100): NewsPage =
        getJson("/v1/news/items", NewsPage.serializer()) {
            if (includeLow) parameter("include_low", true)
            if (includeHidden) parameter("include_hidden", true)
            section?.let { parameter("section", it) }
            parameter("limit", limit)
        }

    suspend fun newsFeedback(id: Long, action: String): NewsStory? {
        return try {
            val result = send("/v1/news/items/$id/feedback", Verb.POST, NewsFeedbackRequest(action), NewsFeedbackRequest.serializer(), NewsFeedbackResult.serializer())
            result.story
        } catch (e: BrainApiException) {
            if (e.status == 404) null else throw e
        }
    }

    suspend fun newsPrefs(): NewsPrefs = getJson("/v1/news/prefs", NewsPrefs.serializer())

    suspend fun newsSetSubtopics(subtopics: Map<String, List<String>>): NewsPrefs =
        send("/v1/news/prefs", Verb.PUT, NewsSubtopicsUpdate(subtopics), NewsSubtopicsUpdate.serializer(), NewsPrefs.serializer())

    suspend fun newsRefresh(): NewsRefreshResult =
        send("/v1/news/refresh", Verb.POST, JsonObject(emptyMap()), JsonObject.serializer(), NewsRefreshResult.serializer())

    /** The story's image through the server (SPEC §100): the phone never contacts the image's site. */
    suspend fun newsImage(id: Long): ByteArray = call {
        http.get("$baseUrl/v1/news/image/$id") { auth() }
    }.readRawBytes()

    // ── Approvazioni delle azioni sul server (P9 ops) ───────────────────────

    /** Richieste del proprietario; `status = "pending"` per quelle da decidere. 403/503 se il profilo non approva. */
    suspend fun approvals(status: String? = null): ApprovalList =
        getJson("/v1/app/approvals", ApprovalList.serializer()) { status?.let { parameter("status", it) } }

    suspend fun approval(id: String): ApprovalRequest = getJson("/v1/app/approvals/${seg(id)}", ApprovalRequest.serializer())

    /** «Approva» / «Nega». Errori: 410 scaduta, 409 già decisa, 403 nonce/token, 404. */
    suspend fun decideApproval(id: String, decision: String, nonce: String, remember: Boolean = false): ApprovalRequest =
        send("/v1/app/approvals/${seg(id)}", Verb.POST, ApprovalDecision(decision, nonce, remember),
            ApprovalDecision.serializer(), ApprovalRequest.serializer())

    /** SPEC §312.2: a group decided in ONE call; the answer is always HTTP 200 with a result per item. 422/429 = the whole call refused. */
    suspend fun decideBatch(request: BatchRequest): BatchResponse =
        send("/v1/app/approvals/batch", Verb.POST, request, BatchRequest.serializer(), BatchResponse.serializer())

    /** SPEC §157.3: the card's picture (JPEG): ERI's browser with the element to click outlined. */
    suspend fun approvalImage(id: String): ByteArray = call {
        http.get("$baseUrl/v1/app/approvals/${seg(id)}/image") { auth() }
    }.readRawBytes()

    /**
     * One short piece of text in ERI's own voice (the server TTS the voice chat uses): PCM16 mono and its sample rate.
     * [text] must be at most 1500 characters; the per-message read aloud sends a sentence or two at a time.
     */
    suspend fun speech(text: String, lang: String? = null): SpeechClip {
        val resp = call {
            http.post("$baseUrl/v1/app/speech") {
                auth()
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(SpeechRequest.serializer(), SpeechRequest(text, lang)))
            }
        }
        val rate = resp.headers["X-Sample-Rate"]?.toIntOrNull() ?: 24_000
        return SpeechClip(resp.readRawBytes(), rate)
    }

    /**
     * Same as [speech], but the PCM arrives as the server makes it (SPEC §853.7): the first clip is out after the first sentence
     * is rendered, not after the whole piece, so the sound starts earlier. Every clip is whole 16-bit samples; the flow ends when
     * the server ends the body and fails like [speech] ([BrainApiException]) when the request or the body does.
     */
    fun speechStream(text: String, lang: String? = null): Flow<SpeechClip> = channelFlow {   // not `flow`: `execute` may resume on another dispatcher
        val stmt = http.preparePost("$baseUrl/v1/app/speech") {
            auth()
            contentType(ContentType.Application.Json)
            setBody(BrainJson.encodeToString(SpeechRequest.serializer(), SpeechRequest(text, lang)))
        }
        try {
            stmt.execute { resp ->
                if (!resp.status.isSuccess()) throw failure(resp)
                val rate = resp.headers["X-Sample-Rate"]?.toIntOrNull() ?: 24_000
                val ch = resp.bodyAsChannel()
                val buf = ByteArray(8192)
                var odd = -1   // a split sample: its first byte waits for the second
                while (true) {
                    val n = ch.readAvailable(buf)
                    if (n == -1) break
                    if (n == 0) continue
                    val head = if (odd >= 0) 1 else 0
                    val total = head + n
                    val out = ByteArray(total - total % 2)
                    if (head == 1) out[0] = odd.toByte()
                    buf.copyInto(out, head, 0, out.size - head)
                    odd = if (total % 2 == 1) buf[n - 1].toInt() and 0xFF else -1
                    if (out.isNotEmpty()) send(SpeechClip(out, rate))
                }
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "errore di rete", e)
        }
    }

    // ── meccanica (stessa di BrainApi) ──────────────────────────────────────
    private enum class Verb { POST, PATCH, PUT }

    private fun seg(s: String) = s.encodeURLPathPart()

    private suspend fun <T> getJson(path: String, ser: KSerializer<T>, block: HttpRequestBuilder.() -> Unit = {}): T =
        decode(call { http.get("$baseUrl$path") { auth(); block() } }, ser)

    private suspend fun <B, T> send(path: String, verb: Verb, body: B, bodySer: KSerializer<B>, ser: KSerializer<T>): T =
        decode(call {
            val build: HttpRequestBuilder.() -> Unit = {
                auth()
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(bodySer, body))
            }
            when (verb) {
                Verb.POST -> http.post("$baseUrl$path", build)
                Verb.PATCH -> http.patch("$baseUrl$path", build)
                Verb.PUT -> http.put("$baseUrl$path", build)
            }
        }, ser)

    private suspend fun <T> getList(path: String, ser: KSerializer<T>, vararg keys: String, block: HttpRequestBuilder.() -> Unit = {}): List<T> {
        val arr = extractList(getJson(path, JsonElement.serializer(), block), *keys)
        return try {
            BrainJson.decodeFromJsonElement(ListSerializer(ser), arr)
        } catch (e: Exception) {
            throw BrainApiException(200, "decode", "Risposta di $path in un formato inatteso: ${e.message}", e)
        }
    }

    private fun HttpRequestBuilder.auth() {
        bearerAuth(token)
        if (space != null) {
            val e = url.pathSegments.joinToString("/", prefix = "/")
            val p = e.indexOf("/v1/").let { i -> if (i >= 0) e.substring(i) else e }
            if (SpaceRules.secondBrainSendsHeader(p)) header(SpaceRules.HEADER, space)
        }
    }

    /** Like [call] but hands back any HTTP status (the caller reads 304 and 404 itself). */
    private suspend fun rawCall(block: suspend () -> HttpResponse): HttpResponse = try {
        block()
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "errore di rete", e)
    }

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse {
        val resp = try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "errore di rete", e)
        }
        if (!resp.status.isSuccess()) throw failure(resp)
        return resp
    }

    private suspend fun failure(resp: HttpResponse): BrainApiException {
        val text = runCatching { resp.bodyAsText() }.getOrDefault("")
        val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
        return BrainApiException(
            status = resp.status.value,
            code = detail?.code ?: "http_${resp.status.value}",
            message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
        )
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

@kotlinx.serialization.Serializable
data class LockedGeneralBody(val question: String)

@kotlinx.serialization.Serializable
data class LockedAskBody(val question: String, val categories: List<String>)

/** [needsUnlock] true (also when the server could not answer) = ask the person to unlock. */
@kotlinx.serialization.Serializable
data class LockedAskResult(
    val answer: String = "",
    @kotlinx.serialization.SerialName("needs_unlock") val needsUnlock: Boolean = true,
)

@kotlinx.serialization.Serializable
data class VoiceTestUploaded(
    val name: String = "",
    val bytes: Long = 0,
    @kotlinx.serialization.SerialName("retention_days") val retentionDays: Double = 30.0,
)

@kotlinx.serialization.Serializable
data class VoiceTestFile(val name: String, val bytes: Long = 0, val modified: Long = 0)

@kotlinx.serialization.Serializable
data class VoiceTestList(
    val files: List<VoiceTestFile> = emptyList(),
    @kotlinx.serialization.SerialName("retention_days") val retentionDays: Double = 30.0,
)
// ── Voice profile (SPEC §850.6) ──────────────────────────────────────────────
@kotlinx.serialization.Serializable
data class VoiceCentroidWire(val lang: String, val condition: String, val vector: List<Float>, val addedAt: Long)

@kotlinx.serialization.Serializable
data class VoiceProfileWire(
    val modelId: String,
    val consentAt: Long,
    val dim: Int = 0,
    val centroids: List<VoiceCentroidWire> = emptyList(),
)

@kotlinx.serialization.Serializable
data class VoiceProfilePut(val profile: VoiceProfileWire, val replace: Boolean = false)

@kotlinx.serialization.Serializable
data class VoiceProfileGot(val profile: VoiceProfileWire, val updatedAt: Long = 0)

@kotlinx.serialization.Serializable
internal data class SpeechRequest(val text: String, val lang: String? = null)

/** A piece of speech from the server voice: PCM16 mono at [sampleRate]. */
class SpeechClip(val pcm: ByteArray, val sampleRate: Int)
