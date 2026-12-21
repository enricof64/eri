// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.BlockedForms
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * Blocking is by number, not spelling. Fictional numbers only (FR fiction range 01 99 00 xx xx,
 * IT +39 06 1234 5678). The fake platform converter mimics libphonenumber: national numbers are
 * valid per region, Italy keeps the trunk 0, France drops it.
 */
class BlockedFormsTest {
    private val fake: (String, String) -> String? = { n, iso ->
        when {
            iso == "FR" && n.length == 10 && n.startsWith("0") -> "+33" + n.drop(1)
            iso == "IT" && n.startsWith("06") -> "+39$n"
            else -> null
        }
    }
    private fun canon(raw: String, vararg regions: String) = BlockedForms.canonical(raw, regions.toList(), fake)

    @Test fun everySpellingOfTheSameFrenchNumberGivesTheSameCanonical() {
        val want = "+33199001234" // privacy-guard: allow (fictional)
        for (raw in listOf("01 99 00 12 34", "01.99.00.12.34", "01-99-00-12-34", "(01) 99 00 12 34", // privacy-guard: allow (fictional)
            "+33 1 99 00 12 34", "+33199001234", "0033 1 99 00 12 34", "0033199001234")) { // privacy-guard: allow (fictional)
            assertEquals(want, canon(raw, "FR"), raw)
        }
    }

    @Test fun noFixedCountryIsGuessed() {
        // no device region accepts it: null, so only the raw spellings are written
        assertNull(canon("01 99 00 12 34", "BE")) // privacy-guard: allow (fictional)
        assertNull(canon("01 99 00 12 34")) // privacy-guard: allow (fictional)
        assertEquals("+33199001234", canon("+33 (0)1 99 00 12 34")) // privacy-guard: allow (fictional)
    }

    @Test fun migrationWaitsWhileRoaming() {
        assertTrue(BlockedForms.canMigrate("fr", "FR"))
        assertTrue(BlockedForms.canMigrate("", "fr"))
        assertTrue(BlockedForms.canMigrate(null, null))
        assertEquals(false, BlockedForms.canMigrate("it", "fr"))
    }

    /** The provider's rule (AOSP BlockedNumberProvider.isBlocked): original == incoming OR (e164 != "" AND e164 == E164(incoming, detected country)). */
    private fun providerBlocks(rows: List<BlockedForms.Row>, incoming: String, detected: String): Boolean {
        val inE164 = if (incoming.startsWith("+")) incoming else fake(incoming, detected).orEmpty()
        return rows.any { it.original == incoming || (inE164.isNotEmpty() && it.e164 == inE164) }
    }

    @Test fun theOldRawWriteLetTheInternationalCallThrough_theNewRowsDoNot() {
        val raw = "01 99 00 12 34" // privacy-guard: allow (fictional)
        val incoming = "+33199001234" // privacy-guard: allow (fictional)
        // main: raw row, e164 computed with the device country (IT: invalid here) = empty
        val old = listOf(BlockedForms.Row(raw, null))
        assertEquals(false, providerBlocks(old, incoming, "IT"))
        // fix: canonical row + explicit e164
        assertTrue(providerBlocks(BlockedForms.rowsToBlock(raw, canon(raw, "FR")), incoming, "IT"))
    }

    @Test fun italianNumberKeepsTheTrunkZeroAndNeverBecomesFrench() {
        assertEquals("+390612345678", canon("06 1234 5678", "IT"))
        assertEquals("+390612345678", canon("+39 06 1234 5678", "IT"))
        assertEquals("+390612345678", canon("0039 06 1234 5678", "FR"))
    }

    @Test fun blockWritesTheCanonicalRowAndUnblockDeletesExactlyWhatWasWritten() {
        val raw = "01 99 00 12 34" // privacy-guard: allow (fictional)
        val c = canon(raw, "FR")
        val rows = BlockedForms.rowsToBlock(raw, c)
        assertEquals("+33199001234", rows.first().original) // privacy-guard: allow (fictional)
        assertTrue(rows.all { it.e164 == "+33199001234" }) // privacy-guard: allow (fictional)
        assertEquals(setOf("+33199001234", "0199001234", raw), rows.map { it.original }.toSet()) // privacy-guard: allow (fictional)
        assertEquals(rows.map { it.original }, BlockedForms.spellings(raw, c))
    }

    @Test fun anInternationalFormIsMatchedByTheCanonicalRowOfTheNationalBlock() {
        val written = BlockedForms.rowsToBlock("01 99 00 12 34", canon("01 99 00 12 34", "FR")).map { it.original } // privacy-guard: allow (fictional)
        assertTrue(canon("+33 1 99 00 12 34", "FR") in written) // privacy-guard: allow (fictional)
    }

    @Test fun unnormalisableNumbersFallBackToTheRawRowOnly() {
        assertNull(canon("3631"))
        assertNull(canon(""))
        assertEquals(listOf(BlockedForms.Row("3631", null)), BlockedForms.rowsToBlock("3631", null))
    }

    @Test fun migrationOnlyAddsTheMissingCanonicalRow() {
        val c = canon("01 99 00 12 34", "FR") // privacy-guard: allow (fictional)
        assertEquals(BlockedForms.Row("+33199001234", "+33199001234"), BlockedForms.migrationRow("01 99 00 12 34", c, setOf("01 99 00 12 34"))) // privacy-guard: allow (fictional)
        assertNull(BlockedForms.migrationRow("+33199001234", c, setOf("+33199001234")))            // already canonical // privacy-guard: allow (fictional)
        assertNull(BlockedForms.migrationRow("01 99 00 12 34", c, setOf("+33199001234")))          // already present // privacy-guard: allow (fictional)
        assertNull(BlockedForms.migrationRow("3631", null, setOf("3631")))                          // not normalisable: left alone
    }
}
