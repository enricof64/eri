// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist

import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import androidx.core.content.ContextCompat
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.speech.RecognitionService
import android.speech.SpeechRecognizer
import android.service.voice.VoiceInteractionService
import android.service.voice.VoiceInteractionSession
import android.service.voice.VoiceInteractionSessionService
import android.util.Log
import io.github.enricof64.eri.BrainApplication
import java.lang.ref.WeakReference

// Lo scheletro che rende "Second Brain" selezionabile come assistente digitale
// predefinito (ruolo ASSISTANT): Impostazioni → App predefinite → Assistente
// digitale, e su One UI "Tasto laterale → Tieni premuto → Assistente digitale".
//
// Il sistema accetta un VoiceInteractionService solo se il suo XML
// (res/xml/voice_interaction_service.xml) nomina sia un sessionService sia un
// recognitionService: per questo esiste BrainRecognitionService, oggi vuoto.
//
// STATO: eseguito su emulatore (ruolo accettato, pannello col tasto ASSIST);
// il pannello 0.1.0 è stato provato dal proprietario sul telefono di prova il 2026-10-06.

class BrainVoiceInteractionService : VoiceInteractionService() {
    override fun onReady() {
        super.onReady()
        current = WeakReference(this)
        // Ora dell'ultimo sblocco: distingue «nascosta dallo sblocco in corso» (si riapre) da «chiusa col tasto Home».
        if (presentReceiver == null) {
            presentReceiver = object : BroadcastReceiver() {
                override fun onReceive(c: Context?, i: Intent?) {
                    if (i?.action == Intent.ACTION_USER_PRESENT) lastUnlockAt = SystemClock.elapsedRealtime()
                }
            }.also { r ->
                runCatching { ContextCompat.registerReceiver(this, r, IntentFilter(Intent.ACTION_USER_PRESENT), ContextCompat.RECEIVER_NOT_EXPORTED) }
                    .onFailure { Log.w(TAG, "ricevitore dello sblocco non registrato: ${it.message}") }
            }
        }
        Log.i(TAG, "VoiceInteractionService pronto: Second Brain è l'assistente attivo")
        // The system keeps this service alive: a cheap moment to notice a dead wake word and try to bring it back.
        runCatching { io.github.enricof64.eri.assist.voice.offline.WakeWordLiveness.check(this, "assistant-ready", tryStart = true) }
        // Modello locale caldo fin dall'avvio (se acceso, scaricato e la RAM basta).
        runCatching { (application as BrainApplication).container.localModels.keepWarm("servizio assistente pronto") }
    }

    /**
     * Tasto/affordance dell'assistente sulla schermata di blocco (chiamato solo
     * perché l'XML dichiara supportsLaunchVoiceAssistFromKeyguard="true"). Il
     * contratto di Android: avviare un'attività che si mostra sopra il blocco.
     * È il pannello minimo: ora, data, meteo, timer e sveglia; il resto chiede
     * lo sblocco e prosegue dopo.
     */
    override fun onLaunchVoiceAssistFromKeyguard() {
        Log.i(TAG, "assistente avviato dalla schermata di blocco → pannello sopra il blocco")
        runCatching { startActivity(AssistLockActivity.intent(this, "keyguard")) }
            .onFailure {
                Log.w(TAG, "pannello sopra il blocco non avviato (${it.message}): provo con la sessione")
                showSession(Bundle(), VoiceInteractionSession.SHOW_WITH_ASSIST)
            }
    }

    private var presentReceiver: BroadcastReceiver? = null

    override fun onShutdown() {
        presentReceiver?.let { runCatching { unregisterReceiver(it) } }
        presentReceiver = null
        current = null
        super.onShutdown()
    }

