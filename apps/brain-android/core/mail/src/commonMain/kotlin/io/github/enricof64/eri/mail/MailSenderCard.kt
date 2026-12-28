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

/** What the person's own address book (on the server) says about a sender: `GET /v1/mail/senders/card`. */
@Serializable
data class SenderContact(
    val name: String = "",
    val company: String = "",
    val job: String = "",
    @SerialName("last_interaction") val lastInteraction: String = "",
    val notes: Int = 0,
)

/** [known] is true when a contact lists exactly this address, false when none does, null when the address book could not be asked (draw nothing). */
@Serializable
data class SenderCard(val address: String = "", val known: Boolean? = null, val contact: SenderContact? = null, val category: String? = null)

/**
 * The sender cards of the open conversation: each address is asked once, only when the server has contacts on, and a failed call just
 * means no card (it is asked again the next time the conversation opens). Read only: nothing here creates or changes a contact.
 */
class SenderCards(private val backend: MailBackend, private val scope: CoroutineScope, private val enabled: () -> Boolean) {
    private val _cards = MutableStateFlow<Map<String, SenderCard>>(emptyMap())
    val cards: StateFlow<Map<String, SenderCard>> = _cards.asStateFlow()
    private val asked = mutableSetOf<String>()

    /** [own] are the person's own addresses: they never get a card. */
    fun ensure(address: String, own: Set<String> = emptySet()) {
        val a = key(address)
        if (!enabled() || a.isEmpty() || a in own.map(::key) || !asked.add(a)) return
        scope.launch {
            try {
                val c = backend.senderCard(a)
                if (c != null && c.known != null) _cards.update { it + (a to c) } else asked.remove(a)
            } catch (e: MailError) { asked.remove(a) }
        }
    }

    companion object {
        private val ADDR = Regex("""^[^\s@<>",;:]{1,64}@[^\s@<>",;:]{1,190}$""")
        /** The lower-case address, or empty when [raw] is not one. */
        fun key(raw: String): String = raw.trim().lowercase().takeIf { ADDR.matches(it) }.orEmpty()
    }
}
