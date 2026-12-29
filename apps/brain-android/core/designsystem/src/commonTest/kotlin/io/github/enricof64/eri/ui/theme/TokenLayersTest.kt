// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import io.github.enricof64.eri.ui.components.ButtonKind
import io.github.enricof64.eri.ui.components.CardTone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class TokenLayersTest {
    @Test fun elevationIsMonotonic() {
        val e = listOf(Elevation.e0, Elevation.e1, Elevation.e2, Elevation.e3)
        assertEquals(e, e.sortedBy { it.value })
        assertEquals(0f, Elevation.e0.value)
    }

    @Test fun durationsAreOrdered() = assertTrue(Dur.FAST < Dur.BASE && Dur.BASE < Dur.SLOW)

    @Test fun touchTargetIs48() = assertEquals(48f, TouchTarget.min.value)

    @Test fun variantsAreComplete() {
        assertEquals(4, CardTone.entries.size)
        assertEquals(listOf("Primary", "Secondary", "Outline", "Ghost", "Danger"), ButtonKind.entries.map { it.name })
    }
}