    companion object {
        const val TAG = "BrainAssist"
        @Volatile private var current: WeakReference<BrainVoiceInteractionService>? = null

        /** P4b: Second Brain è l'assistente attivo (il servizio è pronto), quindi [reopen] funziona. */
        fun isActive(): Boolean = current?.get() != null

        /**
         * Riapre il pannello dell'Assist (per esempio dopo aver concesso il
         * microfono dall'attività dei permessi). Funziona solo se Second Brain è
         * l'assistente attivo; altrimenti non fa nulla.
         */
        fun reopen(question: String? = null) {
            val svc = current?.get()
            if (svc == null) {
                Log.w(TAG, "reopen: il servizio dell'assistente non è attivo")
                return
            }
            pendingQuestion = question?.trim()?.takeIf { it.isNotEmpty() }?.let { it to SystemClock.elapsedRealtime() }
            BrainAssistSession.liveSession()?.let { Log.i(TAG, "reopen: sessione esistente ${it.describe()}") }
            svc.showSession(Bundle(), VoiceInteractionSession.SHOW_WITH_ASSIST or VoiceInteractionSession.SHOW_WITH_SCREENSHOT)
        }

        /** Domanda fatta sopra il blocco, da riprendere nella sessione aperta dopo lo sblocco (vale 60 s, una volta). */
        @Volatile private var pendingQuestion: Pair<String, Long>? = null

        fun takePendingQuestion(): String? {
            val p = pendingQuestion ?: return null
            pendingQuestion = null
            return p.first.takeIf { SystemClock.elapsedRealtime() - p.second < 60_000 }
        }

        @Volatile private var lastReshowAt = 0L
        @Volatile private var lastUnlockAt = 0L

        /** Sbloccato negli ultimi 5 s. */
        fun unlockedRecently(): Boolean = lastUnlockAt > 0 && SystemClock.elapsedRealtime() - lastUnlockAt < 5_000

        /** Una riapertura automatica negli ultimi 10 s: la seguente non si ritenta (niente cicli). */
        fun retriedRecently(): Boolean = lastReshowAt > 0 && SystemClock.elapsedRealtime() - lastReshowAt < 10_000

        /**
         * La sessione è stata nascosta dal sistema prima di disegnarsi, appena
         * aperta (telefono di prova: tasto laterale con l'impronta, lo sblocco in corso la
         * nasconde). Fra 600 ms: se il telefono è ancora bloccato si apre il
         * pannello sopra il blocco, altrimenti si riapre l'Assist. Una volta sola.
         */
        fun reshowAfterSystemHide(why: String) {
            val svc = current?.get() ?: return
            lastReshowAt = SystemClock.elapsedRealtime()
            Handler(Looper.getMainLooper()).postDelayed({
                val km = svc.getSystemService(KeyguardManager::class.java)
                val locked = km != null && (km.isKeyguardLocked || km.isDeviceLocked)
                Log.i(TAG, "$why: riapertura automatica, bloccato=$locked")
                if (locked) {
                    runCatching { svc.startActivity(AssistLockActivity.intent(svc, "riapertura")) }
                        .onFailure { Log.w(TAG, "$why: pannello sopra il blocco non avviato: ${it.message}") }
                } else {
                    svc.showSession(Bundle(), VoiceInteractionSession.SHOW_WITH_ASSIST or VoiceInteractionSession.SHOW_WITH_SCREENSHOT)
                }
            }, 600)
        }
    }
}

class BrainVoiceInteractionSessionService : VoiceInteractionSessionService() {
    override fun onNewSession(args: Bundle?): VoiceInteractionSession {
        // Una sessione precedente ancora viva qui è un'anomalia (doveva passare da
        // onDestroy): la registra il log, la chiude BrainAssistSession.onCreate.
        BrainAssistSession.liveSession()?.let {
            Log.w(BrainVoiceInteractionService.TAG, "onNewSession: la sessione precedente è ancora viva (${it.describe()})")
        }
        Log.i(BrainVoiceInteractionService.TAG, "onNewSession")
        return BrainAssistSession(this)
    }
}

/**
 * Riconoscimento vocale di sistema: obbligatorio per il ruolo, non ancora
 * implementato. Lo STT vero passa dal server (alias STT del server, SPEC §0),
 * attraverso il WebSocket dell'Assist (P1), non da questa API.
 */
class BrainRecognitionService : RecognitionService() {
    override fun onStartListening(recognizerIntent: Intent?, listener: Callback) {
        listener.error(SpeechRecognizer.ERROR_CLIENT)
    }
    override fun onCancel(listener: Callback) = Unit
    override fun onStopListening(listener: Callback) = Unit
}
