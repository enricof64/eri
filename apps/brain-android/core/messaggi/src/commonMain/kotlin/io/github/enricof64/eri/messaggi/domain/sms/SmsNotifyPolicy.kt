// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain.sms

import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.shared.auth.sha256

/** Who posted a notification: this app's local one, or the bridge's Matrix push. */
enum class SmsNotifySource { LOCAL, MATRIX }

/** Remembers which messages already raised a notification (by fingerprint, never by text). One
 * entry per notification: [consume] removes the closest match, so two identical messages ("ok",
 * "ok") each need their own entry. */
interface SmsNotifyLedger {
    /** Whether an entry of [source] for [fingerprint] exists within the dedupe window of [timestampMillis]. */
    fun contains(source: SmsNotifySource, fingerprint: String, timestampMillis: Long): Boolean

    /** Removes the closest such entry; `true` when there was one. */
    fun consume(source: SmsNotifySource, fingerprint: String, timestampMillis: Long): Boolean
    fun record(source: SmsNotifySource, fingerprint: String, timestampMillis: Long)
}

/**
 * Notification rules for SMS read from this phone. Pure Kotlin.
 *
 * The same SMS can reach the person three ways: Google Messages' own notification (outside this
 * app's control), the Matrix push of the bridge, and — opt-in, off by default — this app's local
 * notification. This app must never add a second one for the same message, in either direction:
 *  - [fingerprint] = hash(contact title key + normalised body); a [SmsNotifyLedger] records it whenever
 *    EITHER notifier posts, and each notifier checks the OTHER one's entries first
 *    (±[SmsMerge.WINDOW_MILLIS], one entry per notification);
 *  - the local notification waits [GRACE_MILLIS] after the message, so a bridge push that is about to
 *    arrive records itself first;
 *  - a bridge push for a message that this phone already holds AND has seen (the provider says read, or
 *    the in-app read mark covers it) is suppressed: when the bridge reconnects after a long gap its
 *    backfill would otherwise re-notify messages read days ago.
 * The ledger holds only hashes and timestamps.
 */
object SmsNotifyPolicy {
    const val GRACE_MILLIS = 2 * 60_000L

    /** Comparison form of a conversation title: a phone number by its 9-digit key, a name lower-cased. */
    fun titleKey(title: String?): String {
        val t = title?.trim().orEmpty()
        return PhoneNumbers.matchKey(t)?.let { "n:$it" } ?: ("t:" + t.lowercase())
    }

    fun fingerprint(titleKey: String, body: String): String {
        val digest = sha256((titleKey + "\u0000" + SmsAddress.normalizeBody(body)).encodeToByteArray())
        return digest.take(10).joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }
    }

    /** The title a local notification for [row] carries (the contact name, else the raw address). */
    fun titleFor(row: LocalSmsMessage, nameFor: (String) -> String?): String = nameFor(row.address)?.takeIf { it.isNotBlank() } ?: row.address

    /**
     * Should the Matrix push of a message ([title] as the notifier resolves it, [body], [timestampMillis])
     * be dropped because this phone already notified for it or already has it as seen?
     */
    fun matrixPushIsRedundant(
        title: String,
        body: String,
        timestampMillis: Long,
        local: List<LocalSmsMessage>,
        nameFor: (String) -> String?,
        readUpTo: (key: String) -> Long,
        ledger: SmsNotifyLedger,
    ): Boolean {
        if (ledger.consume(SmsNotifySource.LOCAL, fingerprint(titleKey(title), body), timestampMillis)) return true
        val wanted = SmsAddress.normalizeBody(body)
        if (wanted.isEmpty()) return false
        val titleKey = titleKey(title)
        // The phone row this push is about: the CLOSEST in time with the same text and correspondent, so a
        // second identical message does not borrow the "already read" state of the first.
        val row = local.filter { l ->
            !l.outgoing && SmsAddress.normalizeBody(l.body) == wanted &&
                kotlin.math.abs(l.timestampMillis - timestampMillis) <= SmsMerge.WINDOW_MILLIS &&
                (titleKey(titleFor(l, nameFor)) == titleKey || titleKey(l.address) == titleKey || SmsAddress.key(title) == l.key)
        }.minByOrNull { kotlin.math.abs(it.timestampMillis - timestampMillis) } ?: return false
        return row.read || row.timestampMillis <= readUpTo(row.key)
    }

    /** Should [row] raise a LOCAL notification now? */
    fun localNeedsNotification(
        row: LocalSmsMessage,
        nowMillis: Long,
        nameFor: (String) -> String?,
        readUpTo: (key: String) -> Long,
        notifiedUpToMillis: Long,
        ledger: SmsNotifyLedger,
    ): Boolean {
        if (row.outgoing || row.read || row.body.isBlank()) return false
        if (row.timestampMillis <= readUpTo(row.key) || row.timestampMillis <= notifiedUpToMillis) return false
        if (nowMillis - row.timestampMillis < GRACE_MILLIS) return false
        return !ledger.contains(SmsNotifySource.MATRIX, fingerprint(titleKey(titleFor(row, nameFor)), row.body), row.timestampMillis)
    }
}
