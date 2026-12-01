// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// SPEC brain-assist §362.7: the other cards of a chat in ERI Messaggi (task, important date, ...). Same life as the calendar
// card (a tap is the only way to write anything), one DTO for every kind: the editable values travel as a string map.

/** One card from `POST /v1/proactive/message-card`. [fields] are the values the confirmation shows and the person may edit. */
@Serializable
data class SuggestionDto(
    val id: String,
    val kind: String = "",
    val state: String = "pending",
    /** Italian fallback line; the app builds its own localized one from [kind] and [fields]. */
    val line: String = "",
    val fields: Map<String, String> = emptyMap(),
    val excerpt: String = "",
    val calendar: String = "",
    val calendars: List<String> = emptyList(),
    @SerialName("calendar_options") val calendarOptions: List<CalendarOption> = emptyList(),
    @SerialName("event_uid") val eventUid: String = "",
    /** For a move: the event as it is now and as it would be. Empty for the other kinds. */
    val before: Map<String, String> = emptyMap(),
    val after: Map<String, String> = emptyMap(),
    /** Whether «Annulla» can take the action back (set by the server; a created contact cannot be). */
    val undoable: Boolean = true,
)

@Serializable
data class SuggestionResponse(val card: SuggestionDto? = null, val reason: String = "")

/** What the server did on the tap: [undoable] says whether «Annulla» can take it back (a created contact cannot). */
data class SuggestionAccepted(val eventUid: String = "", val undoable: Boolean = true)

@Serializable
data class SuggestionAcceptRequest(val confirm: Boolean = true, val card: Map<String, String> = emptyMap())

/** The same life as [ScheduleCardState], for a [SuggestionDto]; reuses [SchedulePhase]. */
data class SuggestionCardState(
    val phase: SchedulePhase = SchedulePhase.Hidden,
    val card: SuggestionDto? = null,
    val error: String? = null,
    val errorCode: String? = null,
    val dismissed: Set<String> = emptySet(),
) {
    fun onServer(c: SuggestionDto?): SuggestionCardState = when {
        phase == SchedulePhase.Confirming || phase == SchedulePhase.Creating || phase == SchedulePhase.Created -> this
        c == null || c.state != "pending" || c.id in dismissed -> copy(phase = SchedulePhase.Hidden, card = null, error = null, errorCode = null)
        else -> copy(phase = SchedulePhase.Proposed, card = c, error = null, errorCode = null)
    }

    fun onAddTapped(): SuggestionCardState =
        if ((phase == SchedulePhase.Proposed || phase == SchedulePhase.Failed) && card != null) copy(phase = SchedulePhase.Confirming, error = null, errorCode = null) else this

    fun onCancelConfirm(): SuggestionCardState =
        if (phase == SchedulePhase.Confirming) copy(phase = if (error != null) SchedulePhase.Failed else SchedulePhase.Proposed) else this

    fun onConfirm(): SuggestionCardState =
        if (phase == SchedulePhase.Confirming && card != null) copy(phase = SchedulePhase.Creating, error = null, errorCode = null) else this

    fun onCreated(uid: String, undoable: Boolean = true): SuggestionCardState =
        if (phase == SchedulePhase.Creating && card != null) copy(phase = SchedulePhase.Created, card = card.copy(eventUid = uid, undoable = undoable)) else this

    /** The confirmation stays open with the reason, as for the calendar card. */
    fun onFailed(message: String, code: String = ""): SuggestionCardState =
        if (phase == SchedulePhase.Creating) copy(phase = SchedulePhase.Confirming, error = message, errorCode = code.ifBlank { null }) else this

    fun onGone(): SuggestionCardState {
        val c = card ?: return this
        return if (phase == SchedulePhase.Creating) copy(phase = SchedulePhase.Hidden, card = null, error = null, errorCode = null, dismissed = dismissed + c.id) else this
    }

    fun onIgnore(): SuggestionCardState {
        val c = card ?: return this
        return if (phase == SchedulePhase.Proposed || phase == SchedulePhase.Failed) {
            copy(phase = SchedulePhase.Hidden, card = null, error = null, errorCode = null, dismissed = dismissed + c.id)
        } else this
    }

    fun onClosed(): SuggestionCardState =
        if (phase == SchedulePhase.Created) copy(phase = SchedulePhase.Hidden, card = null, dismissed = dismissed + (card?.id ?: "")) else this

    val visible get() = phase != SchedulePhase.Hidden && card != null
}

/**
 * The cheap on-device filter for the cards of [SuggestionCardState]: only a message that looks like a request for a
 * task or an important date may leave the phone (and only to the person's own server). Mirrors the server's gates.
 */
object SuggestionFilter {
    private val task = Regex(
        "\\b(ricordami|ricordati|ricorda(mi)? di|ricordarti|non (dimenticare|scordare)|mi mandi|mandami|mi invii|inviami|mi ricordi|puoi mandarmi|" +
            "remind me|don'?t forget|send me|can you send|rappelle[- ]moi|n'oublie pas|envoie[- ]moi)\\b",
        RegexOption.IGNORE_CASE,
    )
    private val date = Regex(
        "\\b(compleann[oi]|anniversari[oi]|scadenz[ae]|scade|birthday|anniversary|deadline|due date|expires?|anniversaire|[eé]ch[eé]ance|date limite)\\b",
        RegexOption.IGNORE_CASE,
    )

    // no lookbehind: Kotlin/Native regex does not take it on every target
    private val contact = Regex(
        "(?:\\+|00)\\d[\\d\\s.-]{7,}\\d|(?:^|[^\\d/.-])\\d[\\d\\s.-]{8,}\\d(?![\\d/])|[\\w.+-]+@[\\w-]+\\.[\\w.-]+|" +
            "\\b(indirizzo|address|adresse|il mio numero|my number|mon num[eé]ro|numero di telefono|phone number|num[eé]ro de t[eé]l[eé]phone)\\b",
        RegexOption.IGNORE_CASE,
    )
    private val place = Regex(
        "\\b(via|viale|piazza|corso|largo|vicolo|strada|lungomare|rue|avenue|boulevard|street|road)\\s+[A-Za-zÀ-ÿ' .-]{2,40}?,?\\s*(?:n\\.?\\s*)?\\d{1,4}\\b|" +
            "maps\\.app\\.goo\\.gl|goo\\.gl/maps|google\\.[a-z.]+/maps|openstreetmap\\.org|geo:|maps\\.apple\\.com",
        RegexOption.IGNORE_CASE,
    )

    private val move = Regex(
        "\\b(spostiamo|spostiamola|spostiamolo|spostare|sposta|posticipiamo|anticipiamo|rimandiamo|rinviamo|facciamo invece|reschedule|move it|" +
            "move (our|the) |push it|postpone|let'?s move|d[eé]calons|reportons|d[eé]pla[cç]ons|on d[eé]cale|on reporte)\\b",
        RegexOption.IGNORE_CASE,
    )

    private val gates: List<Regex> = listOf(task, date, contact, place, move)

    fun matches(text: String): Boolean = gates.any { it.containsMatchIn(text) }
}
