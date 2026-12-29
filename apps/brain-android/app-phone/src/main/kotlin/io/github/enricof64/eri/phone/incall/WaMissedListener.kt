// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.incall

import android.app.Notification
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import io.github.enricof64.eri.phone.domain.WaCalls
import io.github.enricof64.eri.phone.domain.WaMissed
import io.github.enricof64.eri.phone.phoneContainerOrNull

/**
 * Notification access, used for ONE thing (SPEC §895, §1009): to notice WhatsApp's call notifications — «missed call», the
 * ringing one and the «ongoing call» one — so that Recenti can list the call. The first line drops every notification that is not WhatsApp's; nothing is read from the active list, nothing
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
            val title = x.getCharSequence(Notification.EXTRA_TITLE)?.toString()
            val text = x.getCharSequence(Notification.EXTRA_TEXT)?.toString()
            WaMissed.parse(sbn.packageName, n.category, title, text, sbn.postTime)?.let { store.add(it); return }
            // the key carries the Android user too, so a second copy of WhatsApp (a clone) never mixes with the first
            WaCalls.parse(
                sbn.packageName, n.category, (n.flags and Notification.FLAG_ONGOING_EVENT) != 0, title, text,
                x.getBoolean(Notification.EXTRA_SHOW_CHRONOMETER), n.`when`, n.fullScreenIntent != null, System.currentTimeMillis(),
            )?.let { store.signal(sbn.key, it) }
        }
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification?) {
        if (sbn == null || sbn.packageName !in WaMissed.PACKAGES) return
        val store = phoneContainerOrNull?.waMissed ?: return
        if (!store.enabled) return
        runCatching { store.removed(sbn.key) }
    }
}
