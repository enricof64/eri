// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.Serializable

/** One fact about a message worth a second look (`GET .../messages/{id}/signals`). [code] is stable, [level] is `warn` or `info`, [detail] a host or a name. */
@Serializable
data class MessageSignal(val code: String = "", val level: String = "info", val detail: String = "") {
    val warn: Boolean get() = level == "warn"
}

@Serializable
internal data class SignalsAnswer(val signals: List<MessageSignal> = emptyList())

object MessageSignals {
    /** The codes the screens have words for; anything else is dropped (a newer server never shows a raw code). */
    val KNOWN = setOf(
        "name_has_other_address", "reply_to_differs", "auth_failed", "auth_absent", "link_punycode", "link_mixed_script", "link_lookalike",
        "link_text_differs", "link_ip_host", "attachment_runs", "attachment_double_extension",
    )

    /** What to draw: known codes only, warnings first, each (code, detail) once. */
    fun shown(found: List<MessageSignal>): List<MessageSignal> =
        found.filter { it.code in KNOWN }.distinctBy { it.code to it.detail }.sortedBy { if (it.warn) 0 else 1 }
}

/** The signals of the messages of one open conversation: asked once per opened message, only when the server has them on; a failure just means no panel. */
class SignalCards(private val backend: MailBackend, private val scope: CoroutineScope, private val enabled: () -> Boolean) {
    private val _found = MutableStateFlow<Map<String, List<MessageSignal>>>(emptyMap())
    val found: StateFlow<Map<String, List<MessageSignal>>> = _found.asStateFlow()
    private val asked = mutableSetOf<String>()

    fun ensure(mailbox: String, messageId: String) {
        if (!enabled() || !asked.add(messageId)) return
        scope.launch {
            try { _found.update { it + (messageId to MessageSignals.shown(backend.signals(mailbox, messageId))) } } catch (e: MailError) { asked.remove(messageId) }
        }
    }
}
