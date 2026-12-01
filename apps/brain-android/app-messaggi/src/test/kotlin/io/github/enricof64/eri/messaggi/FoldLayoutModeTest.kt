// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.FoldLayoutMode
import io.github.enricof64.eri.messaggi.ui.foldLayoutMode
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * [foldLayoutMode] (PO bug report, real-device screenshot of a Fold 8 unfolded): which of the
 * rail/list/chat panes [io.github.enricof64.eri.messaggi.ui.WideLayout] shows. See that function's
 * own doc for why [FoldLayoutMode.RAIL_CHAT] (the Lista pane collapsing) keys off an EXPLICIT tap,
 * never the "Never 'Seleziona una chat'" auto-pick, why focus wins over everything else, and why
 * this takes no `isFoldWidth` parameter at all — [WideLayout] is never composed below
 * `WIDE_LAYOUT_BREAKPOINT`, so there is no narrower width class for this function to special-case.
 */
class FoldLayoutModeTest {
    @Test fun noExplicitlyOpenChatShowsAllThreePanes() {
        // DESIGN.md §4 "Never 'Seleziona una chat'" (only actually relevant at FOLD_WIDTH_BREAKPOINT
        // and above — below it the detail pane simply shows `select_chat_hint` instead): before
        // the owner has tapped anything, the chat pane may already show the most-recent auto-pick —
        // that alone must never collapse the list, or he would land on the screen with no way to
        // ever see the list again.
        assertEquals(FoldLayoutMode.RAIL_LIST_CHAT, foldLayoutMode(hasOpenChat = false, isFocusMode = false))
    }

    @Test fun anExplicitlyOpenChatCollapsesTheListPane() {
        // The actual bug fix: opening a chat for real must drop the Lista pane, giving the chat
        // pane the width the composer placeholder needs to not wrap one letter per line. Applies
        // at every wide width WideLayout runs at, not only Fold-proper.
        assertEquals(FoldLayoutMode.RAIL_CHAT, foldLayoutMode(hasOpenChat = true, isFocusMode = false))
    }

    @Test fun focusModeHidesEverythingButTheChatEvenWithoutAnExplicitlyOpenChat() {
        // Focus wins over the "no explicit open chat yet" case too: tapping "schermo intero" on
        // whatever is currently showing must still go full-width.
        assertEquals(FoldLayoutMode.CHAT_ONLY, foldLayoutMode(hasOpenChat = false, isFocusMode = true))
    }

    @Test fun focusModeWinsOverAnExplicitlyOpenChatToo() {
        assertEquals(FoldLayoutMode.CHAT_ONLY, foldLayoutMode(hasOpenChat = true, isFocusMode = true))
    }
}
