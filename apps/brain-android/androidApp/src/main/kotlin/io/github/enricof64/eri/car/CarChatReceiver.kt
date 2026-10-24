package io.github.enricof64.eri.car

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.core.app.RemoteInput
import io.github.enricof64.eri.container
import kotlinx.coroutines.launch

/**
 * Le azioni della chat di ERI nelle notifiche dell'auto ([CarChat]): il testo
 * dettato con «Rispondi» e «Segna come letto». Non esportato: arriva solo dai
 * PendingIntent della notifica. goAsync tiene vivo il processo mentre il
 * server risponde (il turno ha un suo timeout, sotto quello del sistema).
 */
class CarChatReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            CarChat.ACTION_READ -> CarChat.markRead(context)
            CarChat.ACTION_REPLY -> {
                val text = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(CarChat.REPLY_KEY)?.toString()?.trim()
                if (text.isNullOrEmpty()) return
                Log.i(CAR_TAG, "chat in auto: risposta dettata (${text.length} caratteri)")
                val pending = goAsync()
                context.container.appScope.launch {
                    try {
                        CarChat.onReply(context.applicationContext, text)
                    } finally {
                        pending.finish()
                    }
                }
            }
        }
    }
}
