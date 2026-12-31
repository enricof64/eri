// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.ui.unit.sp

/**
 * Sizes of emoji glyphs shown as pictures (a reaction, a sticker, the pairing code). They are artwork,
 * not text: they do not belong to a `BrainType` role and are not part of the type scale.
 */
internal object GlyphSize {
    val reaction = 22.sp
    val sticker = 34.sp
    val pairingEmoji = 96.sp
    val relinkEmoji = 120.sp
}
