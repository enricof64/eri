// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app.push

import io.github.enricof64.eri.mailui.MailAlertStatus

/** The pure parts of the new-mail alert (no Android here, so the JVM tests cover them). */
object MailAlertLogic {
    private val COUNT = Regex("""^(\d{1,5}) new mails?$""")

    /**
     * The number in a server body of the shape «N new mail(s)», else null. The server sends a count and nothing else; the app only ever
     * shows a count of its own language, so even a server that put a sender or a subject in the text could not make it appear.
     */
    fun count(body: String): Int? = COUNT.matchEntire(body.trim())?.groupValues?.get(1)?.toIntOrNull()?.takeIf { it > 0 }

    /** The line under the «Notify me of new mail» switch. */
    fun status(enabled: Boolean, distributorInstalled: Boolean, canNotify: Boolean, error: String?, registered: Boolean): MailAlertStatus = when {
        !enabled -> MailAlertStatus.NONE
        !distributorInstalled -> MailAlertStatus.NO_DISTRIBUTOR
        error != null -> MailAlertStatus.ERROR
        !canNotify -> MailAlertStatus.DENIED
        registered -> MailAlertStatus.OK
        else -> MailAlertStatus.PENDING
    }
}
