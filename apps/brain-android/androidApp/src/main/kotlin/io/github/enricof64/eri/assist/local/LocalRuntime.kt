// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.local

import android.content.Context
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import io.github.enricof64.eri.shared.assist.local.LocalSpeaker
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import java.util.Locale
import java.util.UUID
import kotlin.coroutines.resume

/**
 * «Siamo online?» per il router (SPEC §4.B): la regola comune di
 * [io.github.enricof64.eri.shared.net.ServerReachability] (rete validata + server che ha
 * fallito da meno di `serverBackoffMs`), la stessa che usa ERI Chat offline.
 * Qui si aggiunge solo il motivo nel lessico del router.
 */
class Connectivity(context: Context, serverBackoffMs: Long = 60_000) :
    io.github.enricof64.eri.shared.net.NetworkReachability(context, serverBackoffMs) {

    /** Perché [online] è falso: niente rete validata, o rete sì ma il server ha fallito da poco. */
    fun offlineCause(): io.github.enricof64.eri.shared.assist.local.OfflineCause =
        if (unreachable() == io.github.enricof64.eri.shared.net.Unreachable.NO_NETWORK) io.github.enricof64.eri.shared.assist.local.OfflineCause.OFFLINE
        else io.github.enricof64.eri.shared.assist.local.OfflineCause.SERVER_NOT_RESPONDING

    companion object {
        const val TAG = "BrainLocal"
    }
}

/**
 * Voce delle risposte locali: TextToSpeech di sistema (il TTS di ERI sta sul
 * server). Al merge con P4b potrà essere Piper/sherpa-onnx dietro la stessa
 * interfaccia [LocalSpeaker].
 */
class SystemSpeaker(context: Context) : LocalSpeaker {
    private val ready = CompletableDeferred<Boolean>()
    private val tts: TextToSpeech = TextToSpeech(context.applicationContext) { status ->
        ready.complete(status == TextToSpeech.SUCCESS)
    }

    override suspend fun speak(text: String, lang: String) {
        if (withTimeoutOrNull(3_000) { ready.await() } != true) {
            Log.w(TAG, "TextToSpeech di sistema non pronto: risposta solo scritta")
            return
        }
        val locale = when (lang) { "fr" -> Locale.FRENCH; "en" -> Locale.ENGLISH; else -> Locale.ITALIAN }
        runCatching { tts.language = locale }
        val id = UUID.randomUUID().toString()
        withTimeoutOrNull(30_000) {
            suspendCancellableCoroutine { cont ->
                tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) {}
                    override fun onDone(utteranceId: String?) { if (utteranceId == id && cont.isActive) cont.resume(Unit) }
                    @Deprecated("Deprecated in Java")
                    override fun onError(utteranceId: String?) { if (utteranceId == id && cont.isActive) cont.resume(Unit) }
                    override fun onStop(utteranceId: String?, interrupted: Boolean) { if (utteranceId == id && cont.isActive) cont.resume(Unit) }
                })
                cont.invokeOnCancellation { tts.stop() }
                if (tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, id) != TextToSpeech.SUCCESS && cont.isActive) cont.resume(Unit)
            }
        }
    }

    override fun stop() {
        runCatching { tts.stop() }
    }

    fun shutdown() {
        runCatching { tts.stop(); tts.shutdown() }
    }

    companion object {
        const val TAG = "BrainLocal"
    }
}
