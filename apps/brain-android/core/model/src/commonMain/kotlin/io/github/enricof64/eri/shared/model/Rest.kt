// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

// Modelli REST di brain-assist — SPEC §1.2.
// Ogni campo che il contratto non garantisce è opzionale: un'app installata
// non deve smettere di funzionare perché il server ha cambiato una virgola.

/** Corpo d'errore standard: `{error: {code, message}}`. */
@Serializable
data class ApiErrorBody(val error: ApiErrorDetail? = null)

@Serializable
data class ApiErrorDetail(val code: String? = null, val message: String? = null)

/** `GET /v1/me`. */
@Serializable
data class Me(
    @SerialName("user_id") val userId: String,
    /** `alice+family` o `["alice","family"]`: il contratto dice stringa, accettiamo entrambi. */
    val scope: JsonElement? = null,
    @SerialName("display_name") val displayName: String? = null,
    val persona: String? = null,
    /**
     * Display name of the assistant, decided by the server (e.g. by its
     * persona). Optional: older servers do not send it and each app falls back
     * to its own configured name — never to a name baked into the code.
     */
    @SerialName("assistant_name") val assistantName: String? = null,
    /** Where [assistantName] comes from: `user` | `instance` | `default` ([AssistantNames.Source]); older servers do not send it. */
    @SerialName("assistant_name_source") val assistantNameSource: String? = null,
    /** The work space a request was made in; never part of the person's name. */
    val space: MeSpace? = null,
) {
    /** Lo scope sempre come lista di utenti, il primo è il principale (SPEC §1.1). */
    val scopeUsers: List<String>
        get() = when (val s = scope) {
            is JsonPrimitive -> s.contentOrNull.orEmpty().split('+', ',', ' ').filter { it.isNotBlank() }
            is JsonArray -> s.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }
            else -> listOf(userId)
        }.ifEmpty { listOf(userId) }

    /** The person's name (server: `/v1/me` is the person, the space is in `space`). */
    fun personName(): String? = displayName?.trim()?.takeIf { it.isNotEmpty() }
}

@Serializable
data class MeSpace(val id: String, val name: String? = null)

// ── Assist (percorso REST) ──────────────────────────────────────────────────

/** Contesto opzionale di un turno; stessi campi del messaggio WS `context`. */
@Serializable
data class AssistContext(
    @SerialName("foreground_app") val foregroundApp: String? = null,
    @SerialName("screen_text") val screenText: String? = null,
    val location: GeoPoint? = null,
    val battery: Int? = null,
    @SerialName("local_time") val localTime: String? = null,
    val timezone: String? = null,
    /** SPEC §165: this turn is a share from another app (null = not a share). */
    val share: TurnShare? = null,
)

/**
 * SPEC §165: the mark of a turn shared from another app («Condividi con ERI»).
 * [from] = the sharing app's label, best effort (the server treats it as data).
 * On REST it travels in `context.share`, on the WebSocket in the `text` message.
 */
@Serializable
data class TurnShare(val from: String? = null)

@Serializable
data class GeoPoint(val lat: Double, val lon: Double, val accuracy: Double? = null)

/** `POST /v1/assist`. `session_id` nullo al primo turno: lo assegna il server. */
@Serializable
data class AssistRequest(
    @SerialName("session_id") val sessionId: String? = null,
    val text: String,
    val context: AssistContext? = null,
    @SerialName("device_tools") val deviceTools: List<DeviceToolSpec>? = null,
    val model: String? = null,
)

@Serializable
data class AssistResponse(
    @SerialName("session_id") val sessionId: String? = null,
    val text: String = "",
    @SerialName("device_actions") val deviceActions: List<DeviceAction> = emptyList(),
    val timings: Timings? = null,
    /** Condividi con ERI: uno strumento del server chiede conferma (scheda Sì/No). */
    val confirm: ServerConfirm? = null,
)

