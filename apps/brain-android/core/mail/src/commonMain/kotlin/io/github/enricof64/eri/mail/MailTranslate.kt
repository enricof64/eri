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

/**
 * `POST .../messages/{id}/ai/translate`: [state] `ready` (with [translation]), `same_language` or `skipped` (`off`). READ-ONLY: the mailbox is never
 * changed and nothing is stored; [warnings] lists figures or addresses of the translation that the original does not contain.
 */
@Serializable
data class TranslateAnswer(
    val state: String = "", val reason: String = "", val translation: String = "",
    @SerialName("source_lang") val sourceLang: String = "", val lang: String = "", val warnings: List<String> = emptyList(), val cut: Boolean = false,
)

sealed interface TranslateUi {
    data object Idle : TranslateUi
    data object Loading : TranslateUi
    /** The translation is shown under the message; the original is one tap away. */
    data class Ready(val text: String, val sourceLang: String, val warnings: List<String>, val cut: Boolean = false) : TranslateUi
    /** The message is already in the phone's language, or the server has translation off. */
    data class Skipped(val reason: String) : TranslateUi
    data class Failed(val code: String) : TranslateUi
}

/**
 * A cheap guess of the language of a text, from its most common small words (en, it, fr, de, es); null when there is no clear winner or the text
 * is short. It only decides whether to OFFER a translation; it never changes anything.
 */
object LangGuess {
    private val OFFERED = setOf("en", "it", "fr")
    private val words = mapOf(
        "en" to setOf("the", "and", "you", "for", "that", "with", "have", "this", "are", "will", "please", "thanks", "from", "your", "not", "can"),
        "it" to setOf("che", "per", "non", "una", "con", "sono", "della", "grazie", "come", "nel", "alla", "anche", "questo", "mia", "vorrei", "buongiorno"),
        "fr" to setOf("les", "des", "pour", "est", "une", "que", "dans", "vous", "nous", "pas", "merci", "avec", "bonjour", "votre", "sur", "mais"),
        "de" to setOf("und", "der", "die", "das", "nicht", "ich", "mit", "ein", "für", "danke", "bitte", "sie", "ist", "wir"),
        "es" to setOf("que", "los", "las", "para", "una", "con", "gracias", "por", "como", "pero", "hola", "usted", "está", "del"),
    )

    fun detect(text: String?): String? {
        val tokens = Regex("[a-zà-ÿ']+").findAll((text ?: "").lowercase()).map { it.value }.take(600).toList()
        if (tokens.size < 12) return null
        val score = words.mapValues { (_, w) -> tokens.count { it in w } }
        val best = score.maxByOrNull { it.value } ?: return null
        val second = score.filterKeys { it != best.key }.values.maxOrNull() ?: 0
        return best.key.takeIf { best.value >= 3 && best.value > second }
    }

    /** «en-GB», «it_IT», «IT» to `en` / `it`; blank for anything else. */
    fun code(tag: String): String = tag.trim().lowercase().replace('_', '-').substringBefore('-').takeIf { it.length == 2 }.orEmpty()

    /** [text] looks written in a language other than [phone] (both known). */
    fun foreign(text: String?, phone: String): String? {
        val mine = code(phone)
        if (mine !in OFFERED) return null                         // the server writes in these; for another phone language «Translate» is still in the menu
        val seen = detect(text) ?: return null
        return seen.takeIf { it != mine }
    }
}

/** Translates single messages of the open conversation on demand; the result lives only in this holder (never in the mailbox, never stored). */
class MessageTranslator(private val backend: MailBackend, private val scope: CoroutineScope, private val mailbox: String, private val lang: () -> String) {
    private val _state = MutableStateFlow<Map<String, TranslateUi>>(emptyMap())
    val state: StateFlow<Map<String, TranslateUi>> = _state.asStateFlow()
    private val jobs = HashMap<String, Job>()

    fun translate(messageId: String) {
        if (_state.value[messageId] == TranslateUi.Loading) return
        _state.value = _state.value + (messageId to TranslateUi.Loading)
        jobs[messageId]?.cancel()
        jobs[messageId] = scope.launch {
            val ui = try {
                val a = backend.translateMessage(mailbox, messageId, lang()) ?: throw MailError(MailErrorKind.NOT_FOUND, "http_404")
                if (a.state == "ready" && a.translation.isNotBlank()) TranslateUi.Ready(a.translation, a.sourceLang, a.warnings, a.cut)
                else TranslateUi.Skipped(a.reason.ifBlank { a.state.ifBlank { "empty" } })
            } catch (e: MailError) { TranslateUi.Failed(e.code) }
            _state.value = _state.value + (messageId to ui)
        }
    }

    /** «Show original»: the translation goes away, the message is as it was. */
    fun hide(messageId: String) { jobs.remove(messageId)?.cancel(); _state.value = _state.value - messageId }
}
