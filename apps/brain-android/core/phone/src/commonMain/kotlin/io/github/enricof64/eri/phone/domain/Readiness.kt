// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.model.CallerIndexEntry

/**
 * Codes typed on the keypad that are not phone numbers (SPEC §189.20). As the default
 * dialer ERI must handle them like Samsung Phone does:
 * - `*#*#<digits>#*#*` secret codes → `TelephonyManager.sendDialerSpecialCode` (default dialer only);
 * - `*#06#` (IMEI) → not readable by an app: the system's «Info sul telefono» page;
 * - other MMI / USSD (`*21#`, `*#21#`, `##002#`, `*123#`) → placed through Telecom like a call:
 *   the telephony stack runs them and shows its own result dialog. Always cellular, never WhatsApp.
 */
object Mmi {
    enum class Kind { NONE, SECRET, IMEI, MMI }

    private val SECRET = Regex("^\\*#\\*#([0-9]+)#\\*#\\*$")
    private val MMI = Regex("^[*#]{1,3}[0-9*#]*#$")

    fun kind(raw: String): Kind {
        val n = raw.trim().replace(" ", "")
        return when {
            SECRET.matches(n) -> Kind.SECRET
            n == "*#06#" -> Kind.IMEI
            MMI.matches(n) -> Kind.MMI
            else -> Kind.NONE
        }
    }

    /** The digits of a secret code (`*#*#4636#*#*` → `4636`). */
    fun secretCode(raw: String): String? = SECRET.find(raw.trim().replace(" ", ""))?.groupValues?.get(1)
}

/** Automatic recording (SPEC §189.21, experimental, device-bound). */
enum class AutoRecordMode(val wire: String) { OFF("off"), ALL("all"), UNKNOWN("unknown"), CHOSEN("chosen");
    companion object { fun of(s: String?) = entries.firstOrNull { it.wire == s } ?: OFF }
}

/**
 * The «never record» list: the contacts the server flags as excluded in the caller index (`excluded`), by the last digits of
 * their numbers (the same key the index uses). Synced to the phone so the rule is applied BEFORE a recording starts, not only
 * after the upload.
 */
object NeverRecord {
    fun keys(entries: List<CallerIndexEntry>): Set<String> =
        entries.filter { it.excluded }.map { it.key }.filter { it.isNotBlank() }.toSet()

    fun contains(number: String, keys: Set<String>): Boolean =
        keys.isNotEmpty() && (ChannelChoices.keyOf(number)?.let { it in keys } == true)
}

object AutoRecord {
    /**
     * Start recording this call by itself? Never an emergency call; [chosen] = the match keys
     * of the contacts marked «Registra sempre»; [never] = the keys of the excluded contacts (the «never record» list), which
     * win over every mode, «Registra sempre» included.
     */
    fun should(
        mode: AutoRecordMode, number: String, isContact: Boolean, emergency: Boolean, chosen: Set<String>,
        never: Set<String> = emptySet(),
    ): Boolean {
        if (emergency || number.isBlank()) return false
        if (NeverRecord.contains(number, never)) return false
        return when (mode) {
            AutoRecordMode.OFF -> false
            AutoRecordMode.ALL -> true
            AutoRecordMode.UNKNOWN -> !isContact
            AutoRecordMode.CHOSEN -> ChannelChoices.keyOf(number)?.let { it in chosen } == true
        }
    }
}

/** «Rifiuta con messaggio» templates (SPEC §189.20): the person's, synced; at most 5, 160 characters each. */
object ReplyTemplates {
    const val MAX = 5
    const val MAX_LEN = 160

    fun clean(raw: List<String>): List<String> =
        raw.map { it.trim().take(MAX_LEN) }.filter { it.isNotEmpty() }.distinct().take(MAX)
}

/** DTMF (G8, AOSP DialpadFragment): only the 12 keys; a tone lasts at least [MIN_MS] even on a short tap. */
object Dtmf {
    const val MIN_MS = 150L
    fun is12Key(c: Char) = c in '0'..'9' || c == '*' || c == '#'
}

/** G1: two crashes during calls within [WINDOW_MS] = a crash loop. Pure, tested. */
object CrashLoop {
    const val WINDOW_MS = 10 * 60_000L

    fun record(stamps: List<Long>, now: Long): List<Long> = (stamps.filter { now - it < WINDOW_MS } + now).takeLast(5)

    fun looping(stamps: List<Long>, now: Long): Boolean = stamps.count { now - it < WINDOW_MS } >= 2
}
