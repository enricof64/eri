// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist

import androidx.compose.ui.res.stringResource
import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.res.Configuration
import android.media.MediaRecorder
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.core.content.ContextCompat
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import io.github.enricof64.eri.approvals.ApprovalsCore
import io.github.enricof64.eri.assist.voice.LazySileroVad
import io.github.enricof64.eri.assist.voice.MicCapture
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.KeyguardAssist
import io.github.enricof64.eri.shared.assist.LockedTurn
import io.github.enricof64.eri.shared.assist.voice.EndpointEvent
import io.github.enricof64.eri.shared.assist.voice.Endpointer
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import io.github.enricof64.eri.shared.assist.voice.speaker.LockedRoute
import io.github.enricof64.eri.shared.assist.voice.speaker.LockedRouting
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.time.LocalDateTime
import java.util.Locale
import java.util.UUID

/**
 * L'Assist SOPRA la schermata di blocco (telefono di prova, 07/10). La finestra di una
 * VoiceInteractionSession non si disegna sopra il blocco, quindi col telefono
 * bloccato risponde questa attività (showWhenLocked + turnScreenOn, opaca):
 *
 * - ascolta (STT offline sul telefono, se il pacchetto è installato) o legge
 *   quello che si scrive;
 * - risponde da sola solo a ciò che non dice nulla del proprietario e non agisce sul
 *   telefono ([KeyguardAssist]): ora, data, meteo senza luogo, timer, sveglia;
 * - per tutto il resto chiede lo sblocco ([KeyguardManager.requestDismissKeyguard])
 *   e, a sblocco riuscito, riapre l'Assist con la stessa domanda: il turno continua.
 *
 * Se il telefono si sblocca per conto suo (impronta sul tasto laterale)
 * si passa subito all'Assist completo. Sostituisce AssistUnlockActivity (PR #50),
 * che chiedeva lo sblocco prima di ascoltare.
 */
class AssistLockActivity : ComponentActivity() {

    private var status by mutableStateOf("")
    private var heard by mutableStateOf("")
    private var answer by mutableStateOf("")
    private var listening by mutableStateOf(false)
    private var typed by mutableStateOf("")
    private var listenJob: Job? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var unlockAsked = false
    private var handedOver = false
    /** The last spoken question came from the owner's voice (SPEC §850.5); typed text never does. */
    private var ownerVoice = false
    /** The last question was answered here by the server (so unlocking must not ask it again). */
    private var answeredHere = false

