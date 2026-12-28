// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive

/**
 * One thing the server found in a conversation. [kind] is `date` (an event: [start], optional [end], [allDay]), `task` ([title], optional [due])
 * `commitment` ([text], [direction], optional [due]), `code` (a one-time code to copy) or `payment` (an amount to pay: [amount], [currency], optional [issuer], [due], [reference]). [quote] is the passage of the mail that backs it. [status] is `proposed`, `accepted` or
 * `dismissed`; [made] says what an accepted proposal created (`calendar:..`, `task:..`, `commitment:..`).
 */
@Serializable
data class ExtractProposal(
    val id: String = "", val kind: String = "", val title: String = "", val text: String = "", val start: String = "", val end: String = "",
    @SerialName("all_day") val allDay: Boolean = false, val due: String = "", val direction: String = "", val quote: String = "",
    val status: String = "proposed", val made: String = "",
    /** `code`: the one-time code as written, and how long the text says it is valid (0 = it does not say). */
    val code: String = "", @SerialName("valid_minutes") val validMinutes: Int = 0,
    /** `payment`: only what the mail states; empty when it does not. */
    val amount: String = "", val currency: String = "", val issuer: String = "", val reference: String = "",
) {
    /** The line the card shows. */
    val label: String get() = (if (kind == "commitment") text else title).trim()
    val proposed: Boolean get() = status == "proposed"
}

/** `GET|POST .../threads/{tid}/ai/extract`: [state] is `ready` or `skipped` (`off`); a GET carries only the stored [proposals]. Nothing is created by this call. */
@Serializable
data class ExtractAnswer(val state: String = "", val reason: String = "", val proposals: List<ExtractProposal> = emptyList(), val cached: Boolean = false)

/** The answer to one decision: [status] `accepted` or `dismissed`. */
@Serializable
data class ExtractDecision(val id: String = "", val status: String = "", val made: String = "")

sealed interface ExtractUi {
    data object Idle : ExtractUi
    data object Loading : ExtractUi
    /** [proposals] may hold decided ones too (shown as done); [note] is the error code of the last decision that failed, if any. */
    data class Ready(val proposals: List<ExtractProposal>, val note: String? = null) : ExtractUi
    /** The server looked and found nothing worth proposing (or the mailbox's extraction is off: [reason] `off`). */
    data class Nothing(val reason: String) : ExtractUi
    data class Failed(val code: String) : ExtractUi
}

/**
 * The «Extract with ERI» card of one conversation. [peek] shows what the server stored, with no model; [find] asks one. [accept] and [dismiss]
 * are one tap each and the only way anything is created: nothing happens by itself.
 */
class ExtractController(private val backend: MailBackend, private val scope: CoroutineScope, private val mailbox: String, private val tid: String) {
    private val _state = MutableStateFlow<ExtractUi>(ExtractUi.Idle)
    val state: StateFlow<ExtractUi> = _state.asStateFlow()
    private var job: Job? = null

    fun peek() {
        if (_state.value != ExtractUi.Idle) return
        scope.launch {
            val a = try { backend.extractProposals(mailbox, tid, run = false) } catch (e: MailError) { null }
            if (_state.value == ExtractUi.Idle && a != null && a.proposals.isNotEmpty()) _state.value = ExtractUi.Ready(a.proposals)
        }
    }

    fun find() {
        job?.cancel()
        _state.value = ExtractUi.Loading
        job = scope.launch {
            _state.value = try {
                val a = backend.extractProposals(mailbox, tid, run = true) ?: throw MailError(MailErrorKind.NOT_FOUND, "http_404")
                when {
                    a.state == "skipped" -> ExtractUi.Nothing(a.reason.ifBlank { "off" })
                    a.proposals.isEmpty() -> ExtractUi.Nothing("empty")
                    else -> ExtractUi.Ready(a.proposals)
                }
            } catch (e: MailError) { ExtractUi.Failed(e.code) }
        }
    }

    /** [target] is only for a payment: `task` (a reminder, the default) or `calendar` (an all-day event on the due date). */
    fun accept(id: String, target: String = "") = decide(id, true, target)
    fun dismiss(id: String) = decide(id, false)

    /** The one-time codes the server found (not set aside), or null while the server has not answered: then the on-phone matcher is the fallback. */
    fun serverCodes(): List<String>? = codesOf(_state.value)

    private fun decide(id: String, accept: Boolean, target: String = "") {
        val cur = _state.value as? ExtractUi.Ready ?: return
        if (cur.proposals.firstOrNull { it.id == id }?.proposed != true) return
        scope.launch {
            _state.value = try {
                val d = backend.extractDecide(mailbox, tid, id, accept, target) ?: throw MailError(MailErrorKind.NOT_FOUND, "http_404")
                val now = (_state.value as? ExtractUi.Ready ?: cur)
                ExtractUi.Ready(now.proposals.map { if (it.id == id) it.copy(status = d.status.ifBlank { if (accept) "accepted" else "dismissed" }, made = d.made) else it })
            } catch (e: MailError) { ExtractUi.Ready((_state.value as? ExtractUi.Ready ?: cur).proposals, note = e.code) }
        }
    }
}

/** The codes of a state the server has answered ([ExtractUi.Ready] or «found nothing»), `null` when it has not (idle, loading, failed, switched off). */
fun codesOf(s: ExtractUi): List<String>? = when (s) {
    is ExtractUi.Ready -> s.proposals.filter { it.kind == "code" && it.status != "dismissed" && it.code.isNotBlank() }.map { it.code }
    is ExtractUi.Nothing -> if (s.reason == "empty") emptyList() else null
    else -> null
}

/** `GET .../messages/{id}/source`: the headers the server keeps (name -> value) and the text. */
@Serializable
data class MessageSourceWire(val headers: Map<String, JsonElement> = emptyMap(), val text: String = "")

data class MessageSource(val headers: List<Pair<String, String>>, val text: String) {
    companion object {
        fun of(w: MessageSourceWire) = MessageSource(
            w.headers.map { (k, v) -> k to (if (v is JsonArray) v.joinToString(", ") { (it as? JsonPrimitive)?.content ?: it.toString() } else (v as? JsonPrimitive)?.content ?: v.toString()) }
                .filter { it.second.isNotBlank() },
            w.text,
        )
    }
}

/**
 * One-time codes in a message («your code is 482913»), found on the phone with no model: a code is a run of 4 to 8 digits (or letters and
 * digits, with a digit in them) that comes right after a word like code / codice / PIN / OTP. Offered to copy, never acted on.
 */
object MailCodes {
    private val keyword = Regex("""(?i)\b(?:codes?|codice|codigo|otp|pin|passcode|password|mot de passe)\b""")
    private val token = Regex("""[0-9]{3}[ -][0-9]{3}|[A-Za-z0-9]+""")

    fun find(text: String?, max: Int = 3): List<String> {
        if (text.isNullOrBlank()) return emptyList()
        val body = text.take(6000)
        val out = LinkedHashSet<String>()
        for (k in keyword.findAll(body)) {
            val tail = body.substring(k.range.last + 1).take(60).substringBefore('\n')
            // the first word within a few words of the keyword that looks like a code: 4-8 letters/digits with a digit in it, or 3+3 digits
            val hit = token.findAll(tail).take(6).map { it.value }.firstOrNull { c ->
                val plain = c.replace(" ", "").replace("-", "")
                c.any(Char::isDigit) && (plain.length in 4..8) && !(plain.length == 4 && plain.toIntOrNull() in 1990..2100)
            }
            if (hit != null) out += hit
            if (out.size >= max) break
        }
        return out.toList()
    }
}
