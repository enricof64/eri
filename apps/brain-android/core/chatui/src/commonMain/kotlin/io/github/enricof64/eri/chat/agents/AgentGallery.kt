// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.agents

import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.chat.UniqueKeys

/** An entry of a gallery card's menu (long press). */
enum class GalleryAction { EDIT, DUPLICATE, HIDE, SHOW, DELETE }

/** What tapping a card does: open the agent's last chat, or a new chat with it ([agentId] null = the assistant). */
sealed interface GalleryPick {
    data class Resume(val conversationId: String) : GalleryPick
    data class NewChat(val agentId: String?) : GalleryPick
}

/**
 * The gallery's sections. [eri]: whether the assistant's card matches the
 * search; [recent]: the user's last used agents, newest first (none while
 * searching); [all]: every visible agent in picker order; [hidden]: the ones
 * the user hid (shown collapsed).
 */
data class GallerySections(
    val eri: Boolean,
    val recent: List<ChatAgent>,
    val all: List<ChatAgent>,
    val hidden: List<ChatAgent>,
)

/**
 * The agent gallery (SPEC §17.6), pure: search, sections, card actions.
 * `hidden`, `lastUsedAt` and `lastConversationId` are the signed-in user's
 * own view of an agent (server `agent_prefs`).
 */
object AgentGallery {
    const val RECENT_MAX = 6

    /** Lower case, without accents: «Città» matches «citta». */
    fun fold(s: String): String = decomposeNfd(s).filter { it.category != CharCategory.NON_SPACING_MARK }.lowercase().trim()

    /** Every word of [query] in the name or the description. */
    fun matches(name: String, description: String, query: String): Boolean {
        val words = fold(query).split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (words.isEmpty()) return true
        val hay = fold("$name $description")
        return words.all { it in hay }
    }

    fun sections(agents: List<ChatAgent>, query: String, assistantName: String, recentMax: Int = RECENT_MAX): GallerySections {
        val usable = AgentForm.pickerOrder(UniqueKeys.unique(agents, "agents.sections") { it.id }).filter { matches(it.name, it.description, query) }
        val shown = usable.filter { !it.hidden }
        val recent = if (fold(query).isNotEmpty()) emptyList() else shown.filter { it.lastUsedAt != null }
            .sortedByDescending { it.lastUsedAt }.take(recentMax)
        return GallerySections(
            eri = matches(assistantName, "", query),
            recent = recent,
            all = shown,
            hidden = usable.filter { it.hidden },
        )
    }

    /**
     * Lazy keys of the picker's rows: a used agent is in «Recenti» AND in
     * «Tutti», in one LazyColumn, so the key names the section (a bare id
     * crashed ERI Chat 1.0.30 on opening the picker).
     */
    fun recentKey(a: ChatAgent): String = "r-" + a.id
    fun allKey(a: ChatAgent): String = "a-" + a.id

    /** Editing needs `editable`; deleting the server's `deletable`; anyone may duplicate or hide. */
    fun actions(a: ChatAgent): List<GalleryAction> = buildList {
        if (a.editable) add(GalleryAction.EDIT)
        add(GalleryAction.DUPLICATE)
        add(if (a.hidden) GalleryAction.SHOW else GalleryAction.HIDE)
        if (a.deletable ?: a.editable) add(GalleryAction.DELETE)
    }

    /** A new chat by default; the agent's last chat when the user prefers it and there is one. */
    fun pick(a: ChatAgent?, resume: Boolean): GalleryPick {
        val last = a?.lastConversationId
        return if (resume && last != null) GalleryPick.Resume(last) else GalleryPick.NewChat(a?.id)
    }
}

/** [s] in Unicode normal form D (accents split from their letters): `java.text.Normalizer` on Android, `NSString` on iOS. */
internal expect fun decomposeNfd(s: String): String