    private val userPresent = object : BroadcastReceiver() {
        override fun onReceive(c: Context?, i: Intent?) {
            if (i?.action == Intent.ACTION_USER_PRESENT) handOver("telefono sbloccato", heard.ifBlank { null }?.takeIf { answer.isEmpty() || unlockNeeded() })
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        log("aperto (da=${intent.getStringExtra(EXTRA_SOURCE)}) display=${displayId()} bloccato=${locked()}")
        if (!locked()) {
            // Arrivati qui a telefono già sbloccato: niente pannello ridotto, l'Assist vero.
            handOver("telefono già sbloccato", null)
            return
        }
        ContextCompat.registerReceiver(this, userPresent, IntentFilter(Intent.ACTION_USER_PRESENT), ContextCompat.RECEIVER_NOT_EXPORTED)
        tts = TextToSpeech(applicationContext) { ttsReady = it == TextToSpeech.SUCCESS }
        status = if (canListen()) getString(io.github.enricof64.eri.R.string.lock_listening) else getString(io.github.enricof64.eri.R.string.lock_type_question)
        setContent { BrainTheme { Panel() } }
        if (canListen()) listen()
        // ACTION_USER_PRESENT non arriva sempre (sblocco senza credenziale, dismiss
        // dal sistema): si controlla anche il blocco mentre il pannello è in primo piano.
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.RESUMED) {
                while (true) {
                    delay(700)
                    if (!locked()) handOver("blocco sparito", heard.ifBlank { null }?.takeIf { answer.isEmpty() || unlockNeeded() })
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        log("riaperto (da=${intent.getStringExtra(EXTRA_SOURCE)}) display=${displayId()}")
        if (!listening && canListen()) listen()
    }

    // Pieghevoli: chiudere/aprire passa dallo schermo interno a quello esterno senza ricreare l'attività.
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        log("configurazione cambiata: display=${displayId()} ${newConfig.screenWidthDp}x${newConfig.screenHeightDp}dp")
    }

    override fun onDestroy() {
        listenJob?.cancel()
        runCatching { unregisterReceiver(userPresent) }
        tts?.shutdown()
        super.onDestroy()
    }

    @Suppress("DEPRECATION")
    private fun displayId(): Int? = runCatching { display?.displayId }.getOrNull() ?: runCatching { windowManager.defaultDisplay.displayId }.getOrNull()

    private fun locked(): Boolean {
        val km = getSystemService(KeyguardManager::class.java) ?: return false
        return km.isKeyguardLocked
    }

    private fun canListen(): Boolean = hasMicPermission() && runCatching { container.offlineVoice.stt.isAvailable() }.getOrDefault(false)

    // ── Voce ────────────────────────────────────────────────────────────────

    private fun listen() {
        listenJob?.cancel()
        listenJob = lifecycleScope.launch {
            listening = true
            status = getString(io.github.enricof64.eri.R.string.lock_listening)
            val text = runCatching { captureAndTranscribe() }
                .onFailure { log("ascolto fallito: ${it.message}") }
                .getOrNull()
            listening = false
            if (text.isNullOrBlank()) {
                status = getString(io.github.enricof64.eri.R.string.lock_heard_nothing)
            } else {
                ask(text, spoken = true)
            }
        }
    }

    private suspend fun captureAndTranscribe(): String? {
        val ep = Endpointer().also { it.arm(6_000) }
        val vad = LazySileroVad(this)
        val pre = ArrayDeque<ShortArray>()
        val speech = ArrayList<ShortArray>()
        var started = false
        try {
            withTimeoutOrNull(25_000) {
                MicCapture(this@AssistLockActivity, MediaRecorder.AudioSource.VOICE_RECOGNITION).frames().first { f ->
                    val ev = ep.onFrame(vad.isSpeech(f))
                    if (started) speech.add(f) else {
                        pre.addLast(f)
                        if (pre.size > ep.config.preRollFrames) pre.removeFirst()
                    }
                    when (ev) {
                        EndpointEvent.SPEECH_START -> { started = true; speech.addAll(pre); false }
                        EndpointEvent.SPEECH_END, EndpointEvent.MAX_LENGTH, EndpointEvent.NO_SPEECH_TIMEOUT -> true
                        EndpointEvent.NONE -> false
                    }
                }
            }
        } finally {
            vad.close()
        }
        if (!started || speech.isEmpty()) return null
        status = "Trascrivo…"
        val pcm = ShortArray(speech.sumOf { it.size }).also { out ->
            var o = 0
            for (f in speech) { f.copyInto(out, o); o += f.size }
        }
        val ov = container.offlineVoice
        val sv = container.speakerVoice
        // Only when the person turned «Da bloccato» on: the voice check runs next to the transcription, so it adds no wait.
        val check = sv.lockedPolicy().enabled
        return coroutineScope {
            val owner = if (check) async(Dispatchers.Default) { runCatching { sv.verifyClipIsOwner(pcm) }.getOrDefault(false) } else null
            val text = withContext(Dispatchers.Default) { ov.stt.transcribe(pcm, 16_000, ov.voiceLang()).text }
            ownerVoice = owner?.await() == true
            text
        }
    }

    // ── Turno ───────────────────────────────────────────────────────────────

    private fun ask(text: String, spoken: Boolean = false) {
        heard = text
        answer = ""
        answeredHere = false
        if (!spoken) ownerVoice = false
        val turn = KeyguardAssist.classify(text)
        log("domanda col telefono bloccato: tipo=${turn::class.simpleName}${(turn as? LockedTurn.NeedsUnlock)?.let { " (${it.why})" } ?: ""}")
        lifecycleScope.launch {
            when (turn) {
                LockedTurn.Empty -> status = getString(io.github.enricof64.eri.R.string.lock_not_understood)
                is LockedTurn.Time -> LocalDateTime.now().let { reply(KeyguardAssist.timeAnswer(it.hour, it.minute, turn.lang), turn.lang) }
                is LockedTurn.Date -> LocalDateTime.now().let {
                    reply(KeyguardAssist.dateAnswer(it.dayOfWeek.value, it.dayOfMonth, it.monthValue, turn.lang), turn.lang)
                }
                is LockedTurn.Weather -> {
                    status = getString(io.github.enricof64.eri.R.string.lock_weather)
                    val w = withTimeoutOrNull(6_000) {
                        runCatching { withContext(Dispatchers.IO) { ApprovalsCore.api(this@AssistLockActivity, null)?.weather() } }.getOrNull()
                    }
                    val today = w?.daily?.firstOrNull()
                    reply(
                        if (w == null) KeyguardAssist.unavailable(turn.lang)
                        else KeyguardAssist.weatherAnswer(w.current.text, w.current.temp, today?.min, today?.max, turn.lang),
                        turn.lang,
                    )
                }
                is LockedTurn.Device -> {
                    val m = turn.match
                    val r = container.deviceAgent.execute(
                        DeviceAction(id = UUID.randomUUID().toString(), name = m.tool, args = m.args),
                        source = "local:keyguard",
                    )
                    reply(if (r.ok) m.say else (r.error ?: getString(io.github.enricof64.eri.R.string.lock_failed)), m.lang)
                }
                is LockedTurn.NeedsUnlock -> {
                    // SPEC §850.5: a recognised owner, the setting on, an open question: the server answers from a closed read-only toolset.
                    // Anything else (and any doubt, failure or timeout) is the usual unlock prompt.
                    val route = LockedRouting.route(container.speakerVoice.lockedPolicy(), turn, ownerVoice, text)
                    if (route is LockedRoute.AskServer && askFromLockScreen(text, route.categories, turn.lang)) return@launch
                    reply(KeyguardAssist.unlockPrompt(turn.lang), turn.lang)
                    askUnlock(text)
                }
            }
        }
    }

    /** True when the server answered here. False = could not or must not: the caller asks to unlock. */
    private suspend fun askFromLockScreen(question: String, categories: List<String>, lang: String): Boolean {
        status = getString(io.github.enricof64.eri.R.string.lock_asking)
        val r = withTimeoutOrNull(25_000) {
            runCatching { withContext(Dispatchers.IO) { ApprovalsCore.api(this@AssistLockActivity, container.profiles.state.value.active?.id)?.lockedAsk(question, categories) } }
                .onFailure { log("lock-screen ask failed: ${it.message}") }.getOrNull() // i18n-ok: log line
        }
        if (r == null || r.needsUnlock || r.answer.isBlank()) {
            log("lock-screen ask: unlock needed (server replied=${r != null})") // i18n-ok: log line
            status = ""
            return false
        }
        log("answered from the lock screen (voice recognised, categories=$categories)") // i18n-ok: log line
        answeredHere = true
        reply(r.answer, lang)
        status = getString(io.github.enricof64.eri.R.string.lock_answered_here)
        return true
    }

    private fun reply(text: String, lang: String) {
        answer = text
        status = ""
        if (ttsReady) {
            tts?.language = when (lang) { "fr" -> Locale.FRANCE; "en" -> Locale.UK; else -> Locale.ITALY }
            tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "lock-${System.nanoTime()}")
        }
    }

