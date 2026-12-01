// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.car

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import io.github.enricof64.eri.shared.assist.car.VoiceConfirmation
import io.github.enricof64.eri.shared.assist.car.YesNo
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.util.Locale
import kotlin.coroutines.resume

/**
 * P6: la conferma A VOCE di un'azione rischiosa in auto (SMS, chiamata):
 * «Mando a Bob: arrivo. Confermi?» → «sì» / «no».
 *
 * - La domanda la dice il TTS di sistema (Android TextToSpeech), sull'uso
 *   «guida vocale» come la voce di ERI: il server non ha un messaggio per
 *   far pronunciare una frase arbitraria a metà turno.
 * - La risposta la riconosce lo SpeechRecognizer di sistema, preferendo quello
 *   sul telefono (offline). ATTENZIONE: l'app stessa dichiara un
 *   RecognitionService VUOTO (serve al ruolo di assistente) e, da assistente
 *   predefinito, potrebbe essere proprio lei il riconoscitore «di default»;
 *   per questo si sceglie esplicitamente un servizio di un ALTRO pacchetto.
 * - La frase si interpreta con [VoiceConfirmation] (regole comuni, testate):
 *   nel dubbio non si esegue. Due tentativi, poi restano i pulsanti dell'auto.
 *
 * DA VERIFICARE in auto: lo SpeechRecognizer usa il microfono che sceglie lui
 * (probabilmente quello del telefono, non quello dell'auto). Se in macchina non
 * sente, la conferma si fa coi pulsanti Sì/No dello schermo, sempre presenti.
 */
class CarVoiceConfirmer(private val context: Context) {
    private var tts: TextToSpeech? = null
    private var ttsReady: CompletableDeferred<Boolean>? = null

    /** Domanda + ascolto, fino a 2 tentativi. UNKNOWN = decide l'utente coi pulsanti. */
    suspend fun ask(question: String): YesNo = withContext(Dispatchers.Main) {
        for (attempt in 0 until 2) {
            speak(if (attempt == 0) question else "Non ho capito. Sì o no?")
            val heard = listen()
            val r = VoiceConfirmation.parseBest(heard)
            Log.i(CAR_TAG, "conferma a voce, tentativo ${attempt + 1}: $heard → $r")
            if (r != YesNo.UNKNOWN) return@withContext r
        }
        YesNo.UNKNOWN
    }

    /** Dice una frase breve (esito, errore) senza aspettare risposta. */
    suspend fun say(text: String) = withContext(Dispatchers.Main) { speak(text) }

    fun close() {
        tts?.let { runCatching { it.stop(); it.shutdown() } }
        tts = null
        ttsReady = null
    }

    private suspend fun ensureTts(): TextToSpeech? {
        tts?.let { t -> return if (ttsReady?.await() == true) t else null }
        val ready = CompletableDeferred<Boolean>().also { ttsReady = it }
        val t = TextToSpeech(context) { status -> ready.complete(status == TextToSpeech.SUCCESS) }
        tts = t
        val ok = withTimeoutOrNull(4_000) { ready.await() } ?: false
        if (!ok) {
            Log.w(CAR_TAG, "TTS di sistema non pronto")
            return null
        }
        t.setAudioAttributes(
            android.media.AudioAttributes.Builder()
                .setUsage(CAR_TTS_USAGE)
                .setContentType(android.media.AudioAttributes.CONTENT_TYPE_SPEECH).build(),
        )
        runCatching { t.language = Locale.ITALIAN }
        return t
    }

    private suspend fun speak(text: String) {
        val t = ensureTts() ?: return
        val done = CompletableDeferred<Unit>()
        t.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) {}
            override fun onDone(utteranceId: String?) { done.complete(Unit) }
            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) { done.complete(Unit) }
            override fun onError(utteranceId: String?, errorCode: Int) { done.complete(Unit) }
        })
        t.speak(text, TextToSpeech.QUEUE_FLUSH, null, "eri-confirm")
        withTimeoutOrNull(15_000) { done.await() }
    }

    /** Un servizio di riconoscimento che NON sia il nostro (vuoto). null = nessuno. */
    private fun createRecognizer(): SpeechRecognizer? {
        if (SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) {
            return runCatching { SpeechRecognizer.createOnDeviceSpeechRecognizer(context) }.getOrNull()
        }
        @Suppress("DEPRECATION") // la variante con ResolveInfoFlags esiste solo da API 33 (minSdk 31)
        val other: ComponentName? = context.packageManager
            .queryIntentServices(Intent(android.speech.RecognitionService.SERVICE_INTERFACE), 0)
            .map { ComponentName(it.serviceInfo.packageName, it.serviceInfo.name) }
            .firstOrNull { it.packageName != context.packageName }
        return other?.let { runCatching { SpeechRecognizer.createSpeechRecognizer(context, it) }.getOrNull() }
    }

    private suspend fun listen(): List<String> {
        val sr = createRecognizer() ?: run {
            Log.w(CAR_TAG, "nessun riconoscitore vocale di sistema: conferma solo coi pulsanti")
            return emptyList()
        }
        return try {
            withTimeoutOrNull(9_000) {
                suspendCancellableCoroutine { cont ->
                    sr.setRecognitionListener(object : RecognitionListener {
                        override fun onResults(results: Bundle?) {
                            val list = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION).orEmpty()
                            if (cont.isActive) cont.resume(list)
                        }
                        override fun onError(error: Int) {
                            Log.i(CAR_TAG, "riconoscimento: errore $error")
                            if (cont.isActive) cont.resume(emptyList())
                        }
                        override fun onReadyForSpeech(params: Bundle?) {}
                        override fun onBeginningOfSpeech() {}
                        override fun onRmsChanged(rmsdB: Float) {}
                        override fun onBufferReceived(buffer: ByteArray?) {}
                        override fun onEndOfSpeech() {}
                        override fun onPartialResults(partialResults: Bundle?) {}
                        override fun onEvent(eventType: Int, params: Bundle?) {}
                    })
                    val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                        .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                        .putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault().toLanguageTag())
                        .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
                        .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
                    sr.startListening(intent)
                    cont.invokeOnCancellation { runCatching { sr.cancel() } }
                }
            } ?: emptyList()
        } finally {
            runCatching { sr.destroy() }
        }
    }
}
