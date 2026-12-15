// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.history

import io.github.enricof64.eri.shared.history.AgentFilter
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConvertResult
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.net.ConversationQuery
import io.github.enricof64.eri.shared.spaces.Space

/** What the side panel is showing. */
data class HistoryFilter(
    /** null = every category ("Recents" shows everything, newest first); a chip narrows it. */
    val category: ChatCategory? = null,
    val scope: ConversationScope = ConversationScope.ALL,
    val archived: Boolean = false,
    /** Only the conversations of this project. */
    val projectId: String? = null,
    val query: String = "",
    /** SPEC §78: the space chip of «Recenti»; null = every space, `personal`, or a work space id. */
    val space: String? = null,
    /**
     * SPEC §78: the list shows every space at once (the person has work spaces).
     * A project or a search reads the open chat's space, as before.
     */
    val everywhere: Boolean = false,
    /** SPEC §432: only the chats held with these agents (`AgentFilter.ASSISTANT` = the assistant itself); empty = every chat. */
    val agents: Set<String> = emptySet(),
) {
    val searching: Boolean get() = query.isNotBlank()

    /** The cross-space list applies: no project filter, no search, no shared-account scope. */
    val acrossSpaces: Boolean get() = everywhere && projectId == null && !searching && scope == ConversationScope.ALL

    fun toQuery(before: Double? = null, limit: Int = PAGE): ConversationQuery = ConversationQuery(
        projectId = projectId,
        archived = archived,
        categories = setOfNotNull(category),
        scope = scope,
        q = query.trim().takeIf { it.isNotEmpty() },
        before = before,
        limit = limit,
        everywhere = acrossSpaces,
        space = space.takeIf { acrossSpaces },
        // SPEC §78.4: «Voce» is the assistant's quick requests AND every spoken chat
        voice = category == ChatCategory.ASSISTANT,
        agents = agents,
    )

    /** Key of the offline copy of this view (only the default views are cached). */
    val cacheKey: String get() = "${category?.wire ?: "all"}-${scope.wire}-${if (archived) "arch" else "live"}-${projectId ?: "all"}" +
        (if (acrossSpaces) "-every-${space ?: "all"}" else "") +
        (if (agents.isEmpty()) "" else "-ag-" + agents.sorted().joinToString("_"))

    companion object {
        const val PAGE = 30
    }
}

data class HistoryState(
    val filter: HistoryFilter = HistoryFilter(),
    /** Conversations per category; null = the server does not count (before SPEC §16.5). */
    val counts: Map<ChatCategory, Int>? = null,
    val projects: List<HistoryProject> = emptyList(),
    /** Pinned conversations, shown first (not while searching or in the archive). */
    val pinned: List<HistoryConversation> = emptyList(),
    val items: List<HistoryConversation> = emptyList(),
    val nextBefore: Double? = null,
    val loading: Boolean = false,
    val loadingMore: Boolean = false,
    /** Served from the offline copy. */
    val offline: Boolean = false,
    val error: String? = null,
    /** Last-seen time per conversation, and the time before which all are seen ([SeenStore]). */
    val seen: Map<String, Double> = emptyMap(),
    val seenBaseline: Double = 0.0,
    /** «Rendi progetto» dialog state (SPEC §98). */
    val convert: ConvertUi? = null,
    /** «Unisci a un progetto» dialog state (SPEC §98.X). */
    val merge: MergeUi? = null,
) {
    fun unread(c: HistoryConversation, openId: String?): Boolean = Unread.isUnread(c, seen, seenBaseline, openId)

    val canLoadMore: Boolean get() = nextBefore != null && !loading && !loadingMore && !filter.searching
}

/**
 * Pure list logic (unit-tested): merging pages, filtering by category on
 * servers that do not filter yet, keeping pinned ones apart.
 */
object HistoryPaging {

    /**
     * Rows of a page that belong in [filter]'s view. Servers before §16.5 ignore
     * `category=` and `scope=`, so the app filters too (no-op on newer servers).
     */
    fun visible(page: List<HistoryConversation>, filter: HistoryFilter): List<HistoryConversation> = page.filter { c ->
        (filter.category == null || c.effectiveCategory == filter.category ||
            (filter.category == ChatCategory.ASSISTANT && c.voice)) &&
            c.archived == filter.archived &&
            (filter.projectId == null || c.projectId == filter.projectId) &&
            spaceMatches(c, filter) &&
            AgentFilter.matches(c, filter.agents) &&
            when (filter.scope) {
                ConversationScope.ALL -> true
                ConversationScope.MINE -> !c.shared
                ConversationScope.SHARED -> c.shared
            }
    }

    /** SPEC §78: the space chip of the cross-space «Recenti». */
    fun spaceMatches(c: HistoryConversation, filter: HistoryFilter): Boolean = when {
        !filter.acrossSpaces || filter.space == null -> true
        filter.space == "personal" -> c.spaceId == null
        else -> c.spaceId == filter.space
    }

    /** Appends a page: no duplicates, newest first. */
    fun append(current: List<HistoryConversation>, page: List<HistoryConversation>): List<HistoryConversation> {
        val seen = current.mapTo(HashSet()) { it.id }
        return current + page.filter { seen.add(it.id) }
    }

