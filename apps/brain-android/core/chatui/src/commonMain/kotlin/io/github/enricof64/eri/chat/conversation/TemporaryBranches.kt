// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.MessageSiblings

/**
 * Branches, regenerate and edit of a temporary chat (SPEC §713.15, plan «chat temporanea completa», block B10c).
 *
 * The server keeps the conversation tree in the session's memory and the ids of its answers are `e-<turn>`. Here the SAME tree is
 * kept in the view model's memory, one node per TURN (a question and its answer), so the «‹ 2/3 ›» arrows and «edit» / «regenerate»
 * work as in a stored chat. Nothing of it is written anywhere: it dies with the view model (the temporary chat itself).
 *
 * A turn is registered when the server's `done` carries its answer's id; a failed turn is not (it has no id the server knows).
 */
class TempTree {
    /** One question and its answer. [id] is the server's id of the answer (the `parent_id` of the next turn under it). */
    class Turn(val id: String, val parent: String?, val user: UiMessage, val assistant: UiMessage, val seq: Int)

    private val turns = LinkedHashMap<String, Turn>()
    private val lastChild = HashMap<String?, String>()
    private var counter = 0

    fun isEmpty(): Boolean = turns.isEmpty()

    /** The `parent_id` for the next message of [messages]: the last registered answer shown, or `root`. */
    fun tip(messages: List<UiMessage>): String =
        messages.lastOrNull { it.role == Role.ASSISTANT && it.id in turns }?.id ?: ROOT

    /**
     * `done` arrived for [turnId]: the question gets a stable id and its parent, the pair is registered, and the shown messages
     * get their arrows. Without an answer id from the server (an old one) nothing is registered and branches stay off.
     */
    fun finish(state: ConversationState, turnId: String): ConversationState {
        val ai = state.messages.indexOfFirst { it.role == Role.ASSISTANT && it.turnId == turnId && !it.local }
        val ui = state.messages.indexOfFirst { it.role == Role.USER && it.turnId == turnId }
        if (ai < 0 || ui < 0 || ui > ai) return state
        val assistant = state.messages[ai]
        val parent = state.messages.take(ui).lastOrNull { it.role == Role.ASSISTANT && it.id in turns }?.id
        val user = state.messages[ui].copy(id = "u-${assistant.id}", parentId = parent)
        val answer = assistant.copy(parentId = user.id)
        turns[assistant.id] = Turn(assistant.id, parent, user, answer, counter++)
        lastChild[parent] = assistant.id
        val messages = state.messages.toMutableList()
        messages[ui] = user
        messages[ai] = answer
        return state.copy(messages = labelled(messages))
    }

    /** Shows the alternative [targetId] (a question's or an answer's id): its branch, continued down to its latest descendant. */
    fun switchTo(state: ConversationState, targetId: String): ConversationState {
        val t = turns.values.firstOrNull { it.user.id == targetId || it.id == targetId } ?: return state
        lastChild[t.parent] = t.id
        val up = ArrayDeque<Turn>()
        var cur: Turn? = t
        while (cur != null) { up.addFirst(cur); cur = cur.parent?.let { turns[it] } }
        var down = lastChild[t.id]?.let { turns[it] }
        while (down != null) { up.addLast(down); down = lastChild[down.id]?.let { turns[it] } }
        // the answers keep what the turn showed when it finished (steps, sources, artifacts)
        return state.copy(messages = labelled(up.flatMap { listOf(it.user, it.assistant) }))
    }

    /** What a regenerate re-sends: the question before [assistantId] and the parent it hung under; null = not a registered answer. */
    fun regenerateOf(assistantId: String): UiMessage? = turns[assistantId]?.user

    /** Edit and regenerate need the question to be registered (a failed turn has no id the server knows) and carry no files. */
    fun canBranch(m: UiMessage): Boolean {
        val t = turns.values.firstOrNull { it.user.id == m.id || it.id == m.id } ?: return false
        return t.user.attachments.isEmpty()
    }

    private fun labelled(messages: List<UiMessage>): List<UiMessage> = messages.map { m ->
        val t = turns.values.firstOrNull { (m.role == Role.USER && it.user.id == m.id) || (m.role == Role.ASSISTANT && it.id == m.id) }
            ?: return@map m
        val sibs = turns.values.filter { it.parent == t.parent }.sortedBy { it.seq }
        if (sibs.size < 2) return@map m.copy(siblings = null)
        val index = sibs.indexOfFirst { it.id == t.id }
        when {
            m.role == Role.USER -> m.copy(siblings = MessageSiblings(sibs.map { it.user.id }, index))
            // a regenerate keeps the question: its alternatives are shown under the answer too
            sibs.all { it.user.text == t.user.text } -> m.copy(siblings = MessageSiblings(sibs.map { it.id }, index))
            else -> m.copy(siblings = null)
        }
    }

    companion object { const val ROOT = "root" }
}
