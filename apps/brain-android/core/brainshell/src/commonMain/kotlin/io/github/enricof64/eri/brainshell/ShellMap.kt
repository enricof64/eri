// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.nav.ShellState as FrameState
import io.github.enricof64.eri.brainshell.nav.ShellTab as FrameTab
import io.github.enricof64.eri.brainshell.sections.IOS_SECTIONS
import io.github.enricof64.eri.brainshell.sections.appSection

/**
 * The state of iOS' router as the shared [io.github.enricof64.eri.brainshell.nav.ShellFrame] reads it (SPEC 622), and back. The router keeps
 * its own names and the links (`brain://…`); the frame draws. Settings is no `AppSection`: the router's state «MORE, SETTINGS» is the frame's
 * «ALTRO, no sub» with its own content (the shell passes it as `content`).
 */
internal object ShellMap {
    fun tab(t: ShellTab): FrameTab = when (t) {
        ShellTab.TODAY -> FrameTab.OGGI
        ShellTab.AGENDA -> FrameTab.AGENDA
        ShellTab.CHAT -> FrameTab.ERI
        ShellTab.MEMORIES -> FrameTab.MEMORIE
        ShellTab.MORE -> FrameTab.ALTRO
    }

    fun tab(t: FrameTab): ShellTab = when (t) {
        FrameTab.OGGI -> ShellTab.TODAY
        FrameTab.AGENDA -> ShellTab.AGENDA
        FrameTab.ERI -> ShellTab.CHAT
        FrameTab.MEMORIE -> ShellTab.MEMORIES
        FrameTab.ALTRO -> ShellTab.MORE
    }

    fun toFrame(s: ShellState): FrameState = FrameState(tab = tab(s.tab), sub = s.sub?.appSection(), from = tab(s.from))

    /** The router's state after the frame moved to [f] (a tap, an open, a Back): any move of the frame leaves Settings. */
    fun fromFrame(cur: ShellState, f: FrameState): ShellState =
        cur.copy(tab = tab(f.tab), sub = f.sub?.let { a -> IOS_SECTIONS[a] }, from = tab(f.from))
}
