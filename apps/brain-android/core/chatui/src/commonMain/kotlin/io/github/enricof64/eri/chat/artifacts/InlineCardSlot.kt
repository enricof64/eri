// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.artifacts

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.shared.history.ArtifactRef

/**
 * Where a message list draws the OpenUI cards that live INSIDE an answer (#354). The page runs in a hardened WebView, which only
 * Android has, so the message list asks this slot (SPEC 513): Android's `InlineCardHost` is the one implementation; null = every
 * artifact is a chip that opens the viewer.
 */
interface InlineCardSlot {
    /** The card of [ref] in its message, with «Apri a tutto schermo» → [onOpenFull]. */
    @Composable
    fun Card(ref: ArtifactRef, onOpenFull: (ArtifactRef) -> Unit)

    /** While `mostra_ui` is running: where the card will appear. */
    @Composable
    fun Pending()
}
