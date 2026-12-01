// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data.sms

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.messaggi.domain.sms.SmsMerge
import io.github.enricof64.eri.messaggi.domain.sms.SmsNotifyLedger
import io.github.enricof64.eri.messaggi.domain.sms.SmsNotifySource

/**
 * [SmsNotifyLedger] kept in app-private preferences: `<L|M>:<fingerprint>:<timestamp>` entries only (a
 * hash of the title and text, never the text itself), pruned after a week. Excluded from backup like
 * every preference of this app (`allowBackup` is off and the extraction rules exclude them).
 */
class PrefsSmsNotifyLedger(context: Context, private val nowMillis: () -> Long = System::currentTimeMillis) : SmsNotifyLedger {
    private val prefs = context.applicationContext.getSharedPreferences("messaggi_sms_notified", Context.MODE_PRIVATE)
    private val lock = Any()

    private fun entries(): Set<String> = prefs.getStringSet(KEY, emptySet()) ?: emptySet()

    private fun tag(source: SmsNotifySource) = if (source == SmsNotifySource.LOCAL) "L" else "M"

    /** Entries of [source] for [fingerprint] within the window, as (raw, timestamp). */
    private fun matching(source: SmsNotifySource, fingerprint: String, timestampMillis: Long): List<Pair<String, Long>> =
        entries().mapNotNull { e ->
            val parts = e.split(':')
            if (parts.size != 3 || parts[0] != tag(source) || parts[1] != fingerprint) return@mapNotNull null
            val ts = parts[2].toLongOrNull() ?: return@mapNotNull null
            if (kotlin.math.abs(ts - timestampMillis) <= SmsMerge.WINDOW_MILLIS) e to ts else null
        }

    override fun contains(source: SmsNotifySource, fingerprint: String, timestampMillis: Long): Boolean =
        synchronized(lock) { matching(source, fingerprint, timestampMillis).isNotEmpty() }

    override fun consume(source: SmsNotifySource, fingerprint: String, timestampMillis: Long): Boolean = synchronized(lock) {
        val closest = matching(source, fingerprint, timestampMillis).minByOrNull { kotlin.math.abs(it.second - timestampMillis) } ?: return@synchronized false
        prefs.edit { putStringSet(KEY, entries() - closest.first) }
        true
    }

    override fun record(source: SmsNotifySource, fingerprint: String, timestampMillis: Long) = synchronized(lock) {
        val keep = entries().filter { e -> e.substringAfterLast(':').toLongOrNull()?.let { nowMillis() - it < RETENTION_MILLIS } == true }
        prefs.edit { putStringSet(KEY, (keep + "${tag(source)}:$fingerprint:$timestampMillis").toSet()) }
    }

    private companion object {
        const val KEY = "entries"
        const val RETENTION_MILLIS = 7L * 24 * 60 * 60 * 1000
    }
}
