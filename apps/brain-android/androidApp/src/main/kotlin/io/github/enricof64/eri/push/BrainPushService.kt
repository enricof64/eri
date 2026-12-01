// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.push

import io.github.enricof64.eri.container
import io.github.enricof64.eri.core.push.AppPushService
import io.github.enricof64.eri.core.push.PushController
import io.github.enricof64.eri.shared.push.PushMessage
import org.unifiedpush.android.connector.FailedReason

/** Second Brain's UnifiedPush receiver (the plumbing is in [AppPushService]). */
class BrainPushService : AppPushService() {
    override val push: PushController get() = PushManager
    override val logTag = "BrainPush"

    override fun onPush(msg: PushMessage, instance: String) {
        // SPEC §177: data-only «today changed» — refresh the widget, show nothing.
        if (msg.type == "refresh") {
            io.github.enricof64.eri.news.BriefingWork.refreshSoon(applicationContext)
            return
        }
        Notifier.show(applicationContext, msg, PushManager.profileName(applicationContext, instance), instance)
        // Archivio delle notifiche: badge e sezione aperta si aggiornano.
        io.github.enricof64.eri.inbox.Inbox.onPush(applicationContext.container)
        // Newsletter/briefing push: refresh news soon.
        if (msg.type == "briefing") {
            io.github.enricof64.eri.news.NewsWork.refreshSoon(applicationContext)
            // the morning brief just ran: its first line goes on the widget
            io.github.enricof64.eri.news.BriefingWork.refreshSoon(applicationContext)
        }
    }

    override fun failureText(reason: FailedReason): String = when (reason) {
        FailedReason.NETWORK -> "Distributore senza rete: riprova più tardi"
        FailedReason.ACTION_REQUIRED -> "Apri ntfy: chiede un'azione (login sul server?)"
        FailedReason.VAPID_REQUIRED -> "Il distributore richiede VAPID (non supportato)"
        FailedReason.INTERNAL_ERROR -> "Errore interno del distributore"
    }
}
