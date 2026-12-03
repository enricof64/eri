// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// P7 «Chiamate»: scheda chiamante (P7a) e chiamate registrate → Brain (P7b).
// Contratto: docs/brain-assist/SPEC.md (sezione Chiamate). Tutto opzionale
// tranne gli id, come nel resto dei modelli.

// ── Indice numero → contatto (sincronizzato, usato offline) ─────────────────

@Serializable
data class CallerIndexEntry(
    /** Ultime 9 cifre del numero (vedi PhoneNumbers.matchKey). */
    val key: String,
    val e164: String? = null,
    @SerialName("contact_id") @Serializable(with = LenientIdSerializer::class) val contactId: String = "",
    val name: String = "",
    val relation: String? = null,
    val birthday: String? = null,
    /** Contatto escluso (privacy): niente scheda, niente import delle sue chiamate. */
    val excluded: Boolean = false,
)

@Serializable
data class CallerIndexResponse(
    @SerialName("user_id") val userId: String? = null,
    @SerialName("generated_at") val generatedAt: String? = null,
    val version: Int? = null,
    @SerialName("default_cc") val defaultCc: String? = null,
    val entries: List<CallerIndexEntry> = emptyList(),
)

// ── Scheda del chiamante ────────────────────────────────────────────────────

@Serializable
data class CallerTask(
    @Serializable(with = LenientIdSerializer::class) val id: String = "",
    val title: String = "",
    @SerialName("due_date") val dueDate: String? = null,
)

@Serializable
data class CallerReminder(
    val title: String? = null,
    @SerialName("next_expected_date") val nextExpectedDate: String? = null,
)

@Serializable
data class LastTalk(
    /** `call` | `activity` | `note` */
    val source: String? = null,
    val date: String? = null,
    val text: String? = null,
    @SerialName("call_id") val callId: String? = null,
)

@Serializable
data class CallerContact(
    @Serializable(with = LenientIdSerializer::class) val id: String = "",
    val name: String = "",
    val relation: String? = null,
    val description: String? = null,
    val job: String? = null,
    val company: String? = null,
    val tags: List<String> = emptyList(),
    val birthday: String? = null,
    @SerialName("birthday_in_days") val birthdayInDays: Int? = null,
    val age: Int? = null,
    val notes: List<ContactNote> = emptyList(),
    val activities: List<ContactActivity> = emptyList(),
    val reminders: List<CallerReminder> = emptyList(),
    @SerialName("open_tasks") val openTasks: List<CallerTask> = emptyList(),
    @SerialName("last_talk") val lastTalk: LastTalk? = null,
    val excluded: Boolean = false,
    /** SPEC §189.32: ≤3 clean Italian lines for the call screen (server-built; null = older server). */
    val brief: CallerBrief? = null,
)

/** SPEC §189.32: the caller brief — no tag prefixes, no provenance, a relative date. */
@Serializable
data class CallerBrief(
    val last: String? = null,
    val tasks: List<String> = emptyList(),
    @SerialName("more_tasks") val moreTasks: Int = 0,
    val fact: String? = null,
    val lines: List<String> = emptyList(),
)

@Serializable
data class CallerCandidate(
    @SerialName("contact_id") @Serializable(with = LenientIdSerializer::class) val contactId: String = "",
    val name: String = "",
)

@Serializable
data class CallerHit(
    @SerialName("doc_id") @Serializable(with = LenientIdSerializer::class) val docId: String = "",
    val title: String? = null,
    val snippet: String? = null,
    val source: String? = null,
    val link: String? = null,
)

@Serializable
data class CallerInfo(
    val number: String? = null,
    val e164: String? = null,
    val key: String? = null,
    val known: Boolean = false,
    val contact: CallerContact? = null,
    val candidates: List<CallerCandidate> = emptyList(),
    val hits: List<CallerHit> = emptyList(),
)

@Serializable
data class CallerContactCreate(
    val number: String,
    @SerialName("first_name") val firstName: String,
    @SerialName("last_name") val lastName: String? = null,
)

