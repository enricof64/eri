// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull

// Modelli delle sezioni dell'app (SPEC §1.2, aggiunte del 2026-10-06 sera):
// Memorie, Diario, Documenti, Task, Contatti, Mappa + Foto, Grafo, Sistema.
// Come in Rest.kt: tutto ciò che il contratto non garantisce è opzionale.

// ── Memorie ─────────────────────────────────────────────────────────────────

@Serializable
data class MemoryItem(
    @Serializable(with = LenientIdSerializer::class) val id: String,
    val memory: String = "",
    @SerialName("user_id") val userId: String? = null,
    val metadata: JsonObject? = null,
    val score: Double? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    /** SPEC §166: where the fact comes from and its review state (null = older server). */
    val provenance: MemoryProvenance? = null,
) {
    val category: String? get() = metadata.str("category")
    val tags: List<String> get() = (metadata?.get("tags") as? JsonArray)
        ?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
    val source: String? get() = metadata.str("source") ?: metadata.str("source_ui")
    val validFrom: String? get() = metadata.str("valid_from")
    /** Il titolo del documento da cui è stata distillata (spesso URL-encoded). */
    val sourceTitle: String? get() = metadata.str("title")?.let(::percentDecode)
}

@Serializable
data class Facet(val name: String, val count: Int = 0)

@Serializable
data class MemoryFacets(
    val categories: List<Facet> = emptyList(),
    val tags: List<Facet> = emptyList(),
)

/** «Correggi» from the review sends `confirm = true`: the person's own text (SPEC §166). */
@Serializable
data class MemoryPatch(val text: String, val confirm: Boolean? = null)

/** SPEC §166: a number in the memory that a document states differently. */
@Serializable
data class MemoryConflict(
    @SerialName("doc_id") val docId: String? = null,
    val title: String? = null,
    val source: String? = null,
    val page: Int? = null,
    @SerialName("memory_value") val memoryValue: String? = null,
    @SerialName("document_value") val documentValue: String? = null,
    val snippet: String? = null,
)

/**
 * SPEC §166: `provenance` as mem0-api attaches it to every memory. `kind`:
 * stated, document, conversation, imported, derived, scenario, unknown.
 */
@Serializable
data class MemoryProvenance(
    val kind: String = "unknown",
    @SerialName("said_by") val saidBy: String? = null,
    @SerialName("doc_id") val docId: String? = null,
    val title: String? = null,
    val source: String? = null,
    val page: Int? = null,
    @SerialName("conversation_id") val conversationId: String? = null,
    val confidence: Double? = null,
    @SerialName("confirmed_at") val confirmedAt: String? = null,
    val confirmations: Int = 0,
    val conflicts: List<MemoryConflict> = emptyList(),
    val status: String? = null,
    @SerialName("needs_review") val needsReview: Boolean = false,
    val inferred: Boolean = true,
)

/** `GET /v1/app/memory-review` (SPEC §166). */
@Serializable
data class MemoryReview(
    val results: List<MemoryItem> = emptyList(),
    val counts: Map<String, Int> = emptyMap(),
)

/** `POST /v1/app/memories/{id}/use-document`. */
@Serializable
data class UseDocument(@SerialName("doc_id") val docId: String? = null)

/** What the «Memorie» rows and detail say about a fact's source — the same rules as the web tab. */
object MemoryProvenanceUi {
    private fun p(m: MemoryItem) = m.provenance ?: MemoryProvenance()

    fun hasConflict(m: MemoryItem) = p(m).conflicts.isNotEmpty()

    fun isConfirmed(m: MemoryItem) = !hasConflict(m) && p(m).confirmedAt != null

    /** Short source label, Italian. */
    fun sourceLabel(m: MemoryItem): String {
        val pr = p(m)
        return when (pr.kind) {
            "document" -> {
                val t = percentDecode(pr.title ?: pr.docId?.substringAfterLast('/') ?: "").ifBlank { "—" }
                "dal documento «$t»" + (pr.page?.takeIf { it > 0 }?.let { " p. $it" } ?: "")
            }
            "conversation" -> when (pr.saidBy) {
                "assistant" -> "da una chat · l'ha detto ERI"
                "person" -> "da una chat · l'hai detto tu"
                else -> "da una chat"
            }
            "stated" -> "detto da te"
            "imported" -> "importato"
            "derived", "scenario" -> "riassunto dal Brain"
            else -> "fonte sconosciuta"
        }
    }

