// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class InvitePerson(val name: String = "", val addr: String = "") {
    val display: String get() = MailText.clean(name.ifBlank { addr })
}

@Serializable
data class InviteAttendee(val name: String = "", val addr: String = "", val partstat: String = "", val role: String = "")

/**
 * The calendar invitation a message carries (`GET .../messages/{id}/invite`). [start] / [end] are ISO local or zoned times as the server read
 * them; [me] is the person's own answer so far (`ACCEPTED`, `DECLINED`, `TENTATIVE`, `NEEDS-ACTION`) when they are on the list.
 */
@Serializable
data class InviteInfo(
    val method: String = "", val uid: String = "", val title: String = "", val start: String = "", val end: String? = null,
    @SerialName("all_day") val allDay: Boolean = false, val tz: String = "", @SerialName("tz_unknown") val tzUnknown: Boolean = false,
    val place: String = "", val recurring: Boolean = false, val cancelled: Boolean = false,
    val organizer: InvitePerson? = null, val attendees: List<InviteAttendee> = emptyList(), val me: String? = null,
) {
    /** Only a plain request can be answered from here (never a cancellation, a reply or a counter-proposal). */
    val answerable: Boolean get() = !cancelled && (method.isBlank() || method == "REQUEST")
}

@Serializable
internal data class InviteEnvelope(val invite: InviteInfo? = null)

/** The three answers the server takes (`response` of `POST .../invite/answer`). */
enum class InviteResponse(val wire: String) { ACCEPT("accept"), TENTATIVE("tentative"), DECLINE("decline") }

/** Does this message carry a calendar part? (the server names an inline one `invite.ics`) */
fun ThreadMessage.hasCalendarPart(): Boolean = attachments.any { a -> a.mime.lowercase().let { it == "text/calendar" || it == "application/ics" } || a.name.lowercase().endsWith(".ics") }

/** One moment as the screen writes it: the date and, unless the event lasts all day, `HH:MM`. */
data class InviteStamp(val year: Int, val month: Int, val day: Int, val hm: String?)

/** [exact] is false when the server gave a time with no zone: it is shown as written. */
data class InviteWhen(val start: InviteStamp, val end: InviteStamp?, val allDay: Boolean, val exact: Boolean) {
    val endsSameDay: Boolean get() = end != null && end.year == start.year && end.month == start.month && end.day == start.day
}

object InviteFormat {
    private val ZONE = Regex("(Z|[+-]\\d{2}:?\\d{2})$")

    /** The start and end in the zone [offsetMin] minutes east of UTC, or null when the start is not a date. */
    fun whenOf(inv: InviteInfo, offsetMin: Int): InviteWhen? {
        if (inv.allDay) {
            val s = date(inv.start) ?: return null
            return InviteWhen(s, null, allDay = true, exact = true)
        }
        val exact = ZONE.containsMatchIn(inv.start)
        val s = stamp(inv.start, offsetMin) ?: return null
        val e = inv.end?.takeIf { exact && ZONE.containsMatchIn(it) }?.let { stamp(it, offsetMin) }
        return InviteWhen(s, e, allDay = false, exact = exact)
    }

    /** False for a time with no zone (shown as written); an all-day event is exact. */
    fun isExact(inv: InviteInfo, offsetMin: Int): Boolean = whenOf(inv, offsetMin)?.exact ?: true

    private fun date(iso: String): InviteStamp? {
        if (iso.length < 10 || iso[4] != '-' || iso[7] != '-') return null
        val y = iso.substring(0, 4).toIntOrNull() ?: return null
        val m = iso.substring(5, 7).toIntOrNull() ?: return null
        val d = iso.substring(8, 10).toIntOrNull() ?: return null
        return InviteStamp(y, m, d, null)
    }

    private fun stamp(iso: String, offsetMin: Int): InviteStamp? {
        if (!ZONE.containsMatchIn(iso)) {                      // floating time: the digits as written
            val d = date(iso) ?: return null
            return if (iso.length >= 16 && (iso[10] == 'T' || iso[10] == ' ')) d.copy(hm = iso.substring(11, 16)) else d
        }
        val ms = MailDates.epochMs(iso) ?: return null
        val local = MailDates.iso(ms + offsetMin * 60_000L)
        return InviteStamp(local.substring(0, 4).toInt(), local.substring(5, 7).toInt(), local.substring(8, 10).toInt(), local.substring(11, 16))
    }
}

