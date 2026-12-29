// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * `GET|POST .../messages/{id}/ai/finance-order` («Send to the Finance agent»): [state] is `none` (nothing sent), `pending` (the approval card waits
 * on the phone), `recorded`, `rejected` (denied, expired or failed), `needs_info` ([missing] says what to add or fix, [choices] lists the accounts
 * when the account was not clear), `duplicate` (already in the ledger), `unavailable` or `off`. [summary] is the order as the card shows it. Nothing
 * is recorded by the call itself: only the person's approval on the phone records.
 */
@Serializable
data class FinanceOrderAnswer(
    val state: String = "none", val summary: String = "", val missing: List<String> = emptyList(), val choices: List<String> = emptyList(),
    @SerialName("approval_id") val approvalId: String = "", val again: Boolean = false,
)

sealed interface FinanceOrderUi {
    data object Sending : FinanceOrderUi
    /** What the server said last. [Answer.state] `none` is never kept: it means nothing was sent. */
    data class Answer(val state: String, val summary: String = "", val missing: List<String> = emptyList(), val choices: List<String> = emptyList()) : FinanceOrderUi
    data class Failed(val code: String) : FinanceOrderUi
}

/**
 * «Send to the Finance agent» for the messages of the open conversation. [send] is one tap and the only thing that asks the server; [peek] reads the
 * state of a message that was sent before (no model). The result lives only in this holder: the state of record is the server's approval.
 */
class FinanceOrderSender(private val backend: MailBackend, private val scope: CoroutineScope, private val mailbox: String) {
    private val _state = MutableStateFlow<Map<String, FinanceOrderUi>>(emptyMap())
    val state: StateFlow<Map<String, FinanceOrderUi>> = _state.asStateFlow()

    fun peek(messageId: String) {
        if (_state.value.containsKey(messageId)) return
        scope.launch {
            val a = try { backend.financeOrder(mailbox, messageId, send = false) } catch (e: MailError) { null }
            if (a != null && a.state != "none" && !_state.value.containsKey(messageId)) _state.value = _state.value + (messageId to a.toUi())
        }
    }

    fun send(messageId: String) {
        if (_state.value[messageId] == FinanceOrderUi.Sending) return
        _state.value = _state.value + (messageId to FinanceOrderUi.Sending)
        scope.launch {
            val ui = try {
                (backend.financeOrder(mailbox, messageId, send = true) ?: throw MailError(MailErrorKind.NOT_FOUND, "http_404")).toUi()
            } catch (e: MailError) { FinanceOrderUi.Failed(e.code) }
            _state.value = _state.value + (messageId to ui)
        }
    }

    /** Looks the state up again (after the person answered the card on the phone). */
    fun refresh(messageId: String) {
        scope.launch {
            val a = try { backend.financeOrder(mailbox, messageId, send = false) } catch (e: MailError) { null }
            if (a != null && a.state != "none") _state.value = _state.value + (messageId to a.toUi())
        }
    }

    private fun FinanceOrderAnswer.toUi() = FinanceOrderUi.Answer(state, summary, missing, choices)
}
