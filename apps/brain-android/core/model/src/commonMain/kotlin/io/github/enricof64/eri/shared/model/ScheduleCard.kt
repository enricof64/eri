// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// SPEC brain-assist §361: the calendar card pinned at the top of a chat in ERI Messaggi. The DTOs mirror
// `POST /v1/proactive/schedule-card`; the card state machine and the on-device filter are pure and unit-tested.

/** One message as the server wants it: `sender` is `me` or `them`. */
@Serializable
data class ScheduleMessage(val sender: String, val text: String)

@Serializable
data class ScheduleCardRequest(
    @SerialName("room_id") val roomId: String,
    @SerialName("is_group") val isGroup: Boolean = false,
    val source: String = "matrix",
    val messages: List<ScheduleMessage>,
    /** Busy intervals of the phone's own (work) calendar for the slot's day: never titles. */
    val busy: List<BusyInterval> = emptyList(),
    @SerialName("work_calendar") val workCalendar: Boolean = false,
    /** The chat's title, for a contact card (a person's name in a 1:1 chat); the calendar card ignores it. */
    @SerialName("room_name") val roomName: String = "",
)

@Serializable
data class BusyInterval(val start: String, val end: String)

@Serializable
data class FreeBusyInfo(val kind: String = "", val title: String = "")

@Serializable
data class FreeBusy(
    val state: String = "unknown",
    val title: String = "",
    val at: String = "",
    val to: String = "",
    /** `own` | `shared` (a family calendar) | `work` (the phone's work calendar). */
    val source: String = "",
    val info: List<FreeBusyInfo> = emptyList(),
)

/** One of the person's own calendars: [writable] false = the confirmation shows it greyed with the [reason] (`subscribed` | `read_only`). */
@Serializable
data class CalendarOption(
    val name: String,
    val writable: Boolean = true,
    val reason: String = "",
    /** Account the calendar lives in (shown as a small subtitle so same-named calendars can be told apart); empty = unknown. */
    val account: String = "",
    /** Calendar colour as `#RRGGBB`; empty = unknown (the app derives a stable one from the name). */
    val color: String = "",
)

@Serializable
data class ScheduleCardDto(
    val id: String,
    val state: String = "pending",
    val status: String = "proposed",
    /** Italian fallback line; the app builds its own localized one from the structured fields. */
    val line: String = "",
    val title: String = "",
    val start: String = "",
    val end: String = "",
    val place: String = "",
    @SerialName("free_busy") val freeBusy: FreeBusy = FreeBusy(),
    val excerpt: String = "",
    val calendar: String = "",
    val calendars: List<String> = emptyList(),
    /** Every own calendar with whether it can be written to (SPEC §362.5); empty from an older server: use [calendars]. */
    @SerialName("calendar_options") val calendarOptions: List<CalendarOption> = emptyList(),
    @SerialName("event_uid") val eventUid: String = "",
    val ambiguous: Boolean = false,
    @SerialName("work_unchecked") val workUnchecked: Boolean = false,
)

@Serializable
data class ScheduleCardResponse(val card: ScheduleCardDto? = null, val reason: String = "")

@Serializable
data class ScheduleEventEdit(
    val title: String,
    val start: String,
    val end: String? = null,
    val calendar: String? = null,
    /** «Libero» (TRANSP:TRANSPARENT) instead of «Occupato». */
    val transparent: Boolean = false,
    /** The event's location and notes (SPEC §362.6); null = leave what the card extracted. */
    val place: String? = null,
    val notes: String? = null,
)

/** «Completa con ERI»: what the person sees in the Place field. One read-only lookup, nothing is created. */
@Serializable
data class ScheduleEnrichRequest(val query: String)

@Serializable
data class EnrichCandidate(val place: String = "", val notes: String = "", val label: String = "")

@Serializable
data class ScheduleEnrichResponse(val candidates: List<EnrichCandidate> = emptyList())

@Serializable
data class ScheduleAcceptRequest(val confirm: Boolean = true, val event: ScheduleEventEdit? = null)

/** The bits of `GET/PUT /v1/proactive/prefs` the Messaggi switches use. */
@Serializable
data class MessagesProactivePrefs(
    val enabled: Boolean = true,
    val sources: Map<String, Boolean> = emptyMap(),
    @SerialName("messages_groups") val messagesGroups: Boolean = false,
    /** The other cards too (task, important date...; SPEC §362.7). */
    @SerialName("messages_cards") val messagesCards: Boolean = false,
) {
    /** The card feature is on for this person (their switch AND the master one). */
    val messagesOn: Boolean get() = enabled && sources["messages"] == true
}

/** Where a card is in its life. A tap is the ONLY way to leave [Proposed] toward [Creating]. */
enum class SchedulePhase { Hidden, Proposed, Confirming, Creating, Created, Failed }

