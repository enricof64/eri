// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.history.BoardSnapshot
import io.github.enricof64.eri.shared.history.BoardTask
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

// The chat board of SPEC §915 in the conversation: the latest snapshot of each board (live from `board_update`,
// or read from the task when a chat is reopened) and the three controls of its card. Extensions of
// ConversationViewModel, split from the class file.

/** `conversation_updated` reason of a board change (the event carries the compact snapshot). */
internal const val REASON_BOARD_UPDATE = "board_update"

internal fun ConversationViewModel.onBoardUpdate(snap: BoardSnapshot) {
    _boards.update { BoardUi.received(it, snap, nowMs()) }
}

/** A stored `board` entry whose snapshot this phone does not have yet (chat reopened): read it once. */
fun ConversationViewModel.ensureBoard(id: String) {
    if (id.isBlank() || id in _boards.value.snapshots || !boardAsked.add(id)) return
    viewModelScope.launch {
        try {
            applyBoardTask(source.boardTask(id))
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // gone (404) or no network: the stored text stays; a failed read is asked again on a later draw
            boardAsked.remove(id)
        }
    }
}

/** Reads the boards that may still change again (after the chat reloaded, e.g. when the answer came in). */
internal fun ConversationViewModel.refreshLiveBoards() {
    for (id in BoardUi.live(_boards.value)) {
        viewModelScope.launch {
            try {
                applyBoardTask(source.boardTask(id))
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // the next event or reload shows the real state
            }
        }
    }
}

private fun ConversationViewModel.applyBoardTask(t: BoardTask) {
    t.board?.let { snap -> onBoardUpdate(if (snap.id.isBlank()) snap.copy(id = t.id) else snap) }
}

private fun ConversationViewModel.boardCall(call: suspend () -> BoardTask) {
    viewModelScope.launch {
        try {
            applyBoardTask(call())
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // the next event or reload shows the real state
        }
    }
}

/** «Stop all»: the running cards are cancelled, no synthesis. */
fun ConversationViewModel.stopBoard(id: String) = boardCall { source.stopBoard(id) }

/** «Start now» while the board waits for its countdown or the person's go-ahead. */
fun ConversationViewModel.startBoard(id: String) = boardCall { source.startBoard(id) }

/** «Stop» on one card: the others go on. */
fun ConversationViewModel.stopBoardCard(id: String, cardId: String) = boardCall { source.stopBoardCard(id, cardId) }
