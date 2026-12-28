// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.model

/** What the calendar picker shows: [usable] to choose from, [disabled] only when nothing usable exists, [selected] the preselection. */
data class CalendarChoices(
    val usable: List<CalendarOption>,
    val disabled: List<CalendarOption>,
    val selected: String,
    /** Names shared by more than one visible calendar: only these need the account subtitle to be told apart. */
    val ambiguousNames: Set<String>,
) {
    val isEmpty: Boolean get() = usable.isEmpty() && disabled.isEmpty()
}

object CalendarPicker {
    private val helperWords = listOf(
        "task", "tasks", "attivita", "attività", "to-do", "todo", "reminder", "reminders", "promemoria",
        "birthday", "birthdays", "contact birthdays", "compleanni", "anniversari",
    )

    /** Task lists, reminders and birthday feeds are not places for an appointment. */
    fun isHelper(o: CalendarOption): Boolean {
        val n = o.name.trim().lowercase()
        return helperWords.any { n == it || n.endsWith(" $it") || n.startsWith("$it ") }
    }

    /** True for the ERI-native account (rank first); the app does not hardcode a provider otherwise. */
    fun isNative(o: CalendarOption): Boolean {
        val a = o.account.trim().lowercase()
        return a == "eri" || a.startsWith("eri ") || a.startsWith("eri@") || a.startsWith("eri-")
    }

    /**
     * Writable, non-helper calendars first (ERI-native account first, then by account, then by name; the server order is kept
     * for equal keys). Read-only and helper calendars are hidden, and listed (disabled) only when nothing writable is left.
     * [preferred] (last choice, in order) wins when it is still usable, else the first usable one.
     */
    fun choices(options: List<CalendarOption>, refused: Set<String> = emptySet(), preferred: List<String> = emptyList()): CalendarChoices {
        val ok = options.filter { it.writable && it.name !in refused && !isHelper(it) }
        val sorted = ok.withIndex().sortedWith(
            compareBy<IndexedValue<CalendarOption>>({ if (isNative(it.value)) 0 else 1 }, { it.value.account.lowercase() }, { it.value.name.lowercase() }, { it.index }),
        ).map { it.value }.distinctBy { it.name to it.account }
        val disabled = if (sorted.isEmpty()) options.filter { !it.writable || it.name in refused } else emptyList()
        val sel = preferred.firstOrNull { p -> p.isNotBlank() && sorted.any { it.name == p } } ?: sorted.firstOrNull()?.name.orEmpty()
        val dup = sorted.groupBy { it.name }.filter { it.value.size > 1 }.keys
        return CalendarChoices(sorted, disabled, sel, dup)
    }

    /** `#RRGGBB` as ARGB, or null when [hex] is not one. */
    fun parseColor(hex: String): Long? {
        val h = hex.trim().removePrefix("#")
        if (h.length != 6) return null
        val v = h.toLongOrNull(16) ?: return null
        return 0xFF000000L or v
    }

    private val palette = longArrayOf(0xFF4F8EF7, 0xFF2BAE66, 0xFFE8A33D, 0xFFD9534F, 0xFF8E6BD8, 0xFF2AA8B8, 0xFFD6639F, 0xFF7A8794)

    /** The dot colour: the calendar's own, else a stable one from its name so the same calendar always looks the same. */
    fun dotColor(o: CalendarOption): Long = parseColor(o.color) ?: palette[(o.name.hashCode() and 0x7fffffff) % palette.size]
}
