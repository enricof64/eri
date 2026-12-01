// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain.sms

import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.messaggi.domain.unicodeNfc

/**
 * Normalisation of an SMS correspondent, shared by the local provider reader and the matching
 * against the bridge's SMS rooms. Pure Kotlin.
 *
 * Three kinds, because they must never be mixed up:
 *  - a phone number: [toE164] (region-aware, see [regionCallingCode]) gives the canonical form used
 *    to SEND; the conversation [key] is the last 9 digits of that E.164 number, which is exactly
 *    `PhoneNumbers.matchKey` — the key `PendingSms` and `ChatRoom.contactPhoneCandidate` matching
 *    already use in this module, so "+39 333 123 4567", "333 123 4567" and "0039333..." all land
 *    on the same conversation whatever prefix the bridge happened to format it with;
 *  - a short code (`38656`, `6868`) : the digits, exact, prefixed `s:` — never a contact;
 *  - an alphanumeric sender id (`LA POSTE`, `Amazon`): the trimmed string, exact (case kept),
 *    prefixed `a:`.
 */
object SmsAddress {
    enum class Kind { NUMBER, SHORT_CODE, ALPHA }

    fun kind(raw: String?, regionCc: String = DEFAULT_REGION_CC): Kind? {
        val t = raw?.trim().orEmpty()
        if (t.isEmpty()) return null
        if (t.any { it.isLetter() }) return Kind.ALPHA
        val d = PhoneNumbers.digits(t)
        if (d.isEmpty()) return null
        return if (toE164(t, regionCc) != null) Kind.NUMBER else Kind.SHORT_CODE
    }

    /** The conversation key, or `null` when [raw] is empty/unusable. */
    fun key(raw: String?, regionCc: String = DEFAULT_REGION_CC): String? {
        val t = raw?.trim().orEmpty()
        return when (kind(t, regionCc)) {
            null -> null
            Kind.ALPHA -> "a:$t"
            Kind.SHORT_CODE -> "s:" + PhoneNumbers.digits(t)
            Kind.NUMBER -> PhoneNumbers.matchKey(toE164(t, regionCc))
        }
    }

    /**
     * E.164 with the device's own region (`regionCc` = calling code, e.g. "39"): unlike
     * `PhoneNumbers.toE164`, whose national default is hard-wired to France, an Italian national
     * mobile (`333 1234567`, 10 digits starting with 3) is recognised too. `null` for a short code,
     * an alphanumeric id or anything too short to be a number.
     */
    fun toE164(raw: String?, regionCc: String = DEFAULT_REGION_CC): String? {
        val t = raw?.trim().orEmpty()
        if (t.isEmpty() || t.any { it.isLetter() }) return null
        val d = PhoneNumbers.digits(t)
        if (d.isEmpty()) return null
        return when {
            t.startsWith("+") -> if (d.length in 8..15) "+$d" else null
            d.startsWith("00") && d.length >= 10 -> "+" + d.drop(2)
            regionCc == "39" && d.length in 9..11 -> "+39$d" // Italy keeps the 0 of a landline
            regionCc == "39" && d.length == 12 && d.startsWith("39") -> "+$d"
            regionCc != "39" && d.length == 10 && d.startsWith("0") -> "+" + regionCc + d.drop(1)
            regionCc == "34" && d.length == 9 -> "+34$d" // Spain has no trunk prefix
            d.length in 11..15 -> "+$d"
            // A bare national number of another shape (e.g. a 10-digit mobile of a country this
            // table does not know): the key only uses the LAST 9 digits, so the wrong prefix is
            // harmless for matching and only an approximation for display.
            d.length in 9..10 && !d.startsWith("0") -> "+$regionCc$d"
            else -> null
        }
    }

    /** Calling code of an ISO-3166 region (the SIM/locale country); unknown -> [DEFAULT_REGION_CC]. */
    fun regionCallingCode(iso: String?): String = when (iso?.trim()?.uppercase()) {
        "IT", "VA", "SM" -> "39"
        "FR", "MC" -> "33"
        "BE" -> "32"
        "ES" -> "34"
        "CH" -> "41"
        "DE" -> "49"
        "GB" -> "44"
        "PT" -> "351"
        "LU" -> "352"
        else -> DEFAULT_REGION_CC
    }

    const val DEFAULT_REGION_CC = "33"

    /** Body comparison form: Unicode NFC, every whitespace run collapsed to one space, trimmed. */
    fun normalizeBody(body: String): String =
        unicodeNfc(body).replace(Regex("\\s+"), " ").trim()
}
