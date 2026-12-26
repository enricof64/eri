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

    /** What happens when the person switches the alert on. */
    enum class SwitchOn { ENABLE, ASK, BLOCKED }

    /**
     * [sdk13] = Android 13+ (the runtime permission exists). Without the permission we ask (the system may answer «denied» at once when it was
     * refused before: that arrives as an answer, see [afterAnswer]); with it but notifications switched off for the app in the system settings,
     * asking would not help, so the person is told where to turn them on.
     */
    fun switchOn(sdk13: Boolean, hasPermission: Boolean, notificationsEnabled: Boolean): SwitchOn = when {
        sdk13 && !hasPermission -> SwitchOn.ASK
        !notificationsEnabled -> SwitchOn.BLOCKED
        else -> SwitchOn.ENABLE
    }

    /** The system's answer to the permission prompt: granted = go on, refused = the switch stays off and the reason is shown. */
    fun afterAnswer(granted: Boolean): SwitchOn = if (granted) SwitchOn.ENABLE else SwitchOn.BLOCKED
}