    /** Lo sblocco (biometria/PIN): riuscito → l'Assist completo riprende la domanda. */
    private fun askUnlock(question: String?) {
        if (unlockAsked) return
        val km = getSystemService(KeyguardManager::class.java)
        if (km == null || !km.isKeyguardLocked) {
            handOver("già sbloccato", question)
            return
        }
        unlockAsked = true
        log("chiedo lo sblocco (domanda in sospeso=${question != null})")
        km.requestDismissKeyguard(
            this,
            object : KeyguardManager.KeyguardDismissCallback() {
                override fun onDismissSucceeded() {
                    unlockAsked = false
                    handOver("sblocco riuscito", question)
                }

                override fun onDismissCancelled() {
                    unlockAsked = false
                    log("sblocco annullato dall'utente: resto sopra il blocco")
                    status = getString(io.github.enricof64.eri.R.string.lock_unlock_cancelled)
                }

                override fun onDismissError() {
                    unlockAsked = false
                    log("sblocco: errore del sistema")
                    status = getString(io.github.enricof64.eri.R.string.lock_unlock_failed)
                }
            },
        )
    }

    /** Si passa all'Assist completo (sessione) con la domanda, se c'è, e si chiude il pannello. */
    private fun handOver(why: String, question: String?) {
        if (handedOver) return
        handedOver = true
        listenJob?.cancel()
        tts?.stop()
        log("$why: passo all'Assist completo (domanda=${question != null})")
        BrainVoiceInteractionService.reopen(question)
        finish()
    }

