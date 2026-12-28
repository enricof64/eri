// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.nav

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Navigazione verso una sezione da fuori della barra (deep link, notifiche,
 * «Apri contatto» da una chiamata). HomeScreen cambia sezione; la sezione
 * legge il suo argomento e lo consuma.
 */
object SectionNav {
    private var seq = 0L
    /** Distinguishes two equal requests in a row (a StateFlow drops an equal value); the bus lives on the main thread. */
    private fun nextNonce(): Long = ++seq

    data class Request(
        val section: AppSection,
        val callId: String? = null,
        val contactId: String? = null,
        val contactName: String? = null,
        /** Notifiche: quella da aprire (tocco su una notifica senza deep link). */
        val notificationId: String? = null,
        /** Contatti: open the person page of [contactId] (a `brain://person/<id>` link), not just the contact. */
        val page: Boolean = false,
        val nonce: Long = nextNonce(),
    )

    private val _section = MutableStateFlow<Request?>(null)
    /** Per HomeScreen: quale sezione aprire. */
    val section: StateFlow<Request?> = _section.asStateFlow()

    private val _arg = MutableStateFlow<Request?>(null)
    /** Per la sezione: l'elemento da aprire (consumato con [consumeArg]). */
    val arg: StateFlow<Request?> = _arg.asStateFlow()

    fun open(r: Request) { _arg.value = r; _section.value = r }

    fun openCall(id: String?) = open(Request(AppSection.CHIAMATE, callId = id))

    fun openContact(id: String, name: String?) = open(Request(AppSection.CONTATTI, contactId = id, contactName = name))

    fun openPerson(id: String, name: String?) = open(Request(AppSection.CONTATTI, contactId = id, contactName = name, page = true))

    fun consumeSection() { _section.value = null }

    fun consumeArg(r: Request) { if (_arg.value == r) _arg.value = null }
}