data class ScheduleCardState(
    val phase: SchedulePhase = SchedulePhase.Hidden,
    val card: ScheduleCardDto? = null,
    val error: String? = null,
    /** The server's error code of the last failed «Aggiungi» (`proactive.calendar_read_only`...), for the localized reason. */
    val errorCode: String? = null,
    /** Card ids the person dismissed in this chat (never shown again this session). */
    val dismissed: Set<String> = emptySet(),
) {
    /** The server answered a check: a card (or none). Never interrupts a confirmation or a creation. */
    fun onServer(c: ScheduleCardDto?): ScheduleCardState = when {
        phase == SchedulePhase.Confirming || phase == SchedulePhase.Creating || phase == SchedulePhase.Created -> this
        c == null || c.state != "pending" || c.id in dismissed -> copy(phase = SchedulePhase.Hidden, card = null, error = null, errorCode = null)
        else -> copy(phase = SchedulePhase.Proposed, card = c, error = null, errorCode = null)
    }

    fun onAddTapped(): ScheduleCardState =
        if ((phase == SchedulePhase.Proposed || phase == SchedulePhase.Failed) && card != null) copy(phase = SchedulePhase.Confirming, error = null, errorCode = null) else this

    /** «Annulla»: back to the card, which keeps showing the reason when the last try had failed. */
    fun onCancelConfirm(): ScheduleCardState =
        if (phase == SchedulePhase.Confirming) copy(phase = if (error != null) SchedulePhase.Failed else SchedulePhase.Proposed) else this

    /** The final «Aggiungi» of the editable confirmation. */
    fun onConfirm(): ScheduleCardState =
        if (phase == SchedulePhase.Confirming && card != null) copy(phase = SchedulePhase.Creating, error = null, errorCode = null) else this

    fun onCreated(uid: String): ScheduleCardState =
        if (phase == SchedulePhase.Creating && card != null) copy(phase = SchedulePhase.Created, card = card.copy(eventUid = uid)) else this

    /**
     * The create failed. The confirmation STAYS OPEN (phase back to [SchedulePhase.Confirming]) with the reason, so the
     * person can pick another calendar or retry without retyping; «Annulla» then leaves the card in [SchedulePhase.Failed].
     */
    fun onFailed(message: String, code: String = ""): ScheduleCardState =
        if (phase == SchedulePhase.Creating) copy(phase = SchedulePhase.Confirming, error = message, errorCode = code.ifBlank { null }) else this

    /** The server says this proposal was already handled (`proactive.already`, e.g. a slow create that did succeed): drop the card. */
    fun onGone(): ScheduleCardState {
        val c = card ?: return this
        return if (phase == SchedulePhase.Creating) copy(phase = SchedulePhase.Hidden, card = null, error = null, errorCode = null, dismissed = dismissed + c.id) else this
    }

    fun onIgnore(): ScheduleCardState {
        val c = card ?: return this
        return if (phase == SchedulePhase.Proposed || phase == SchedulePhase.Failed) {
            copy(phase = SchedulePhase.Hidden, card = null, error = null, errorCode = null, dismissed = dismissed + c.id)
        } else this
    }

    /** Undo done, or the undo window closed. */
    fun onClosed(): ScheduleCardState =
        if (phase == SchedulePhase.Created) copy(phase = SchedulePhase.Hidden, card = null, dismissed = dismissed + (card?.id ?: "")) else this

    val visible get() = phase != SchedulePhase.Hidden && card != null
}

/**
 * The cheap on-device filter: only a message that looks like it proposes a time may leave the phone (and
 * only to the person's own server). A day word, a clock time or a meeting verb, in it / en / fr.
 */
object ScheduleFilter {
    private val rx = Regex(
        "\\b(domani|dopodomani|dopo domani|stasera|oggi|luned[iì]|marted[iì]|mercoled[iì]|gioved[iì]|venerd[iì]|sabato|domenica|" +
            "tomorrow|tonight|today|monday|tuesday|wednesday|thursday|friday|saturday|sunday|next week|" +
            "demain|ce soir|aujourd'hui|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|" +
            "ci vediamo|vediamoci|appuntamento|cena|pranzo|aperitivo|riunione|see you|meet|meeting|dinner|lunch|" +
            "on se voit|rendez-vous|rdv|d[iî]ner|d[eé]jeuner)\\b" +
            "|\\b\\d{1,2}[:h.]\\d{2}\\b|\\b\\d{1,2}\\s?(am|pm|h)\\b|\\balle?\\s+\\d{1,2}\\b|\\b\\d{1,2}[/.]\\d{1,2}\\b",
        RegexOption.IGNORE_CASE,
    )

    fun matches(text: String): Boolean = rx.containsMatchIn(text)

    /** Caps one message to what the server accepts. */
    const val MAX_CHARS = 500
    const val MAX_MESSAGES = 8
}