    private fun log(msg: String) = Log.i(TAG, "pannello blocco: $msg")

    // ── UI ──────────────────────────────────────────────────────────────────

    @androidx.compose.runtime.Composable
    private fun Panel() {
        Column(
            Modifier.fillMaxSize().background(BrainTheme.colors.bg).safeDrawingPadding().imePadding().padding(20.dp),
            verticalArrangement = Arrangement.Bottom,
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Column(
                Modifier.widthIn(max = 560.dp).fillMaxWidth()
                    .background(BrainTheme.colors.s2, RoundedCornerShape(28.dp)).padding(20.dp),
            ) {
                Text(stringResource(io.github.enricof64.eri.R.string.lock_title), style = MaterialTheme.typography.labelLarge, color = BrainTheme.colors.t2)
                Spacer(Modifier.height(12.dp))
                if (heard.isNotEmpty()) Text("«$heard»", color = BrainTheme.colors.t2, modifier = Modifier.testTag("lock_heard"))
                if (answer.isNotEmpty()) {
                    Spacer(Modifier.height(8.dp))
                    Text(answer, style = MaterialTheme.typography.titleLarge, color = BrainTheme.colors.t1, modifier = Modifier.testTag("lock_answer"))
                }
                if (status.isNotEmpty()) {
                    Spacer(Modifier.height(8.dp))
                    Text(status, color = BrainColors.Amber, modifier = Modifier.testTag("lock_status"))
                }
                Spacer(Modifier.height(16.dp))
                OutlinedTextField(
                    value = typed,
                    onValueChange = { typed = it },
                    modifier = Modifier.fillMaxWidth().testTag("lock_input"),
                    placeholder = { Text("Ora, data, meteo, timer, sveglia…") },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(onSend = { sendTyped() }),
                )
                Spacer(Modifier.height(12.dp))
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (canListen()) {
                        OutlinedButton(onClick = { listen() }, enabled = !listening) { Text(if (listening) "Ascolto…" else "Parla") }
                    }
                    Button(onClick = { sendTyped() }, modifier = Modifier.testTag("lock_send")) { Text("Invia") }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    TextButton(onClick = { askUnlock(heard.ifBlank { null }?.takeIf { answer.isEmpty() || unlockNeeded() }) }, modifier = Modifier.testTag("lock_unlock")) {
                        Text("Sblocca e chiedi a ERI")
                    }
                    TextButton(onClick = { log("chiuso dall'utente"); finish() }) { Text("Chiudi") }
                }
            }
        }
    }

    private fun unlockNeeded(): Boolean = heard.isNotBlank() && !answeredHere && KeyguardAssist.classify(heard) is LockedTurn.NeedsUnlock

    private fun sendTyped() {
        val t = typed.trim()
        if (t.isEmpty()) return
        typed = ""
        listenJob?.cancel()
        listening = false
        ask(t)
    }

    companion object {
        const val TAG = BrainVoiceInteractionService.TAG
        const val EXTRA_SOURCE = "source"

        fun intent(context: Context, source: String): Intent =
            Intent(context, AssistLockActivity::class.java)
                .putExtra(EXTRA_SOURCE, source)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
    }
}
