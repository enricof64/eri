// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class AppLocalesTest {
    @Test fun theAppLanguageWinsOverTheSystemOne() {
        assertEquals("it-IT", AppLocales.override("it-IT", "en-US"))
        assertEquals("it-IT,en-US", AppLocales.override("it-IT,en-US", "en-US"))
    }

    @Test fun noAppLanguageOrTheSameOneChangesNothing() {
        assertNull(AppLocales.override("", "en-US"))
        assertNull(AppLocales.override(null, "en-US"))
        assertNull(AppLocales.override(" ", "it-IT"))
        assertNull(AppLocales.override("it-IT", "it-it"))
    }
}
