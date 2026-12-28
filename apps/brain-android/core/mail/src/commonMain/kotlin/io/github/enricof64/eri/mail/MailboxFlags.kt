// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** The two per-mailbox switches only the PERSON turns on. [wire] is the settings key of `PATCH /v1/mail/mailboxes/{m}`. */
enum class MailboxFlag(val wire: String) { WRITE("write_enabled"), SEND("send_enabled") }

/** A switch the person asked to turn on and has not confirmed yet. */
data class FlagRequest(val mailbox: String, val flag: MailboxFlag, val provider: String)

/**
 * Turning a switch on takes TWO taps: [request] only remembers what was asked (and sends nothing); [confirm] is the explicit «Turn on» of the
 * dialog and the only call that reaches the server. Turning a switch off is the safe direction and goes straight through [turnOff].
 */
class MailboxFlags(private val backend: MailBackend, private val afterChange: suspend () -> Unit) {
    private val _pending = MutableStateFlow<FlagRequest?>(null)
    val pending: StateFlow<FlagRequest?> = _pending.asStateFlow()
    private val _error = MutableStateFlow<String?>(null)
    val error: StateFlow<String?> = _error.asStateFlow()

    fun request(box: MailboxInfo, flag: MailboxFlag) { _error.value = null; _pending.value = FlagRequest(box.id, flag, box.provider) }
    fun cancel() { _pending.value = null }
    fun dismissError() { _error.value = null }

    suspend fun confirm() {
        val r = _pending.value ?: return
        _pending.value = null
        apply(r.mailbox, r.flag, true)
    }

    suspend fun turnOff(mailbox: String, flag: MailboxFlag) = apply(mailbox, flag, false)

    private suspend fun apply(mailbox: String, flag: MailboxFlag, on: Boolean) {
        try { backend.setMailboxFlag(mailbox, flag, on); _error.value = null; afterChange() } catch (e: MailError) { _error.value = e.code }
    }
}