    /** The badge in words: «in conflitto», «confermato», «da confermare», or null. */
    fun badge(m: MemoryItem): String? {
        val pr = p(m)
        return when {
            pr.conflicts.isNotEmpty() -> "in conflitto"
            pr.confirmedAt != null -> "confermato"
            pr.kind == "conversation" && pr.saidBy != "person" -> "da confermare"
            else -> null
        }
    }

    fun conflictLine(m: MemoryItem): String? {
        val c = p(m).conflicts.firstOrNull() ?: return null
        val t = percentDecode(c.title ?: c.docId ?: "").ifBlank { "—" }
        val where = "«$t»" + (c.page?.takeIf { it > 0 }?.let { " p. $it" } ?: "")
        return "In conflitto con $where: la memoria dice ${c.memoryValue ?: "?"}, il documento ${c.documentValue ?: "?"}"
    }

    fun confidencePct(m: MemoryItem): Int? = p(m).confidence?.takeIf { it > 0 && it <= 1 }?.let { kotlin.math.round(it * 100).toInt() }

    /** The document the chip opens, or null (a chat, or a document known only by name). */
    fun documentId(m: MemoryItem): String? = p(m).takeIf { it.kind == "document" }?.docId

    /** «Da rivedere» order: conflicts first, then the newest. */
    fun sortReview(items: List<MemoryItem>): List<MemoryItem> =
        items.sortedWith(compareByDescending<MemoryItem> { hasConflict(it) }.thenByDescending { it.updatedAt ?: it.createdAt ?: "" })

    /** The item after «Conferma», without reloading. */
    fun confirmed(m: MemoryItem, at: String): MemoryItem =
        m.copy(provenance = p(m).copy(conflicts = emptyList(), confirmedAt = at, status = "confirmed",
            needsReview = false, confirmations = p(m).confirmations + 1))
}

/**
 * Nuova memoria dall'app. `infer = false` di default: chi la scrive a mano
 * vuole QUEL testo, non l'estrazione LLM di mem0 (che riscrive e ci mette secondi).
 */
@Serializable
data class MemoryAdd(
    val text: String,
    @SerialName("user_id") val userId: String? = null,
    val tags: List<String>? = null,
    val category: String? = null,
    val infer: Boolean = false,
)

/** Filtri della sezione Memorie. `userId` nullo = l'utente principale del profilo. */
data class MemoryQuery(
    val text: String = "",
    val userId: String? = null,
    val category: String? = null,
    val tag: String? = null,
    val limit: Int = 60,
)

// ── Diario ──────────────────────────────────────────────────────────────────

@Serializable
data class JournalAudioResult(
    val date: String? = null,
    @SerialName("user_id") val userId: String? = null,
    val transcript: String = "",
    val analysis: JournalAnalysis? = null,
    @SerialName("facts_stored") val factsStored: Int = 0,
)

/** Le voci di un giorno, già ripulite del prefisso "[YYYY-MM-DD] ". */
data class JournalDay(val date: String, val entries: List<JournalLine>)

data class JournalLine(
    val id: String,
    val text: String,
    val source: String?,
    val tags: List<String>,
    val summary: String?,
    val mood: String?,
) {
    val isVoice: Boolean get() = source == "voice" || "audio-diary" in tags
}

object JournalDays {
    private val prefix = Regex("""^\[\d{4}-\d{2}-\d{2}]\s*""")

