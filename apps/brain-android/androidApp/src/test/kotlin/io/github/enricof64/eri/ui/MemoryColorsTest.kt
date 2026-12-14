// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui

import io.github.enricof64.eri.brainshell.sections.memoryCategoryColor
import io.github.enricof64.eri.ui.theme.DarkPalette
import kotlin.test.Test
import kotlin.test.assertEquals

class MemoryColorsTest {
    @Test fun memoryCategoriesGetDataColours() {
        assertEquals(DarkPalette.rose, memoryCategoryColor("health", DarkPalette))
        assertEquals(DarkPalette.aqua, memoryCategoryColor("homelab", DarkPalette))
        assertEquals(DarkPalette.t3, memoryCategoryColor("misc", DarkPalette))
        assertEquals(DarkPalette.t3, memoryCategoryColor(null, DarkPalette))
    }
}