@Serializable
data class CallerContactCreated(
    @SerialName("contact_id") @Serializable(with = LenientIdSerializer::class) val contactId: String = "",
    val name: String? = null,
)

// ── ERI Telefono: who is this unknown number (SPEC §189.12) ────────────────

@Serializable
data class CallerLookupSource(val title: String = "", val url: String = "", val host: String = "", val snippet: String = "")

@Serializable
data class CallerLookup(
    val number: String? = null,
    val e164: String? = null,
    /** `contact` | `spam` | `likely_spam` | `business` | `unknown` */
    val verdict: String = "unknown",
    val label: String? = null,
    val reports: Int = 0,
    val sources: List<CallerLookupSource> = emptyList(),
    val cached: Boolean = false,
)

// ── Chiamate registrate ─────────────────────────────────────────────────────

@Serializable
data class CallCommitment(val who: String? = null, val what: String = "", val due: String? = null)

@Serializable
data class CallDate(val date: String? = null, val what: String = "")

@Serializable
data class CallAmount(val amount: String? = null, val what: String = "")

@Serializable
data class CallTaskProposal(val title: String = "", val due: String? = null)

@Serializable
data class CallSummary(
    val summary: String? = null,
    val topics: List<String> = emptyList(),
    val commitments: List<CallCommitment> = emptyList(),
    val dates: List<CallDate> = emptyList(),
    val amounts: List<CallAmount> = emptyList(),
    @SerialName("follow_ups") val followUps: List<String> = emptyList(),
    val tasks: List<CallTaskProposal> = emptyList(),
)

@Serializable
data class CallSaved(
    @SerialName("monica_activity") val monicaActivity: Boolean = false,
    val journal: Boolean = false,
)

@Serializable
data class CallRecord(
    @Serializable(with = LenientIdSerializer::class) val id: String,
    val filename: String? = null,
    val direction: String? = null,
    val number: String? = null,
    val e164: String? = null,
    @SerialName("started_at") val startedAt: String? = null,
    /** queued | processing | done | empty | excluded | failed | undone */
    val status: String = "queued",
    val error: String? = null,
    @SerialName("contact_id") val contactId: String? = null,
    @SerialName("contact_name") val contactName: String? = null,
    val summary: CallSummary? = null,
    val transcript: String? = null,
    @SerialName("transcript_chars") val transcriptChars: Int? = null,
    @SerialName("duration_s") val durationS: Double? = null,
    @SerialName("audio_deleted") val audioDeleted: Boolean? = null,
    val saved: CallSaved? = null,
    val created: Double? = null,
    val finished: Double? = null,
    val undone: Double? = null,
    val duplicate: Boolean = false,
    /** `recording` (a call recording) or `note` (the owner's own note left from the after-call popup). */
    val kind: String = "recording",
    /** Notes only: `typed` | `dictated` | `audio`, and the outcome chip chosen in the popup. */
    @SerialName("note_mode") val noteMode: String? = null,
    val outcome: String? = null,
    /** Where the raw material (audio, verbatim text) is in the tiered retention policy: `call_note` | `call_recording`. */
    val retention: CallRetention? = null,
    /** The distilled fact: `none` | `held` | `published` | `skipped`. */
    @SerialName("facts_status") val factsStatus: String? = null,
) {
    val isNote: Boolean get() = kind == "note"
    val label: String get() = contactName?.takeIf { it.isNotBlank() } ?: e164 ?: number ?: "Numero sconosciuto"
    val isOutgoing: Boolean get() = direction.equals("out", ignoreCase = true)
    val inProgress: Boolean get() = status == "queued" || status == "processing"
    val canUndo: Boolean get() = status == "done" && (saved?.monicaActivity == true || saved?.journal == true)
}

@Serializable
data class CallRetention(
    @SerialName("class") val retentionClass: String = "",
    val raw: String = "",
    val kept: String = "",
)

@Serializable
data class CallList(val calls: List<CallRecord> = emptyList())
