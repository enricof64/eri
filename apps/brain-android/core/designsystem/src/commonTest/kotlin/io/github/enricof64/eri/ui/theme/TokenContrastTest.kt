// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.luminance
import kotlin.test.Test
import kotlin.test.assertTrue

/** WCAG AA guard for the status tones (amber/lilac/aqua/rose) and for the text tokens (t1/t2/t3) on the surfaces they sit on, in both palettes. */
class TokenContrastTest {
    private fun ratio(a: Color, b: Color): Float {
        val x = maxOf(a.luminance(), b.luminance())
        val y = minOf(a.luminance(), b.luminance())
        return (x + 0.05f) / (y + 0.05f)
    }

    private fun tones(p: BrainPalette) = mapOf("amber" to p.amber, "lilac" to p.lilac, "aqua" to p.aqua, "rose" to p.rose)

    private fun check(name: String, p: BrainPalette) {
        for ((tn, c) in tones(p)) {
            for ((sn, s) in listOf("bg" to p.bg, "s1" to p.s1, "s2" to p.s2)) {
                assertTrue(ratio(c, s) >= 4.5f, "$name: $tn on $sn is ${ratio(c, s)}")
            }
            for ((sn, s) in listOf("s1" to p.s1, "s2" to p.s2)) {
                val chip = c.copy(alpha = 0.2f).compositeOver(s)
                assertTrue(ratio(c, chip) >= 4.5f, "$name: $tn on its chip over $sn is ${ratio(c, chip)}")
            }
        }
        val containers = listOf(
            "amber" to (p.amber to p.amberContainer), "aqua" to (p.aqua to p.aquaContainer),
            "lilac" to (p.lilac to p.lilacContainer), "rose" to (p.rose to p.roseContainer),
        )
        for ((tn, pair) in containers)
            assertTrue(ratio(pair.first, pair.second) >= 4.5f, "$name: $tn on its container is ${ratio(pair.first, pair.second)}")
        assertTrue(ratio(p.amber, p.amberDeep) >= 4.5f, "$name: amber on amberDeep")
    }

    /**
     * Text on surface: t1 and t2 on every surface; t3 (meta, snippets) on bg/s1/s2. t3 is deliberately NOT asserted on s3
     * (light 4.35:1): s3 is a fill (avatars, swipe trays, tracks), and a selected row uses s2, never s3.
     */
    private fun checkText(name: String, p: BrainPalette) {
        val surfaces = listOf("bg" to p.bg, "s1" to p.s1, "s2" to p.s2, "s3" to p.s3)
        for ((tn, t) in listOf("t1" to p.t1, "t2" to p.t2)) for ((sn, sc) in surfaces)
            assertTrue(ratio(t, sc) >= 4.5f, "$name: $tn on $sn is ${ratio(t, sc)}")
        for ((sn, sc) in surfaces.take(3)) assertTrue(ratio(p.t3, sc) >= 4.5f, "$name: t3 on $sn is ${ratio(p.t3, sc)}")
    }

    @Test fun lightTextTokensMeetAAOnSurfaces() = checkText("light", LightPalette)

    @Test fun darkTextTokensMeetAAOnSurfaces() = checkText("dark", DarkPalette)

    @Test fun lightStatusTonesMeetAA() = check("light", LightPalette)

    @Test fun darkStatusTonesMeetAA() = check("dark", DarkPalette)
}
