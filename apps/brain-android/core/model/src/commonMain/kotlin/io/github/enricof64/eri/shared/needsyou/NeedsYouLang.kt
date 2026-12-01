// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.needsyou

/**
 * The `lang` of `GET /v1/app/needs-you`: the server accepts exactly `en`, `it` or `fr` and answers 422 to anything else,
 * which would make the card silently disappear on a phone set to another language. So only those three are sent; any
 * other language is left out and the server answers in its own default.
 */
object NeedsYouLang {
    private val SUPPORTED = setOf("en", "it", "fr")

    /** `it-IT`, `IT`, `it_CH` -> `it`; `de`, blank or null -> null (no parameter). */
    fun param(language: String?): String? =
        language?.trim()?.lowercase()?.take(2)?.takeIf { it in SUPPORTED }
}
