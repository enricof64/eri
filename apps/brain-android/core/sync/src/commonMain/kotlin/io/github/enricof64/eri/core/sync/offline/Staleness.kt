// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

/**
 * How old the pack the screens are showing is. The banner appears only while data comes from the pack (the server did not answer):
 * [ageMs] is for the sentence "updated 3 hours ago", [veryOld] switches it to the warning wording.
 */
data class Staleness(val ageMs: Long, val veryOld: Boolean) {
    companion object {
        /** Past this the data is old enough to say so loudly (calendar and tasks may have moved). */
        const val VERY_OLD_MS = 24L * 60 * 60 * 1000

        fun of(stored: StoredPack, nowMs: Long): Staleness {
            val age = (nowMs - stored.savedAtMs).coerceAtLeast(0)   // a clock set back never gives a negative age
            return Staleness(age, age >= VERY_OLD_MS)
        }
    }
}