    /** Raggruppa per giorno (ordine del server: più recente prima). */
    fun group(entries: List<JournalEntry>): List<JournalDay> {
        val byDay = LinkedHashMap<String, MutableList<JournalLine>>()
        for (e in entries) {
            val meta = e.metadata
            val date = meta?.date?.take(10)?.ifBlank { null }
                ?: prefix.find(e.memory)?.value?.trim()?.removePrefix("[")?.removeSuffix("]")
                ?: "senza data"
            val tags = (meta?.tags as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
            byDay.getOrPut(date) { mutableListOf() } += JournalLine(
                id = e.id,
                text = e.memory.replace(prefix, "").trim(),
                source = meta?.sourceUi,
                tags = tags,
                summary = meta?.analysis?.summary,
                mood = meta?.analysis?.mood,
            )
        }
        return byDay.map { (d, l) -> JournalDay(d, l) }
    }
}

// ── Documenti / file ────────────────────────────────────────────────────────

@Serializable
data class FileHit(
    @SerialName("doc_id") val docId: String,
    val title: String = "",
    val source: String? = null,
    @SerialName("user_id") val userId: String? = null,
    val score: Double? = null,
    val snippet: String = "",
    val link: String? = null,
) {
    val displayTitle: String get() = title.ifBlank { docId.substringAfterLast('/') }
}

@Serializable
data class FileSearch(
    val query: String = "",
    val users: List<String> = emptyList(),
    val results: List<FileHit> = emptyList(),
)

@Serializable
data class FileDoc(
    @SerialName("doc_id") val docId: String,
    val title: String = "",
    val source: String? = null,
    @SerialName("user_id") val userId: String? = null,
    val chunks: Int = 0,
    val text: String = "",
    val truncated: Boolean = false,
    val link: String? = null,
)

/** Le fonti che l'app sa filtrare; `null` = tutte. */
enum class FileSource(val key: String?, val label: String) {
    ALL(null, "Tutto"),
    PAPERLESS("paperless", "Paperless"),
    NEXTCLOUD("nextcloud", "Nextcloud"),
    SIYUAN("siyuan", "Wiki"),
    AFFINE("affine", "AFFiNE"),
    HINOTES("hinotes", "Note vocali"),
    CALENDAR("calendar", "Calendario"),
    MONICA("monica", "Contatti"),
}

// ── Task ────────────────────────────────────────────────────────────────────

@Serializable
data class TaskProject(
    @Serializable(with = LenientIdSerializer::class) val id: String,
    val title: String = "",
    @SerialName("hex_color") val hexColor: String? = null,
)

// ── Contatti ────────────────────────────────────────────────────────────────

@Serializable
data class ContactSummary(
    @Serializable(with = LenientIdSerializer::class) val id: String,
    @SerialName("complete_name") val completeName: String? = null,
    val name: String? = null,
    @SerialName("first_name") val firstName: String? = null,
    @SerialName("last_name") val lastName: String? = null,
    val job: String? = null,
    val company: String? = null,
    val description: String? = null,
) {
    val label: String get() = completeName ?: name
        ?: listOfNotNull(firstName, lastName).joinToString(" ").ifBlank { "#$id" }
    val subtitle: String? get() = listOfNotNull(job, company).joinToString(" · ").ifBlank { null } ?: description
    val initials: String get() = label.split(' ', '(').filter { it.isNotBlank() && it[0].isLetter() }
        .take(2).joinToString("") { it.first().uppercase() }.ifBlank { "?" }
}

@Serializable
data class ContactField(val type: String = "other", val label: String = "", val value: String? = null)

@Serializable
data class ContactActivity(
    @Serializable(with = LenientIdSerializer::class) val id: String = "",
    val summary: String? = null,
    val description: String? = null,
    @SerialName("happened_at") val happenedAt: String? = null,
)

@Serializable
data class ContactNote(
    @Serializable(with = LenientIdSerializer::class) val id: String = "",
    val body: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
)

@Serializable
data class ContactDetail(
    val contact: JsonObject = JsonObject(emptyMap()),
    val fields: List<ContactField> = emptyList(),
    val activities: List<ContactActivity> = emptyList(),
    val notes: List<ContactNote> = emptyList(),
    val reminders: List<Reminder> = emptyList(),
    val tags: List<String> = emptyList(),
) {
    val name: String get() = contact.str("complete_name") ?: contact.str("first_name") ?: "Contatto"
    val description: String? get() = contact.str("description")

    /** `information.dates.birthdate.date` di Monica (`YYYY-MM-DD…`), se nota. */
    val birthdate: String? get() = contact.path("information", "dates", "birthdate").str("date")?.take(10)

    /** Monica marca le date con anno sconosciuto: allora l'età non ha senso. */
    val birthYearUnknown: Boolean get() = contact.path("information", "dates", "birthdate")
        ?.get("is_year_unknown")?.let { (it as? JsonPrimitive)?.booleanOrNull } ?: false

    val age: Int? get() = (contact.path("information", "dates", "birthdate")?.get("age") as? JsonPrimitive)?.intOrNull
}

@Serializable
data class ContactNoteCreate(val body: String)

@Serializable
data class Birthdays(
    val today: List<Birthday> = emptyList(),
    val reminders: List<Reminder> = emptyList(),
    @SerialName("today_error") val todayError: String? = null,
    @SerialName("reminders_error") val remindersError: String? = null,
)

// ── Mappa + foto ────────────────────────────────────────────────────────────

@Serializable
data class LocationTrack(
    val points: List<List<Double>> = emptyList(),
    val count: Int = 0,
    val start: String? = null,
    val end: String? = null,
    @SerialName("no_source") val noSource: Boolean = false,
) {
    /** Coppie (lat, lon) valide: un punto malformato si scarta, non fa cadere la mappa. */
    val latLon: List<Pair<Double, Double>> get() = points.mapNotNull { p ->
        if (p.size >= 2 && p[0] in -90.0..90.0 && p[1] in -180.0..180.0) p[0] to p[1] else null
    }
}

@Serializable
data class CurrentLocation(
    val found: Boolean = false,
    val lat: Double? = null,
    val lon: Double? = null,
    val place: String? = null,
    val at: String? = null,
    @SerialName("age_human") val ageHuman: String? = null,
    @SerialName("accuracy_m") val accuracyM: Double? = null,
    val detail: String? = null,
)

/**
 * Consenso alla condivisione della posizione (`GET/PUT /v1/app/location/sharing`,
 * 2026-10-07). Lo decide solo la persona: ERI dice dov'è un'altra persona di
 * casa solo se questa condivide con `family`.
 */
@Serializable
data class LocationSharing(
    @SerialName("user_id") val userId: String = "",
    @SerialName("share_with") val shareWith: List<String> = emptyList(),
    @SerialName("notify_on_lookup") val notifyOnLookup: Boolean = true,
    val explicit: Boolean = false,
    @SerialName("dawarich_connected") val dawarichConnected: Boolean? = null,
    @SerialName("recent_lookups") val recentLookups: List<LocationLookup> = emptyList(),
) {
    val sharesWithFamily: Boolean get() = "family" in shareWith
}

/** Una lettura della MIA posizione da parte di un altro (mai coordinate). */
@Serializable
data class LocationLookup(
    val ts: Double = 0.0,
    val requester: String? = null,
    @SerialName("requester_name") val requesterName: String? = null,
    val outcome: String? = null,
    val channel: String? = null,
)

/** Corpo del PUT: i campi null non si toccano. */
@Serializable
data class LocationSharingUpdate(
    @SerialName("share_with") val shareWith: List<String>? = null,
    @SerialName("notify_on_lookup") val notifyOnLookup: Boolean? = null,
)

@Serializable
data class PhotoDay(val date: String, val title: String = "")

@Serializable
data class PhotoDays(val days: List<PhotoDay> = emptyList())

@Serializable
data class Photo(
    val id: String,
    val type: String = "image",
    @SerialName("taken_at") val takenAt: String? = null,
    val city: String? = null,
    val country: String? = null,
    val lat: Double? = null,
    val lon: Double? = null,
    val description: String? = null,
    val people: List<String> = emptyList(),
) {
    val isVideo: Boolean get() = type.equals("video", ignoreCase = true)
}

@Serializable
data class PhotosOfDay(val date: String = "", val photos: List<Photo> = emptyList())

// ── Grafo ───────────────────────────────────────────────────────────────────

@Serializable
data class GraphNode(
    val name: String,
    val type: String = "Entity",
    val mentions: Int = 0,
    @SerialName("user_id") val userId: String? = null,
    @SerialName("doc_id") val docId: String? = null,
    val hpath: String? = null,
    val degree: Int = 0,
    val relation: String? = null,
    val weight: Double? = null,
    /** true = "questa entità → vicina", false = "vicina → questa entità". */
    val outgoing: Boolean? = null,
)

@Serializable
data class GraphSearch(
    @SerialName("generated_at") val generatedAt: String? = null,
    val results: List<GraphNode> = emptyList(),
)

@Serializable
data class GraphMemory(
    @Serializable(with = LenientIdSerializer::class) val id: String = "",
    val text: String? = null,
    val score: Double? = null,
)

@Serializable
data class GraphEntity(
    val entity: GraphNode,
    val related: List<GraphNode> = emptyList(),
    val documents: List<GraphNode> = emptyList(),
    val memories: List<GraphMemory> = emptyList(),
)

// ── Sistema ─────────────────────────────────────────────────────────────────

data class ServiceHealth(val name: String, val ok: Boolean, val ms: Double?)

data class IngestSource(
    val key: String,
    val label: String,
    val status: String,
    val configured: Boolean,
    val docs: Int,
    val chunks: Int,
    val lastCompletedAt: String?,
    val lastError: String?,
) {
    val healthy: Boolean get() = configured && lastError.isNullOrBlank() && status != "error" && status != "failed"
}

data class SystemStatus(
    val serverVersion: String?,
    val services: List<ServiceHealth>,
    val servicesError: String?,
    val lastIngestAt: String?,
    val sources: List<IngestSource>,
    val ingestError: String?,
    val memoriesByUser: Map<String, Int>,
)

/**
 * `GET /v1/app/system`: le due metà (servizi, ingest) possono fallire da sole
 * (`{error: "..."}`), come le sezioni di Oggi. Decodifica a mano e tollerante.
 */
object SystemParser {
    fun parse(root: JsonObject): SystemStatus {
        val svc = root["services"] as? JsonObject
        val ing = root["ingest"] as? JsonObject
        val services = (svc?.get("services") as? JsonArray).orEmpty().mapNotNull { el ->
            val o = el as? JsonObject ?: return@mapNotNull null
            ServiceHealth(
                name = o.str("name") ?: return@mapNotNull null,
                ok = (o["ok"] as? JsonPrimitive)?.booleanOrNull ?: false,
                ms = (o["ms"] as? JsonPrimitive)?.doubleOrNull,
            )
        }
        val sources = (ing?.get("sources") as? JsonArray).orEmpty().mapNotNull { el ->
            val o = el as? JsonObject ?: return@mapNotNull null
            val key = o.str("key") ?: return@mapNotNull null
            IngestSource(
                key = key,
                label = o.str("label") ?: key,
                status = o.str("status") ?: "?",
                configured = (o["configured"] as? JsonPrimitive)?.booleanOrNull ?: false,
                docs = (o["docs"] as? JsonPrimitive)?.intOrNull ?: 0,
                chunks = (o["chunks"] as? JsonPrimitive)?.intOrNull ?: 0,
                lastCompletedAt = o.str("last_completed_at"),
                lastError = o.str("last_error")?.ifBlank { null },
            )
        }
        val mem = (ing?.get("memories_by_user") as? JsonObject).orEmpty().mapNotNull { (u, v) ->
            ((v as? JsonObject)?.get("total") as? JsonPrimitive)?.intOrNull?.let { u to it }
        }.toMap()
        return SystemStatus(
            serverVersion = (root["brain_assist"] as? JsonObject).str("version"),
            services = services,
            servicesError = svc.str("error"),
            lastIngestAt = svc.str("last_ingest_at"),
            sources = sources,
            ingestError = ing.str("error"),
            memoriesByUser = mem,
        )
    }
}

// ── utilità JSON ────────────────────────────────────────────────────────────

internal fun JsonObject?.str(key: String): String? =
    ((this?.get(key)) as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() && it != "null" }

internal fun JsonObject?.path(vararg keys: String): JsonObject? {
    var cur: JsonObject? = this
    for (k in keys) cur = cur?.get(k) as? JsonObject
    return cur
}

private fun JsonArray?.orEmpty(): List<JsonElement> = this ?: emptyList()
private fun JsonObject?.orEmpty(): Map<String, JsonElement> = this ?: emptyMap()

/** Decodifica %XX (UTF-8) senza dipendere da java.net: commonMain resta puro. */
fun percentDecode(s: String): String {
    if ('%' !in s) return s
    val out = ArrayList<Byte>(s.length)
    var i = 0
    while (i < s.length) {
        val c = s[i]
        if (c == '%' && i + 2 < s.length) {
            val hex = s.substring(i + 1, i + 3).toIntOrNull(16)
            if (hex != null) { out += hex.toByte(); i += 3; continue }
        }
        c.toString().encodeToByteArray().forEach { out += it }
        i++
    }
    return out.toByteArray().decodeToString()
}
