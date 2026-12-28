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

/** One way out a message's own headers offer: `one_click` (the server calls [host]) or `mailto` (a note to [to]). Never a full link: it may carry a token. */
@Serializable
data class UnsubMethod(val method: String = "", val host: String = "", val to: String = "")

/** `GET .../messages/{id}/unsubscribe`. [linkOnly]: the sender only gives a web page, which the app does not open for the person. */
@Serializable
data class UnsubOffer(val methods: List<UnsubMethod> = emptyList(), @SerialName("link_only") val linkOnly: Boolean = false, val host: String = "")

/** `POST .../unsubscribe`: for `one_click` [status] is done / redirect / refused / error; for `mailto` the answer carries a draft card. */
@Serializable
data class UnsubReply(
    val method: String = "", val status: String = "", val host: String = "",
    @SerialName("card_id") val cardId: String = "", val nonce: String = "", val card: CardView = CardView(),
)

sealed interface UnsubState {
    data object Loading : UnsubState
    data class Offer(val offer: UnsubOffer) : UnsubState
    data object Working : UnsubState
    /** A one-click call was made: [status] is what the sender answered. */
    data class Done(val status: String, val host: String) : UnsubState
    /** A mailto draft the person reads before sending. */
    data class Review(val answer: ComposeAnswer) : UnsubState
    data class Sending(val answer: ComposeAnswer) : UnsubState
    /** Sent: [Undo] works inside the server's window. */
    data class Sent(val answer: ComposeAnswer) : UnsubState
    data class Failed(val code: String) : UnsubState
}

/**
 * The unsubscribe assistant of one open conversation. It only SHOWS what the message offers until the person taps ONE named method for ONE
 * message; a `mailto` is only a draft that the person reads and sends like any answer. State per message id.
 */
class UnsubscribeController(private val backend: MailBackend, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow<Map<String, UnsubState>>(emptyMap())
    val state: StateFlow<Map<String, UnsubState>> = _state.asStateFlow()
    private val mailboxOf = mutableMapOf<String, String>()

    private fun set(mid: String, s: UnsubState?) = _state.update { if (s == null) it - mid else it + (mid to s) }
    private fun code(e: MailError) = e.code

    fun open(mailbox: String, mid: String) {
        mailboxOf[mid] = mailbox
        set(mid, UnsubState.Loading)
        scope.launch {
            try {
                val o = backend.unsubscribeOffer(mailbox, mid)
                set(mid, if (o == null) UnsubState.Failed("mail.unsubscribe_unavailable") else UnsubState.Offer(o))
            } catch (e: MailError) { set(mid, UnsubState.Failed(code(e))) }
        }
    }

    /** The person's tap on one method (`one_click` or `mailto`). */
    fun run(mid: String, method: String) {
        val mailbox = mailboxOf[mid] ?: return
        if (_state.value[mid] !is UnsubState.Offer) return
        set(mid, UnsubState.Working)
        scope.launch {
            try {
                val r = backend.unsubscribe(mailbox, mid, method) ?: throw MailError(MailErrorKind.NOT_FOUND, "mail.unsubscribe_unavailable")
                set(mid, if (method == "mailto") UnsubState.Review(ComposeAnswer(r.cardId, r.nonce, r.card.copy(id = r.cardId.ifBlank { r.card.id }))) else UnsubState.Done(r.status, r.host))
            } catch (e: MailError) { set(mid, UnsubState.Failed(code(e))) }
        }
    }

    fun send(mid: String) {
        val a = (_state.value[mid] as? UnsubState.Review)?.answer ?: return
        set(mid, UnsubState.Sending(a))
        scope.launch {
            try { val c = backend.sendReviewedCard(a); set(mid, UnsubState.Sent(a.copy(card = c))) }
            catch (e: MailError) { set(mid, UnsubState.Failed(code(e))) }
        }
    }

    /** Stops a sent note inside its undo window. Returns false (through [onLate]) when the window is over. */
    fun undo(mid: String, onLate: () -> Unit = {}) {
        val a = (_state.value[mid] as? UnsubState.Sent)?.answer ?: return
        scope.launch { try { backend.cardUndo(a.cardId, a.nonce); set(mid, null) } catch (e: MailError) { onLate() } }
    }

    /** Close the panel; a draft not sent is thrown away on the server. */
    fun close(mid: String) {
        val cur = _state.value[mid]
        set(mid, null)
        if (cur is UnsubState.Review) scope.launch { try { backend.cardDiscard(cur.answer.cardId, cur.answer.nonce) } catch (e: MailError) { /* it expires by itself */ } }
    }
}
