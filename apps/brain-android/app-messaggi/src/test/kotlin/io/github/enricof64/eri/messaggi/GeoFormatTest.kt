// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.formatGeoCoordinate
import java.util.Locale
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals

/**
 * [formatGeoCoordinate] must always use [Locale.ROOT], never the JVM default one — see its own
 * doc. `Locale.ITALY` is the one that actually breaks a naive `String.format("%.5f", ...)`
 * (comma instead of dot as the decimal separator), which is exactly why this is set as the
 * default for the whole test, not just asserted against directly.
 */
class GeoFormatTest {
    private lateinit var previousDefault: Locale

    @BeforeTest fun setItalianDefaultLocale() {
        previousDefault = Locale.getDefault()
        Locale.setDefault(Locale.ITALY)
    }

    @AfterTest fun restoreDefaultLocale() {
        Locale.setDefault(previousDefault)
    }

    @Test fun usesADotNotACommaUnderAnItalianDefaultLocale() {
        assertEquals("45.12300", formatGeoCoordinate(45.123))
        assertEquals("7.65432", formatGeoCoordinate(7.65432))
    }

    @Test fun roundsToFiveDecimalPlaces() {
        assertEquals("10.55556", formatGeoCoordinate(10.555559999))
    }

    @Test fun handlesANegativeCoordinate() {
        assertEquals("-33.86880", formatGeoCoordinate(-33.8688))
    }
}
