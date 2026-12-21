// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * Blocked numbers by NUMBER, not by spelling.
 *
 * The system's BlockedNumberProvider matches an incoming call on exact `original_number` OR on
 * `e164_number` equal to the caller converted with the device's detected country. A number saved
 * as «0X XX XX XX XX» had an e164 computed with the wrong country (or none), so the same caller
 * arriving as «+33 X XX XX XX XX» matched nothing. Here every block writes a canonical E.164 row
 * and the e164 column is always set explicitly. Pure logic: the platform conversion is injected.
 */
object BlockedForms {
    /**
     * The migration guesses the country of national-form legacy rows from the network, so it
     * must not run while roaming (network and SIM countries both known and different).
     */
    fun canMigrate(networkIso: String?, simIso: String?): Boolean {
        val n = networkIso?.trim().orEmpty()
        val s = simIso?.trim().orEmpty()
        return n.isEmpty() || s.isEmpty() || n.equals(s, ignoreCase = true)
    }

    /** One row for the provider: [original] is the number as stored, [e164] the canonical form (may be null). */
    data class Row(val original: String, val e164: String?)

    /** Spaces, dashes, dots and brackets removed; a leading `00` becomes `+`. */
    fun clean(raw: String?): String {
        val t = raw?.trim().orEmpty()
        if (t.isEmpty() || t.contains('@')) return t
        val plus = t.startsWith("+")
        // «+33 (0)1 …»: the optional trunk 0 in brackets is not part of the number
        val d = (if (plus) t.replace(Regex("\\(0\\)"), "") else t).filter { it in '0'..'9' }
        return when {
            d.isEmpty() -> ""
            plus -> "+$d"
            d.startsWith("00") && d.length > 2 -> "+" + d.drop(2)
            else -> d
        }
    }

    /**
     * Canonical E.164, or null when the number cannot be normalised (short codes, hidden,
     * garbage). [platformE164] converts a national number for a region (the platform's
     * libphonenumber: null when invalid there); [regions] are tried in order (device regions
     * first).
     * No fixed country is ever guessed: a national number no device region accepts gives null
     * and the caller keeps only the raw spellings.
     */
    fun canonical(
        raw: String?,
        regions: List<String>,
        platformE164: (String, String) -> String?,
    ): String? {
        val c = clean(raw)
        if (c.isEmpty() || c.contains('@')) return null
        if (c.startsWith("+")) return if (c.length - 1 in 8..15) c else null
        for (r in regions.map { it.uppercase() }.filter { it.isNotBlank() }.distinct()) {
            platformE164(c, r)?.takeIf { it.startsWith("+") }?.let { return it }
        }
        return null
    }

    /** Rows to write when blocking [raw]: canonical first, then the digits-only and the raw spelling, all with the canonical e164. */
    fun rowsToBlock(raw: String, canonical: String?): List<Row> {
        val spellings = listOfNotNull(canonical, clean(raw).takeIf { it.isNotEmpty() }, raw.trim().takeIf { it.isNotEmpty() }).distinct()
        return spellings.map { Row(it, canonical) }
    }

    /** Every original number to delete when unblocking [raw]: exactly the spellings [rowsToBlock] writes. */
    fun spellings(raw: String, canonical: String?): List<String> = rowsToBlock(raw, canonical).map { it.original }

    /**
     * Migration: the canonical row to add for an existing row, or null if nothing to add
     * (not normalisable, already canonical, or already present). Rows are never deleted.
     */
    fun migrationRow(original: String, canonical: String?, existingOriginals: Set<String>): Row? =
        if (canonical == null || canonical == original || canonical in existingOriginals) null else Row(canonical, canonical)
}