/** Where the answer to an invitation stands. Nothing leaves before the person taps Send on the draft. */
sealed interface InviteAnswerState {
    data object Idle : InviteAnswerState
    data class Making(val response: InviteResponse) : InviteAnswerState
    /** The server says the organiser is not the sender: the person must confirm before a draft is made. */
    data class NeedsConfirm(val response: InviteResponse) : InviteAnswerState
    data class Review(val response: InviteResponse, val answer: ComposeAnswer) : InviteAnswerState
    data class Sending(val response: InviteResponse, val answer: ComposeAnswer) : InviteAnswerState
    data class Sent(val response: InviteResponse, val answer: ComposeAnswer) : InviteAnswerState
    data class Failed(val code: String) : InviteAnswerState
}

/** One message's invitation: still loading, none, or shown with its answer state. */
data class InviteUi(val loading: Boolean = true, val invite: InviteInfo? = null, val answer: InviteAnswerState = InviteAnswerState.Idle)

/**
 * The invitation panels of one open conversation. [load] reads the invitation (once per message, only for a message with a calendar part);
 * answering makes a DRAFT on the server, the person reads who it goes to, and only their tap on Send sends it (undo window as for any message).
 */
class InviteController(private val backend: MailBackend, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow<Map<String, InviteUi>>(emptyMap())
    val state: StateFlow<Map<String, InviteUi>> = _state.asStateFlow()
    private val mailboxOf = mutableMapOf<String, String>()

    private fun upd(mid: String, f: (InviteUi) -> InviteUi) = _state.update { m -> m[mid]?.let { m + (mid to f(it)) } ?: m }
    private fun answer(mid: String, a: InviteAnswerState) = upd(mid) { it.copy(answer = a) }

    fun load(mailbox: String, mid: String) {
        if (mid in mailboxOf) return
        mailboxOf[mid] = mailbox
        _state.update { it + (mid to InviteUi()) }
        scope.launch {
            val inv = try { backend.invite(mailbox, mid) } catch (e: MailError) { null }
            upd(mid) { it.copy(loading = false, invite = inv) }
        }
    }

    /** The person's tap on Accept / Maybe / Decline; [organizerConfirmed] after they saw that the organiser is not the sender. */
    fun respond(mid: String, response: InviteResponse, organizerConfirmed: Boolean = false) {
        val mailbox = mailboxOf[mid] ?: return
        val cur = _state.value[mid]?.answer
        if (cur !is InviteAnswerState.Idle && cur !is InviteAnswerState.Failed && cur !is InviteAnswerState.NeedsConfirm) return
        answer(mid, InviteAnswerState.Making(response))
        scope.launch {
            try {
                val a = backend.inviteAnswer(mailbox, mid, response, organizerConfirmed) ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.invites_disabled")
                answer(mid, InviteAnswerState.Review(response, a.copy(card = a.card.copy(id = a.cardId.ifBlank { a.card.id }))))
            } catch (e: MailError) {
                answer(mid, if (e.code.removePrefix("mail.") == "invite_organizer_differs" && !organizerConfirmed) InviteAnswerState.NeedsConfirm(response) else InviteAnswerState.Failed(e.code))
            }
        }
    }

    fun confirmOrganizer(mid: String) { (_state.value[mid]?.answer as? InviteAnswerState.NeedsConfirm)?.let { respond(mid, it.response, organizerConfirmed = true) } }

    fun send(mid: String) {
        val r = _state.value[mid]?.answer as? InviteAnswerState.Review ?: return
        answer(mid, InviteAnswerState.Sending(r.response, r.answer))
        scope.launch {
            try {
                val a = r.answer
                val c = backend.cardSend(a.cardId, a.nonce, SendMode.NOW, a.card.account, CardFields(a.card.to, a.card.cc, a.card.subject, a.card.body))
                answer(mid, InviteAnswerState.Sent(r.response, a.copy(card = c)))
            } catch (e: MailError) { answer(mid, InviteAnswerState.Failed(e.code)) }
        }
    }

    /** Stops a sent answer inside its undo window; [onLate] runs when the window is over. */
    fun undo(mid: String, onLate: () -> Unit = {}) {
        val s = _state.value[mid]?.answer as? InviteAnswerState.Sent ?: return
        scope.launch { try { backend.cardUndo(s.answer.cardId, s.answer.nonce); answer(mid, InviteAnswerState.Idle) } catch (e: MailError) { onLate() } }
    }

    /** Throws a draft that was not sent away (on the server too). Also closes a failure or a confirmation question. */
    fun cancel(mid: String) {
        val cur = _state.value[mid]?.answer
        answer(mid, InviteAnswerState.Idle)
        if (cur is InviteAnswerState.Review) scope.launch { try { backend.cardDiscard(cur.answer.cardId, cur.answer.nonce) } catch (e: MailError) { /* it expires by itself */ } }
    }
}
