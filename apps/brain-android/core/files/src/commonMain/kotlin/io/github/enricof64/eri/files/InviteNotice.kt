// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * Which offers are worth a notification: the pending ones the person has not been told about yet. Pure, so the rule is tested on the
 * JVM; the platform keeps the set of announced ids (iOS: the user defaults) and posts the notification.
 */
object InviteNotice {
    /** Pending offers in [received] whose id is not in [seen]: newest first. */
    fun fresh(received: List<Invitation>, seen: Set<Long>): List<Invitation> =
        received.filter { it.status == "pending" && it.id !in seen }.sortedWith(compareByDescending<Invitation> { it.created }.thenByDescending { it.id })

    /**
     * What to remember after a check: the offers pending NOW. One that was answered, withdrawn or has expired leaves the set (it can
     * never come back under the same id), so the set stays as small as the inbox.
     */
    fun remember(received: List<Invitation>): Set<Long> = received.filter { it.status == "pending" }.map { it.id }.toSet()

    fun encode(ids: Set<Long>): String = ids.sorted().joinToString(",")

    fun decode(text: String?): Set<Long> = text.orEmpty().split(',').mapNotNull { it.trim().toLongOrNull() }.toSet()
}