/**
 * Richiesta di conferma di uno strumento del SERVER (paperless_upload,
 * nextcloud_upload, mail_send): l'app mostra «Sì» / «No», che partono come
 * turno successivo («sì» / «no»). La serratura vera resta sul server.
 */
@Serializable
data class ServerConfirm(
    val id: String,
    val tool: String = "",
    val text: String = "",
)

/** `POST /v1/assist/action_result` (percorso REST). */
@Serializable
data class ActionResultRequest(
    @SerialName("session_id") val sessionId: String,
    val id: String,
    val ok: Boolean,
    val result: JsonElement? = null,
    val error: String? = null,
)

/** Azione che il server chiede al telefono. Stessa forma in REST e WS. */
@Serializable
data class DeviceAction(
    val id: String,
    @SerialName("turn_id") val turnId: String? = null,
    val name: String,
    val args: JsonObject = JsonObject(emptyMap()),
    val risk: Risk = Risk.LOW,
    @SerialName("confirm_text") val confirmText: String? = null,
)

/** Tempi in millisecondi (SPEC §1.3). Double perché il server può mandare decimali. */
@Serializable
data class Timings(
    val stt: Double? = null,
    @SerialName("llm_first_token") val llmFirstToken: Double? = null,
    @SerialName("llm_total") val llmTotal: Double? = null,
    val tools: List<ToolTiming> = emptyList(),
    @SerialName("tts_first_audio") val ttsFirstAudio: Double? = null,
    val total: Double? = null,
    /** Extra di brain-assist (non nel contratto minimo): modello usato e passi del loop. */
    val model: String? = null,
    val steps: Int? = null,
    /**
     * P4: livello del routing (SPEC §4.B: 0 regole, 1 modello locale, 2 cloud,
     * 3 cloud che ragiona). Il telefono lo scrive per i turni locali; per quelli
     * del server, se manca, lo deduce dal modello (vedi `Tier.ofServer`).
     */
    val tier: Int? = null,
    /** A turn answered by a paid API model (ERI Code P3): what it cost. */
    val paid: PaidTurn? = null,
)

/** `timings.paid` of a `done`: the paid model of the turn, its tokens and estimated cost. */
@Serializable
data class PaidTurn(
    val model: String? = null,
    val input: Long = 0,
    val output: Long = 0,
    val cost: Double? = null,
    val currency: String = "USD",
)

/**
 * `ms` nullable: un tempo mancante non deve far fallire la decodifica dell'intera risposta.
 *
 * Log degli strumenti (SPEC §1.3, 2026-10-06): il server aggiunge `tool`
 * (= `name`), `source` (fonte interrogata: `mem0+rag`, `searxng`,
 * `home-assistant:light`, `device:send_sms`…), `results` (quanti elementi,
 * null se non applicabile), `err` se fallito, `device`/`prefetch`. Tutti
 * facoltativi: un server vecchio manda solo `{name, ms, ok}`.
 */
@Serializable
data class ToolTiming(
    val name: String = "?",
    val ms: Double? = null,
    val ok: Boolean? = null,
    val tool: String? = null,
    val source: String? = null,
    val results: Int? = null,
    val err: String? = null,
    val device: Boolean? = null,
    val prefetch: Boolean? = null,
) {
    /** Nome dello strumento: `tool` se c'è, altrimenti `name` (server vecchi). */
    val label: String get() = tool ?: name
}

// ── Brain (/v1/app/*) ───────────────────────────────────────────────────────

@Serializable
data class Memory(
    @Serializable(with = LenientIdSerializer::class) val id: String,
    val memory: String = "",
    @SerialName("user_id") val userId: String? = null,
    val metadata: JsonObject? = null,
    val score: Double? = null,
    @SerialName("created_at") val createdAt: String? = null,
)

@Serializable
data class MemoryCreate(
    val text: String,
    @SerialName("user_id") val userId: String? = null,
    val tags: List<String>? = null,
    val category: String? = null,
)

@Serializable
data class JournalEntry(
    @Serializable(with = LenientIdSerializer::class) val id: String,
    val memory: String = "",
    val metadata: JournalMetadata? = null,
)

