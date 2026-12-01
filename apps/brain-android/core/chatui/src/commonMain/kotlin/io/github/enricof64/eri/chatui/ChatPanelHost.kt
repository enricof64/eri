// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable

/**
 * The side panel of ERI Chat (the tiles Projects, Code, Artifacts, Scheduled, Agents, Studio and the pages they open):
 * another module implements it and gives it to [ChatRoot]. Null (ERI Brain's Chat tab) = the plain list, as before.
 */
interface ChatPanelHost {
    /** An area's page is open; it is drawn instead of the list, and a conversation drawn over it. Read in composition. */
    val pageOpen: Boolean

    /** The tile grid, drawn between the header and the list. */
    @Composable
    fun Tiles()

    /** The open area's page (only composed while [pageOpen]). */
    @Composable
    fun Page()
}