    /** Splits pinned ones out of the main list (they have their own section). */
    fun split(rows: List<HistoryConversation>, filter: HistoryFilter): Pair<List<HistoryConversation>, List<HistoryConversation>> =
        if (filter.searching || filter.archived) emptyList<HistoryConversation>() to rows
        else rows.partition { it.pinned }

    /**
     * A conversation changed elsewhere (new turn, rename, pin…): moved to its
     * place, removed if it no longer belongs to this view.
     */
    fun upsert(state: HistoryState, c: HistoryConversation): HistoryState {
        val all = (state.pinned + state.items).filterNot { it.id == c.id }
        if (state.filter.searching) {
            // search results keep their order and snippet; only refresh fields
            return state.copy(items = state.items.map { if (it.id == c.id) c.copy(match = it.match) else it })
        }
        val belongs = visible(listOf(c), state.filter).isNotEmpty()
        val merged = (if (belongs) all + c else all).sortedByDescending { it.updatedAt }
        val (pinned, items) = split(merged, state.filter)
        return state.copy(pinned = pinned, items = items)
    }

    fun remove(state: HistoryState, id: String): HistoryState =
        state.copy(pinned = state.pinned.filterNot { it.id == id }, items = state.items.filterNot { it.id == id })
}

/**
 * "Unread" dots of the side panel: a conversation is unread when it changed
 * after the user last looked at it (a scheduled task wrote to it, a turn
 * finished in the background, another member wrote in a shared chat).
 * Last-seen times live on the device ([SeenStore]) AND on the server (`seen_at`,
 * SPEC §16.10: one cursor per person and chat, shared by all their devices); the
 * later of the two wins. Before the first launch everything counts as seen
 * ([SeenStore.baseline]) so an upgrade does not light up the whole list — but
 * only for chats the server has no cursor for.
 */
interface SeenStore {
    /** Seconds since the epoch: conversations not updated after it are seen. */
    val baseline: Double
    fun all(): Map<String, Double>
    fun markSeen(id: String, at: Double)
}

/** In memory, for tests and previews. */
class MemorySeenStore(override val baseline: Double = 0.0) : SeenStore {
    private val seen = HashMap<String, Double>()
    override fun all(): Map<String, Double> = HashMap(seen)
    override fun markSeen(id: String, at: Double) { seen[id] = maxOf(at, seen[id] ?: 0.0) }
}

object Unread {
    /** [c] changed after it was last seen, and is not the one on screen. */
    fun isUnread(c: HistoryConversation, seen: Map<String, Double>, baseline: Double, openId: String?): Boolean =
        c.id != openId && !c.running && io.github.enricof64.eri.shared.history.SeenRule.isUnread(c.updatedAt, seen[c.id], c.seenAt, baseline)

    /** The icon a row of "Recents" shows: where the conversation comes from. */
    fun kind(c: HistoryConversation): RowKind = when {
        c.projectId != null && c.effectiveCategory == ChatCategory.CHAT -> RowKind.PROJECT
        else -> when (c.effectiveCategory) {
            ChatCategory.CHAT -> RowKind.CHAT
            ChatCategory.ASSISTANT -> RowKind.ASSISTANT
            ChatCategory.WHATSAPP -> RowKind.WHATSAPP
            ChatCategory.SECRETARY -> RowKind.SECRETARY
            ChatCategory.API -> RowKind.API
            ChatCategory.IMPORTED -> RowKind.IMPORTED
            ChatCategory.CODE -> RowKind.CODE
        }
    }
}

/** Leading icon of a row in "Recents". [CODE] = an ERI Code session. */
enum class RowKind { CHAT, PROJECT, CODE, ASSISTANT, WHATSAPP, SECRETARY, API, IMPORTED }

/**
 * State of the «Rendi progetto» dialog (SPEC §98.4):
 * convert a personal folder to a work project.
 */
data class ConvertUi(
    val project: HistoryProject,
    val targets: List<Space>,
    val targetId: String? = null,
    val shareChats: Boolean = false,
    val preview: ConvertResult? = null,
    val loading: Boolean = false,
    val error: String? = null,
    val done: Boolean = false,
) {
    /** What keeps the folder where it is (SPEC §57.4), from the preview. */
    val blockers: Map<String, Int> get() = preview?.blockers.orEmpty().filterValues { it > 0 }
}

/**
 * State of the «Unisci a un progetto» dialog (SPEC §98.X):
 * merge a personal folder into an existing work project.
 */
data class MergeUi(
    val project: HistoryProject,
    val targets: List<HistoryProject>,
    val targetId: String? = null,
    val shareChats: Boolean = false,
    val preview: io.github.enricof64.eri.shared.history.MergeResult? = null,
    val loading: Boolean = false,
    val error: String? = null,
) {
    /** What keeps the folder where it is, from the preview. */
    val blockers: Map<String, Int> get() = preview?.blockers.orEmpty().filterValues { it > 0 }
    /** The target managed folder (work project to merge into). */
    val target: HistoryProject? get() = targets.firstOrNull { it.id == targetId }
}