@Serializable
data class JournalMetadata(
    val date: String? = null,
    val tags: JsonElement? = null,
    @SerialName("source_ui") val sourceUi: String? = null,
    val analysis: JournalAnalysis? = null,
)

@Serializable
data class JournalAnalysis(
    val summary: String? = null,
    val mood: String? = null,
    val themes: List<String> = emptyList(),
)

@Serializable
data class JournalCreate(
    val text: String,
    val date: String? = null,
    @SerialName("source_ui") val sourceUi: String = "brain-android",
)

@Serializable
data class BrainTask(
    @Serializable(with = LenientIdSerializer::class) val id: String,
    val title: String = "",
    val done: Boolean = false,
    @SerialName("due_date") val dueDate: String? = null,
    val priority: Int = 0,
    @SerialName("project_id") val projectId: JsonElement? = null,
    val description: String? = null,
)

@Serializable
data class TaskCreate(
    val title: String,
    @SerialName("due_date") val dueDate: String? = null,
    val priority: Int? = null,
    val description: String? = null,
)

@Serializable
data class TaskUpdate(
    val title: String? = null,
    val done: Boolean? = null,
    @SerialName("due_date") val dueDate: String? = null,
    val priority: Int? = null,
)

@Serializable
data class CalendarEvent(
    @Serializable(with = LenientIdSerializer::class) val uid: String = "",
    val calendar: String? = null,
    val summary: String = "",
    val start: String = "",
    val end: String = "",
    @SerialName("all_day") val allDay: Boolean = false,
    val location: String? = null,
    val description: String? = null,
)

@Serializable
data class Contact(
    @Serializable(with = LenientIdSerializer::class) val id: String,
    @SerialName("complete_name") val completeName: String? = null,
    val name: String? = null,
    @SerialName("first_name") val firstName: String? = null,
    val nickname: String? = null,
    val description: String? = null,
) {
    val label: String get() = completeName ?: name ?: listOfNotNull(firstName).joinToString(" ").ifBlank { "#$id" }
}

@Serializable
data class AskRequest(
    val query: String,
    val limit: Int? = null,
)

// ── Oggi (/v1/app/today) ────────────────────────────────────────────────────
// Proxy di eri-brain-api `/v1/today`: ogni sezione è il dato OPPURE `{error: "..."}`
// (le sezioni falliscono in isolamento). Per questo il modello grezzo tiene
// JsonElement e la decodifica tipizzata sta in TodayParser.

@Serializable
data class TodayTasks(
    val overdue: List<BrainTask> = emptyList(),
    @SerialName("due_soon") val dueSoon: List<BrainTask> = emptyList(),
    @SerialName("open_count") val openCount: Int = 0,
    val top: List<BrainTask> = emptyList(),
)

@Serializable
data class Birthday(
    @Serializable(with = LenientIdSerializer::class) val id: String = "",
    val name: String? = null,
    @SerialName("first_name") val firstName: String? = null,
    val nickname: String? = null,
    val birthdate: String? = null,
    val age: Int? = null,
)

@Serializable
data class Reminder(
    @Serializable(with = LenientIdSerializer::class) val id: String = "",
    val title: String = "",
    @SerialName("next_expected_date") val nextExpectedDate: String? = null,
    @SerialName("frequency_type") val frequencyType: String? = null,
    @SerialName("contact_id") val contactId: JsonElement? = null,
    @SerialName("contact_name") val contactName: String? = null,
)

/** Una sezione di "Oggi": i dati, oppure l'errore che il server ha isolato. */
data class Section<T>(val value: T?, val error: String? = null) {
    val failed: Boolean get() = error != null
}

data class Today(
    val date: String?,
    val userId: String?,
    val events: Section<List<CalendarEvent>>,
    val tasks: Section<TodayTasks>,
    val birthdays: Section<List<Birthday>>,
    val reminders: Section<List<Reminder>>,
    val journal: Section<JournalEntry>,
)
