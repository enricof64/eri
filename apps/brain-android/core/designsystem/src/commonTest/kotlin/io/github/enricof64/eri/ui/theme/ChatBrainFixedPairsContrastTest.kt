// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.luminance
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * WCAG pairs behind the Chat/Brain contrast fixes: the inline approval card, the code-mode badges,
 * the caller card and the voice end-call button. Each pair is checked in both palettes, and the old
 * static dark-palette accent on a light surface is pinned as the failing case it used to be.
 */
class ChatBrainFixedPairsContrastTest {
    private fun ratio(a: Color, b: Color): Float {
        val x = maxOf(a.luminance(), b.luminance())
        val y = minOf(a.luminance(), b.luminance())
        return (x + 0.05f) / (y + 0.05f)
    }

    private val palettes = mapOf("light" to LightPalette, "dark" to DarkPalette)

    private fun atLeast(min: Float, what: String, fg: Color, bg: Color) =
        assertTrue(ratio(fg, bg) >= min, "$what: ${ratio(fg, bg)} < $min")

    @Test fun approvalCardLabelAndErrorLineAreReadable() {
        for ((n, p) in palettes) {
            atLeast(4.5f, "$n amber label on amberDeep", p.amber, p.amberDeep)
            atLeast(4.5f, "$n rose error on amberDeep", p.rose, p.amberDeep)
            atLeast(4.5f, "$n t1 on amberDeep", p.t1, p.amberDeep)
            atLeast(4.5f, "$n t2 on amberDeep", p.t2, p.amberDeep)
        }
    }

    @Test fun codeModeBadgesAreReadableOnTheirContainersAndSurfaces() {
        for ((n, p) in palettes) {
            listOf(
                Triple("amber", p.amber, p.amberContainer), Triple("rose", p.rose, p.roseContainer),
                Triple("aqua", p.aqua, p.aquaContainer), Triple("lilac", p.lilac, p.lilacContainer),
            ).forEach { (name, fg, container) ->
                atLeast(4.5f, "$n $name on its container", fg, container)
                for ((sn, s) in listOf("bg" to p.bg, "s1" to p.s1, "s2" to p.s2)) atLeast(4.5f, "$n $name on $sn", fg, s)
            }
        }
    }

    @Test fun callerCardAccentsAreReadableOnTheCardGlass() {
        for ((n, p) in palettes) {
            // the card is s1 at 90 % over whatever is behind it: test the worst case, the screen background and its opposite
            for (behind in listOf(p.bg, Color.White, Color.Black)) {
                val card = p.s1.copy(alpha = 0.90f).compositeOver(behind)
                for ((name, fg) in listOf("aqua" to p.aqua, "amber" to p.amber, "lilac" to p.lilac))
                    atLeast(3.0f, "$n $name on caller card over $behind", fg, card)
            }
            val card = p.s1.copy(alpha = 0.90f).compositeOver(p.bg)
            for ((name, fg) in listOf("aqua" to p.aqua, "amber" to p.amber, "lilac" to p.lilac))
                atLeast(4.5f, "$n $name on caller card", fg, card)
        }
    }

    @Test fun endCallIconOnRoseMeetsTextContrast() {
        for ((n, p) in palettes) atLeast(4.5f, "$n bg-coloured end-call icon on rose", p.bg, p.rose)
    }

    @Test fun theOldStaticPairsWereBelowThreshold() {
        // regression pin: why the static dark accents (and the hard-coded dark glyph) were replaced
        assertTrue(ratio(BrainColors.Amber, LightPalette.amberDeep) < 3f)
        assertTrue(ratio(BrainColors.Rose, LightPalette.amberDeep) < 3f)
        assertTrue(ratio(Color(0xFF1A0A08), LightPalette.rose) < 4.5f)
    }
}
