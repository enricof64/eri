// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.model

/**
 * The per-person name of the conversational assistant (`/v1/me` → `assistant_name`).
 * ERI stays the name of the platform and of its modules; this is only the speaker's voice.
 *
 * The server is the authority (it validates on write and sanitises on read); [precheck]
 * only gives the settings field an instant, localisable answer. [isolate] is mandatory at
 * render time: the server strips bidi controls from the name, so a right-to-left name next
 * to left-to-right text must be isolated by the UI.
 */
/** The assistant's name as the server resolved it, and where it comes from ([AssistantNames.Source]). */
data class AssistantNameInfo(val name: String, val source: String?) {
    /** The person set it themselves (a reset to the default is then possible). */
    val isOwn: Boolean get() = source == AssistantNames.Source.USER
}

object AssistantNames {
    const val MAX_LEN = 24
    const val FSI = '⁨'
    const val PDI = '⁩'

    /** Why [precheck] refused a name; the settings screen maps each to a message. */
    enum class Problem { EMPTY, TOO_LONG, NO_LETTER, BAD_CHAR }

    /** What the server says about the name's origin (`assistant_name_source`). */
    object Source {
        const val USER = "user"
        const val INSTANCE = "instance"
        const val DEFAULT = "default"
    }

    /**
     * The name wrapped in first-strong isolates (Unicode FSI … PDI), so it can never
     * reorder the text around it. Blank in → blank out. Use it for every name rendered
     * inside a sentence, a title or a notification.
     */
    fun isolate(name: String): String {
        val n = name.trim().filter { it != FSI && it != PDI }
        return if (n.isEmpty()) "" else "$FSI$n$PDI"
    }

    /** The name to show: the server's value, else the cached one, else [fallback]. Never blank. */
    fun resolve(server: String?, cached: String?, fallback: String): String =
        server.orEmpty().trim().ifEmpty { cached.orEmpty().trim() }.ifEmpty { fallback }

    /**
     * The name a server sent, as far as it may be cached and shown in system UI: trimmed, and null (= keep the cached one or the
     * default) when it is empty or [precheck] refuses it (too long, odd characters). A server that sends such a name is not trusted with it.
     */
    fun acceptFromServer(raw: String?): String? {
        val n = raw?.trim().orEmpty()
        return if (n.isEmpty() || precheck(n) != null) null else n
    }

    /** Null = looks acceptable; the server still has the last word. Surrogate pairs (letters outside the BMP) are left to it. */
    fun precheck(raw: String): Problem? {
        val s = raw.trim()
        if (s.isEmpty()) return Problem.EMPTY
        var letters = 0
        var length = 0
        for (c in s) {
            if (c.isLowSurrogate()) continue
            length++
            when {
                c.isLetter() || c.isHighSurrogate() -> letters++
                c.isDigit() || c == ' ' || c == '-' || c == '\'' || c == '’' -> {}
                c.category == CharCategory.NON_SPACING_MARK || c.category == CharCategory.COMBINING_SPACING_MARK ||
                    c.category == CharCategory.ENCLOSING_MARK -> {}
                else -> return Problem.BAD_CHAR
            }
        }
        return when {
            length > MAX_LEN -> Problem.TOO_LONG
            letters == 0 -> Problem.NO_LETTER
            else -> null
        }
    }
}
