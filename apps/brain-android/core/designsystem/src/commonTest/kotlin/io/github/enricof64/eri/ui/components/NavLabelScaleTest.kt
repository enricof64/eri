// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import kotlin.test.Test
import kotlin.test.assertEquals

class NavLabelScaleTest {
    @Test fun normalSizesAreUntouched() {
        assertEquals(1f, navLabelFontScale(1f))
        assertEquals(1.3f, navLabelFontScale(1.3f))
    }

    @Test fun largestAccessibilitySizesAreCapped() {
        assertEquals(NAV_LABEL_MAX_FONT_SCALE, navLabelFontScale(3.1f))
    }
}
