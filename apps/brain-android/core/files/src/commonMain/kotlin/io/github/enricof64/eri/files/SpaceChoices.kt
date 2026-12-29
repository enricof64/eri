// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/** Where a space sits in the chooser. [SUGGESTED] holds To sort (when offered) and the space used last. */
enum class SpaceGroup { SUGGESTED, MINE, FAMILY, PROJECTS }

/** Which icon a row gets. */
enum class SpaceIcon { INBOX, PERSONAL, FAMILY, WORK, PROJECT }

/** The line under the name: who the space belongs to, or why it is suggested. */
enum class SpaceNote { INBOX, LAST_USED, YOURS, FAMILY, OWNER, READ_ONLY }

/** One row of the chooser. [space] is null for the To sort row. [owner] is the space's scope when [note] is [SpaceNote.OWNER]. */
data class SpaceChoice(val space: Space?, val title: String, val group: SpaceGroup, val icon: SpaceIcon, val note: SpaceNote, val owner: String = "") {
    val key: String get() = space?.name ?: INBOX_KEY
    val isInbox: Boolean get() = space == null

    companion object { const val INBOX_KEY = "\u0000to-sort" }
}

/**
 * The space chooser as logic, shared by the add flow, "Move to" and "Save to Files": a readable name instead of the slug, an icon and a
 * note per row, groups (Suggested / Mine / Family / Projects) and a search over names. Pure: the screen only draws it.
 */
object SpaceChoices {
    /** Above this many spaces the chooser shows a search field. */
    const val SEARCH_FROM = 8

    private val FAMILY_SCOPES = setOf("family", "famiglia")

    /** `personal-nova` -> `Nova`, `house_costs` -> `House costs`: the slug made readable. Never empty. */
    fun readableName(slug: String): String {
        val base = slug.removePrefix("personal-").removePrefix("personal_").ifBlank { slug }
        val words = base.split('-', '_', ' ').filter { it.isNotEmpty() }.joinToString(" ")
        return words.replaceFirstChar { it.uppercase() }.ifBlank { slug }
    }

    fun groupOf(s: Space): SpaceGroup = when {
        s.scope.lowercase() in FAMILY_SCOPES || s.kind.lowercase() in FAMILY_SCOPES -> SpaceGroup.FAMILY
        s.kind.lowercase() == "personal" -> SpaceGroup.MINE
        else -> SpaceGroup.PROJECTS
    }

    fun iconOf(s: Space): SpaceIcon = when (groupOf(s)) {
        SpaceGroup.FAMILY -> SpaceIcon.FAMILY
        SpaceGroup.MINE -> SpaceIcon.PERSONAL
        else -> if (s.kind.lowercase() in setOf("work", "lavoro")) SpaceIcon.WORK else SpaceIcon.PROJECT
    }

    private fun noteOf(s: Space): SpaceNote = when {
        s.spaceRole == SpaceRole.READ -> SpaceNote.READ_ONLY
        groupOf(s) == SpaceGroup.FAMILY -> SpaceNote.FAMILY
        groupOf(s) == SpaceGroup.MINE -> SpaceNote.YOURS
        else -> SpaceNote.OWNER
    }

    private fun choice(s: Space, group: SpaceGroup = groupOf(s), note: SpaceNote = noteOf(s)) =
        SpaceChoice(s, readableName(s.name), group, iconOf(s), note, owner = s.scope)

    /**
     * The rows in display order. [inbox] adds the To sort row first; [last] (when still among [spaces]) comes next under Suggested and is
     * not repeated below. A non-blank [query] keeps the rows whose readable name or slug contains it (case aside) and drops the Suggested
     * grouping so a search is one flat answer.
     */
    fun build(spaces: List<Space>, last: String?, inbox: Boolean, query: String = "", inboxTitle: String = "To sort"): List<SpaceChoice> {
        val q = query.trim().lowercase()
        val out = ArrayList<SpaceChoice>()
        val lastSpace = if (q.isEmpty()) spaces.firstOrNull { it.name == last } else null
        if (inbox && (q.isEmpty() || inboxTitle.lowercase().contains(q))) out += SpaceChoice(null, inboxTitle, SpaceGroup.SUGGESTED, SpaceIcon.INBOX, SpaceNote.INBOX)
        if (lastSpace != null) out += choice(lastSpace, SpaceGroup.SUGGESTED, SpaceNote.LAST_USED)
        val rest = spaces.filter { it !== lastSpace && (q.isEmpty() || readableName(it.name).lowercase().contains(q) || it.name.lowercase().contains(q)) }
        for (g in listOf(SpaceGroup.MINE, SpaceGroup.FAMILY, SpaceGroup.PROJECTS)) {
            out += rest.filter { groupOf(it) == g }.sortedBy { readableName(it.name).lowercase() }.map { choice(it) }
        }
        return out
    }

    /** What is selected when the chooser opens: To sort for a quick scan or upload, else the last used space, else nothing (the person chooses). */
    fun defaultKey(choices: List<SpaceChoice>, quick: Boolean, last: String?): String? =
        (if (quick) choices.firstOrNull { it.isInbox } else null)?.key
            ?: choices.firstOrNull { it.space?.name == last }?.key
            ?: choices.singleOrNull()?.key
}
