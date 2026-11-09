package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.calls.PhoneNumbers

/**
 * p2.9 (SPEC §189.32): «Dopo la chiamata» is offered ONCE per call. Closing it (saved or
 * dismissed) marks the number handled at that moment; any later attempt to offer it for a call
 * of that number that started before the mark (the main screen's own after-call path, the app
 * reopened) is skipped. Pure: [marks] is number key → handled-at millis.
 */
object AfterCallLedger {
    /** Calls placed up to this long before the screen's own start time count as the same call. */
    const val SLACK_MS = 5 * 60_000L
    const val MAX = 50

    fun key(number: String): String = PhoneNumbers.matchKey(number) ?: number.filter { it.isDigit() }

    fun handled(marks: Map<String, Long>, number: String, callAtMillis: Long): Boolean =
        marks[key(number)]?.let { it >= callAtMillis - SLACK_MS } == true

    fun mark(marks: Map<String, Long>, number: String, now: Long): Map<String, Long> =
        (marks + (key(number) to now)).entries.sortedByDescending { it.value }.take(MAX).associate { it.key to it.value }
}
