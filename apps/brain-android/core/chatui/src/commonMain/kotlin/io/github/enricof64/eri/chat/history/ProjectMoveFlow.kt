// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.history

import io.github.enricof64.eri.chatui.spaces.ChatSpaceRules
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** What the person is asked before a move that changes who can read the chat. */
data class PendingMove(
    val conversation: HistoryConversation,
    /** The destination project; null = «No project». */
    val target: HistoryProject?,
    /** The space whose audience changes: the destination's, or the one the chat leaves. */
    val spaceId: String?,
    /** true = fewer people will see it («will no longer be visible to members of …»). */
    val narrowing: Boolean,
)

/** «Moved to X · Undo»: what the snackbar says and what Undo needs (valid for the session, until the next move). */
data class MovedNotice(
    val conversationId: String,
    /** The project the chat is in now; null = no project. */
    val projectId: String?,
    val projectName: String?,
    /** The project it was in before: Undo moves it back (null = no project; the server returns it to where it came from). */
    val previousProjectId: String?,
    val previousSpaceId: String?,
    val after: HistoryConversation,
)

/** The pure rules of «move a chat to a project of any space» (no UI, no network). */
object ProjectMoveRules {
    /** The space the chat ends up in: the project's, or for «No project» the space it came from (`origin`), or its own. */
    fun destinationSpace(cv: HistoryConversation, target: HistoryProject?): String? = when {
        target != null -> ChatSpaceRules.spaceOf(target)
        cv.origin != null -> cv.origin?.spaceId?.takeIf(io.github.enricof64.eri.shared.spaces.SpaceRules::isWorkId)
        else -> ChatSpaceRules.spaceOf(cv)
    }

    /**
     * A confirmation is shown ONLY when the move changes the audience of the chat: it goes into another space whose members include
     * someone else (the chat becomes visible to them), or it leaves a work space where it is visible to others. Inside one space,
     * and between spaces where nobody else is involved (a private chat, a space of one), the move is immediate.
     * [destOtherMembers] / [sourceOtherMembers] are null when unknown: asked as if there were others (never silently widen).
     */
    fun needsConfirmation(
        fromSpace: String?, toSpace: String?, visibility: String?, destOtherMembers: Boolean?, sourceOtherMembers: Boolean?,
    ): Boolean {
        if (fromSpace == toSpace) return false
        val widens = toSpace != null && destOtherMembers != false
        val narrows = fromSpace != null && visibility != "private" && sourceOtherMembers != false
        return widens || narrows
    }
}

/**
 * «Add to project» on the shared pane: decides whether to ask first, moves, and keeps the one level of Undo.
 * [audience] says whether a space has other members than the person (null = unknown); [perform] is the host's move
 * (server call included) and returns the chat as the server has it; [onMoved] lets the host follow the chat into its new space.
 */
class ProjectMoveFlow(
    private val scope: CoroutineScope,
    private val audience: suspend (spaceId: String) -> Boolean?,
    private val perform: suspend (cv: HistoryConversation, projectId: String?) -> HistoryConversation,
    private val projectName: (HistoryProject?) -> String?,
    private val onError: (Throwable) -> Unit,
    private val onMoved: (before: HistoryConversation, after: HistoryConversation) -> Unit = { _, _ -> },
) {
    private val _pending = MutableStateFlow<PendingMove?>(null)
    val pending: StateFlow<PendingMove?> = _pending.asStateFlow()
    private val _notice = MutableStateFlow<MovedNotice?>(null)
    val notice: StateFlow<MovedNotice?> = _notice.asStateFlow()

    /** The person chose [target] (null = «No project») for [cv]. */
    fun request(cv: HistoryConversation, target: HistoryProject?) {
        if ((target?.id) == cv.projectId) return
        scope.launch {
            val from = ChatSpaceRules.spaceOf(cv)
            val to = ProjectMoveRules.destinationSpace(cv, target)
            if (from == to) { go(cv, target); return@launch }
            val destOthers = to?.let { runCatching { audience(it) }.getOrNull() }
            val srcOthers = from?.let { runCatching { audience(it) }.getOrNull() }
            if (ProjectMoveRules.needsConfirmation(from, to, cv.visibility, destOthers, srcOthers)) {
                val widens = to != null && destOthers != false
                _pending.value = PendingMove(cv, target, if (widens) to else from, narrowing = !widens)
            } else go(cv, target)
        }
    }

    fun confirm() {
        val p = _pending.value ?: return
        _pending.value = null
        scope.launch { go(p.conversation, p.target) }
    }

    fun cancel() { _pending.value = null }

    fun dismissNotice() { _notice.value = null }

    /** Moves the chat back to where it was before the last move. */
    fun undo() {
        val n = _notice.value ?: return
        _notice.value = null
        scope.launch {
            try {
                val back = perform(n.after, n.previousProjectId)
                onMoved(n.after, back)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                onError(e)
            }
        }
    }

    private suspend fun go(cv: HistoryConversation, target: HistoryProject?) {
        try {
            val after = perform(cv, target?.id)
            _notice.value = MovedNotice(
                conversationId = cv.id, projectId = after.projectId, projectName = projectName(target),
                previousProjectId = cv.projectId, previousSpaceId = ChatSpaceRules.spaceOf(cv), after = after,
            )
            onMoved(cv, after)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            onError(e)
        }
    }
}
