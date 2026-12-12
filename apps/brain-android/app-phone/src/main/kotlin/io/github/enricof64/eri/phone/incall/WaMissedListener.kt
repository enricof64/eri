// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.incall

import android.app.Notification
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import io.github.enricof64.eri.phone.domain.WaMissed
import io.github.enricof64.eri.phone.phoneContainerOrNull

/**
 * Notification access, used for ONE thing (SPEC §895): to notice WhatsApp's «missed call» notification so that Recenti can
 * list it. The first line drops every notification that is not WhatsApp's; nothing is read from the active list, nothing
 * is forwarded anywhere, and while the switch in Impostazioni is off even WhatsApp's are dropped before they are opened.
 */
class WaMissedListener : NotificationListenerService() {
    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        if (sbn == null || sbn.packageName !in WaMissed.PACKAGES) return
        val store = phoneContainerOrNull?.waMissed ?: return
        if (!store.enabled) return
        runCatching {
            val n = sbn.notification
            val x = n.extras
            val ev = WaMissed.parse(
                sbn.packageName, n.category,
                x.getCharSequence(Notification.EXTRA_TITLE)?.toString(),
                x.getCharSequence(Notification.EXTRA_TEXT)?.toString(),
                sbn.postTime,
            ) ?: return
            store.add(ev)
        }
    }
}
