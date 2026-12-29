// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * WhatsApp's missed calls in Recenti (SPEC §895). WhatsApp calls never reach the system call log, so the only
 * trace on the phone is WhatsApp's own «missed call» notification. The listener hands this object the few fields of
 * a notification posted by WhatsApp; it keeps a name, a time and «video or not» — never the text of a message.
 */
object WaMissed {
    /** WhatsApp and WhatsApp Business: the only notifications the listener ever looks at. */
    val PACKAGES = setOf("com.whatsapp", "com.whatsapp.w4b")

    /** `Notification.CATEGORY_MISSED_CALL`, spelled out so the domain stays platform-free. */
    const val CATEGORY_MISSED_CALL = "missed_call"

    /** What a missed-call notification says in the languages WhatsApp ships here (voice or video). */
    private const val WORDS =
        "(?:(?:chiamata|videochiamata|appel|llamada|videollamada|chamada|videochamada|anruf|videoanruf).{0,24}" +
            "(?:persa|persi|senza risposta|manqu[eé]e?s?|perdida|perdidas|verpasst)|" +
            "(?:missed|verpasster).{0,16}(?:call|anruf|voice|video|vid[eé]o))"

    /** The WHOLE line must be the phrase (optionally led by a count): a friend's message that quotes it is not a call. */
    private val PHRASE = Regex("^\\s*(?:\\d+\\s+)?$WORDS\\s*$", RegexOption.IGNORE_CASE)
    private val VIDEO = Regex("video|vid[eé]o", RegexOption.IGNORE_CASE)

    /** What happened: a call that rang out ([MISSED]), one the person answered ([RECEIVED]) or one they started ([PLACED]). */
    enum class Kind { MISSED, RECEIVED, PLACED }

    data class Event(
        val key: String, val name: String, val video: Boolean, val atMillis: Long, val pkg: String,
        val kind: Kind = Kind.MISSED, val durationSeconds: Long = 0,
    ) {
        /** The Recenti row: a call with [name], no number, tagged as coming from WhatsApp. */
        fun toRecentCall() = RecentCall(
            id = ID_BASE + (key.hashCode().toLong() and 0x7fffffffL), number = "", name = name,
            kind = when (kind) { Kind.MISSED -> RecentKind.MISSED; Kind.RECEIVED -> RecentKind.INCOMING; Kind.PLACED -> RecentKind.OUTGOING },
            atMillis = atMillis, durationSeconds = durationSeconds, source = SOURCE, video = video,
        )
    }

    const val SOURCE = "whatsapp"

    /** Ids of these rows start here, far above any call-log `_id`, so the two never collide. */
    const val ID_BASE = 1_000_000_000_000L

    fun isWaRow(id: Long): Boolean = id >= ID_BASE

    /**
     * The missed call a WhatsApp notification announces, or null when it is anything else (a message, a group, a
     * summary, any other app). [title] and [text] are looked at only to recognise the phrase and take the name.
     */
    fun parse(pkg: String?, category: String?, title: String?, text: String?, postTime: Long): Event? {
        if (pkg !in PACKAGES) return null
        val t = title?.trim().orEmpty()
        val x = text?.trim().orEmpty()
        val titleSays = PHRASE.containsMatchIn(t)
        val textSays = PHRASE.containsMatchIn(x)
        val byCategory = category == CATEGORY_MISSED_CALL
        if (!titleSays && !textSays && !byCategory) return null
        // the name is the title; when the title is the phrase itself (some versions), it is the text
        val name = (if (titleSays && !textSays) x else t).takeIf { it.isNotBlank() && !PHRASE.containsMatchIn(it) } ?: return null
        val video = VIDEO.containsMatchIn(t) || VIDEO.containsMatchIn(x)
        return Event(key = "$pkg|$name|$postTime", name = name, video = video, atMillis = postTime, pkg = pkg!!)
    }
}
