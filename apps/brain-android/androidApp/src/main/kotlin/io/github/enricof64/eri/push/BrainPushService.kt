package io.github.enricof64.eri.push

import android.util.Log
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.push.PushMessage
import kotlinx.coroutines.launch
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage as UpMessage

/**
 * Riceve dal connector UnifiedPush endpoint nuovi, messaggi ed errori.
 * Il lavoro di rete gira nello scope dell'applicazione: il servizio può essere
 * scollegato appena ritorna.
 */
class BrainPushService : PushService() {

    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        val ctx = applicationContext
        ctx.container.appScope.launch {
            PushManager.onNewEndpoint(ctx, instance, endpoint.url, endpoint.pubKeySet?.pubKey, endpoint.pubKeySet?.auth)
        }
    }

    override fun onMessage(message: UpMessage, instance: String) {
        val text = message.content.decodeToString()
        val msg = PushMessage.parse(text)
        if (msg == null) {
            Log.i(TAG, "messaggio vuoto o illeggibile scartato (decrypted=${message.decrypted})")
            return
        }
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

    override fun onRegistrationFailed(reason: FailedReason, instance: String) {
        val text = when (reason) {
            FailedReason.NETWORK -> "Distributore senza rete: riprova più tardi"
            FailedReason.ACTION_REQUIRED -> "Apri ntfy: chiede un'azione (login sul server?)"
            FailedReason.VAPID_REQUIRED -> "Il distributore richiede VAPID (non supportato)"
            FailedReason.INTERNAL_ERROR -> "Errore interno del distributore"
        }
        Log.w(TAG, "registrazione UnifiedPush fallita ($instance): $reason")
        PushManager.onFailed(applicationContext, instance, text)
    }

    override fun onUnregistered(instance: String) {
        Log.i(TAG, "istanza $instance deregistrata dal distributore")
        PushManager.onUnregistered(applicationContext, instance)
    }

    private companion object { const val TAG = "BrainPush" }
}
