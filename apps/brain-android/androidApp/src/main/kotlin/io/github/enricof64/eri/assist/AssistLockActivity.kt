// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.shared.profile.assistantSentenceName
import androidx.compose.ui.res.stringResource
import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.res.Configuration
import android.media.MediaRecorder
import android.os.Bundle
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.core.content.ContextCompat
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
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
import androidx.activity.enableEdgeToEdge
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.util.lerp
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.reducedMotion
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.theme.Motion
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.TimeOfDay
import kotlin.math.roundToInt
import kotlin.math.sin
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import io.github.enricof64.eri.approvals.ApprovalsCore
import io.github.enricof64.eri.assist.voice.LazySileroVad
import io.github.enricof64.eri.assist.voice.MicCapture
import io.github.enricof64.eri.assist.voice.TrackPlayback
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.KeyguardAssist
import io.github.enricof64.eri.shared.assist.LockedTurn
import io.github.enricof64.eri.shared.assist.voice.EndpointEvent
import io.github.enricof64.eri.shared.assist.voice.Endpointer
import io.github.enricof64.eri.shared.assist.voice.offline.LocalSpeaker
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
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
    /** A lookup is running (transcribing, weather, server): the orb thinks. */
    private var busy by mutableStateOf(false)
    /** Unlock done: the panel is animating into the classic pill before the full Assist takes over. */
    private var leaving by mutableStateOf(false)
    @Volatile private var micLevel = 0f
    private var pendingQuestion: String? = null
    private var contentShown = false
    private var handOverDone = false
    private var typed by mutableStateOf("")
    private var listenJob: Job? = null
    /** The app's own voice chain (downloaded voice first, system voice last), not a private engine of this panel. */
    private var speaker: LocalSpeaker? = null
    private var speakJob: Job? = null
    /** The answer is being spoken (drives the orb's breathing). */
    private var speaking by mutableStateOf(false)
    private var unlockAsked = false
    private var handedOver = false
    /** The last spoken question came from the owner's voice (SPEC §850.5); typed text never does. */
    private var ownerVoice = false
    /** The last question was answered here by the server (so unlocking must not ask it again). */
    private var answeredHere = false

    private val userPresent = object : BroadcastReceiver() {
        override fun onReceive(c: Context?, i: Intent?) {
            if (i?.action == Intent.ACTION_USER_PRESENT) handOver("telefono sbloccato", heard.ifBlank { null }?.takeIf { answer.isEmpty() || unlockNeeded() }) // i18n-ok: diagnostic log text, not shown to the user
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        log("aperto (da=${intent.getStringExtra(EXTRA_SOURCE)}) display=${displayId()} bloccato=${locked()}")
        if (!locked()) {
            // Arrivati qui a telefono già sbloccato: niente pannello ridotto, l'Assist vero.
            handOver("telefono già sbloccato", null) // i18n-ok: diagnostic log text, not shown to the user
            return
        }
        ContextCompat.registerReceiver(this, userPresent, IntentFilter(Intent.ACTION_USER_PRESENT), ContextCompat.RECEIVER_NOT_EXPORTED)
        speaker = LocalSpeaker(container.offlineVoice.ttsChain, TrackPlayback(), log = { log(it) })
        // load the voice now, so the first answer does not wait for the model
        lifecycleScope.launch(Dispatchers.Default) { runCatching { container.offlineVoice.piper.warmUp(container.offlineVoice.voiceLang()) } }
        status = if (canListen()) getString(io.github.enricof64.eri.R.string.lock_listening) else getString(io.github.enricof64.eri.R.string.lock_type_question)
        contentShown = true
        setContent { BrainTheme { Panel() } }
        if (canListen()) listen()
        // ACTION_USER_PRESENT non arriva sempre (sblocco senza credenziale, dismiss
        // dal sistema): si controlla anche il blocco mentre il pannello è in primo piano.
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.RESUMED) {
                while (true) {
                    delay(700)
                    if (!locked()) handOver("blocco sparito", heard.ifBlank { null }?.takeIf { answer.isEmpty() || unlockNeeded() }) // i18n-ok: diagnostic log text, not shown to the user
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
        log("configurazione cambiata: display=${displayId()} ${newConfig.screenWidthDp}x${newConfig.screenHeightDp}dp") // i18n-ok: diagnostic log text, not shown to the user
    }

    override fun onDestroy() {
        listenJob?.cancel()
        runCatching { unregisterReceiver(userPresent) }
        speakJob?.cancel()
        speaker?.release()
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
                .onFailure { log("ascolto fallito: ${it.message}") } // i18n-ok: diagnostic log text, not shown to the user
                .getOrNull()
            listening = false
            busy = false
            micLevel = 0f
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
                    micLevel = maxOf(LockPanelModel.level(f), micLevel * 0.8f)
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
        micLevel = 0f
        busy = true
        status = getString(io.github.enricof64.eri.R.string.lock_transcribing)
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
        log("domanda col telefono bloccato: tipo=${turn::class.simpleName}${(turn as? LockedTurn.NeedsUnlock)?.let { " (${it.why})" } ?: ""}") // i18n-ok: diagnostic log text, not shown to the user
        lifecycleScope.launch {
            when (turn) {
                LockedTurn.Empty -> status = getString(io.github.enricof64.eri.R.string.lock_not_understood)
                is LockedTurn.Chat -> reply(KeyguardAssist.chatAnswer(turn.kind, turn.lang), turn.lang)
                is LockedTurn.Time -> LocalDateTime.now().let { reply(KeyguardAssist.timeAnswer(it.hour, it.minute, turn.lang), turn.lang) }
                is LockedTurn.Date -> LocalDateTime.now().let {
                    reply(KeyguardAssist.dateAnswer(it.dayOfWeek.value, it.dayOfMonth, it.monthValue, turn.lang), turn.lang)
                }
                is LockedTurn.Weather -> {
                    busy = true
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
                    // A general question needs no proof of who is asking: the server answers it with no personal data at all.
                    if (LockedRouting.canAskGeneral(turn, text) && askGeneralFromLockScreen(text, turn.lang)) return@launch
                    reply(KeyguardAssist.unlockPrompt(turn.lang, turn.why), turn.lang)
                    askUnlock(text)
                }
            }
        }
    }

    /** True when the server answered here. False = could not or must not: the caller asks to unlock. */
    private suspend fun askFromLockScreen(question: String, categories: List<String>, lang: String): Boolean {
        busy = true
        status = getString(io.github.enricof64.eri.R.string.lock_asking, container.profiles.assistantSentenceName())
        val r = withTimeoutOrNull(25_000) {
            runCatching { withContext(Dispatchers.IO) { ApprovalsCore.api(this@AssistLockActivity, container.profiles.state.value.active?.id)?.lockedAsk(question, categories) } }
                .onFailure { log("lock-screen ask failed: ${it.message}") }.getOrNull() // i18n-ok: log line
        }
        if (r == null || r.needsUnlock || r.answer.isBlank()) {
            log("lock-screen ask: unlock needed (server replied=${r != null})") // i18n-ok: log line
            status = ""
            busy = false
            return false
        }
        log("answered from the lock screen (voice recognised, categories=$categories)") // i18n-ok: log line
        answeredHere = true
        reply(r.answer, lang)
        status = getString(io.github.enricof64.eri.R.string.lock_answered_here)
        return true
    }

    /** True when the server answered a general question here. False = could not: the caller asks to unlock. */
    private suspend fun askGeneralFromLockScreen(question: String, lang: String): Boolean {
        busy = true
        status = getString(io.github.enricof64.eri.R.string.lock_asking, container.profiles.assistantSentenceName())
        val r = withTimeoutOrNull(25_000) {
            runCatching { withContext(Dispatchers.IO) { ApprovalsCore.api(this@AssistLockActivity, container.profiles.state.value.active?.id)?.lockedGeneral(question) } }
                .onFailure { log("lock-screen general ask failed: ${it.message}") }.getOrNull() // i18n-ok: log line
        }
        if (r == null || r.needsUnlock || r.answer.isBlank()) {
            log("lock-screen general ask: unlock needed (server replied=${r != null})") // i18n-ok: log line
            status = ""
            busy = false
            return false
        }
        answeredHere = true
        reply(r.answer, lang)
        return true
    }

    private fun reply(text: String, lang: String) {
        answer = text
        status = ""
        busy = false
        val sp = speaker ?: return
        val vl = VoiceLang.fromCode(lang) ?: container.offlineVoice.voiceLang()
        speakJob?.cancel()
        speakJob = lifecycleScope.launch(Dispatchers.Default) {
            try {
                speaking = true
                sp.say(text, vl)
            } finally {
                speaking = false
            }
        }
    }

    private fun stopSpeaking() {
        speakJob?.cancel()
        speaker?.stop()
        speaking = false
    }

    /** Lo sblocco (biometria/PIN): riuscito → l'Assist completo riprende la domanda. */
    private fun askUnlock(question: String?) {
        if (unlockAsked) return
        val km = getSystemService(KeyguardManager::class.java)
        if (km == null || !km.isKeyguardLocked) {
            handOver("già sbloccato", question) // i18n-ok: diagnostic log text, not shown to the user
            return
        }
        unlockAsked = true
        log("chiedo lo sblocco (domanda in sospeso=${question != null})") // i18n-ok: diagnostic log text, not shown to the user
        km.requestDismissKeyguard(
            this,
            object : KeyguardManager.KeyguardDismissCallback() {
                override fun onDismissSucceeded() {
                    unlockAsked = false
                    handOver("sblocco riuscito", question) // i18n-ok: diagnostic log text, not shown to the user
                }

                override fun onDismissCancelled() {
                    unlockAsked = false
                    log("sblocco annullato dall'utente: resto sopra il blocco") // i18n-ok: diagnostic log text, not shown to the user
                    status = getString(io.github.enricof64.eri.R.string.lock_unlock_cancelled)
                }

                override fun onDismissError() {
                    unlockAsked = false
                    log("sblocco: errore del sistema") // i18n-ok: diagnostic log text, not shown to the user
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
        stopSpeaking()
        busy = false
        log("$why: passo all'Assist completo (domanda=${question != null})") // i18n-ok: diagnostic log text, not shown to the user
        pendingQuestion = question
        if (!contentShown) { completeHandOver(); return }
        // The orb and the card glide into the classic pill (SPEC §850.5); the Panel calls completeHandOver() when done.
        leaving = true
        // Safety net: a screen that is off or a missed frame never blocks the hand-over.
        lifecycleScope.launch { delay(HANDOVER_MAX_MS); completeHandOver() }
    }

    /** The full Assist (session) takes over with the same question; the panel goes away without a window animation of its own. */
    private fun completeHandOver() {
        if (handOverDone) return
        handOverDone = true
        BrainVoiceInteractionService.reopen(pendingQuestion)
        finish()
        @Suppress("DEPRECATION") overridePendingTransition(0, 0)
    }

    private fun log(msg: String) = Log.i(TAG, "pannello blocco: $msg")

    // ── UI ──────────────────────────────────────────────────────────────────

    @androidx.compose.runtime.Composable
    private fun Panel() {
        val c = BrainTheme.colors
        val density = LocalDensity.current
        val phase = LockPanelModel.phase(listening, busy, heard, answer, unlockNeeded())
        val reduced = remember { reducedMotion() }
        val progress = remember { Animatable(0f) }
        // Hand-over (SPEC §850.5): the orb travels to where the classic pill draws its own, the card cross-fades into the pill panel.
        LaunchedEffect(leaving) {
            if (leaving) {
                progress.animateTo(1f, tween(if (reduced) 220 else 420, easing = Motion.Emphasized))
                completeHandOver()
            }
        }
        val p = progress.value
        val travel = LockPanelModel.travel(p, reduced)
        val visuals = rememberVoiceVisuals(
            mode = LockPanelModel.orbMode(phase),
            inputLevel = { micLevel },
            // a gentle breathing while the answer is spoken
            outputLevel = { if (speaking) 0.22f + 0.1f * sin(System.nanoTime() / 1.2e8f) else 0f },
            haptics = false,
        )
        val orbStyle = OrbStyle.Voice.copy(bias = remember { TimeOfDay.now().bias })
        var root by remember { mutableStateOf(IntSize.Zero) }
        var orbCenter by remember { mutableStateOf(Offset.Zero) }
        val navBottom = WindowInsets.navigationBars.getBottom(density)
        val orbDp = with(density) { (root.height.toDp() * 0.2f).coerceIn(96.dp, 176.dp) }
        val orbPx = with(density) { orbDp.toPx() }
        val pillOrbDp = 46.dp
        val pillW = minOf(with(density) { root.width.toDp() } - Space.md * 2, 640.dp)
        val target = with(density) {
            Offset(
                x = ((root.width.toDp() - pillW) / 2 + Space.md + 23.dp).toPx(),
                y = root.height - navBottom - (Space.md + 34.dp).toPx(),
            )
        }
        val orbDesc = stringResource(io.github.enricof64.eri.R.string.lock_orb_desc, assistantLabel())
        val answerDesc = stringResource(io.github.enricof64.eri.R.string.lock_answer_desc, assistantLabel())

        Box(Modifier.fillMaxSize().background(c.bg).onSizeChanged { root = it }) {
            // the pill panel the card turns into (same geometry as AssistOverlayPanel's Pill)
            Box(
                Modifier.align(Alignment.BottomCenter)
                    .padding(bottom = with(density) { navBottom.toDp() })
                    .padding(Space.md).widthIn(max = 640.dp).fillMaxWidth().height(68.dp)
                    .alpha(p)
                    .background(c.s2, RoundedCornerShape(34.dp))
                    .border(1.dp, c.line2, RoundedCornerShape(34.dp)),
            )
            Column(
                Modifier.fillMaxSize().alpha(1f - (p * 1.6f).coerceAtMost(1f))
                    .windowInsetsPadding(WindowInsets.systemBars).padding(horizontal = 20.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Spacer(Modifier.height(16.dp))
                // place of the orb; the orb itself is drawn on top so it can travel
                Box(
                    Modifier.size(orbDp).onGloballyPositioned {
                        if (!leaving) {
                            val r = it.positionInRoot()
                            orbCenter = Offset(r.x + it.size.width / 2f, r.y + it.size.height / 2f)
                        }
                    },
                )
                Column(
                    Modifier.weight(1f).widthIn(max = 560.dp).fillMaxWidth().verticalScroll(rememberScrollState()).padding(top = 20.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    if (heard.isNotEmpty()) {
                        Text(
                            "«$heard»", style = MaterialTheme.typography.headlineSmall, color = c.t1, textAlign = TextAlign.Center,
                            modifier = Modifier.fillMaxWidth().testTag("lock_heard"),
                        )
                    }
                    if (status.isNotEmpty()) {
                        Spacer(Modifier.height(8.dp))
                        Text(
                            status,
                            style = if (heard.isEmpty()) MaterialTheme.typography.titleLarge else MaterialTheme.typography.bodyLarge,
                            color = if (heard.isEmpty()) c.t2 else BrainTheme.colors.amber, textAlign = TextAlign.Center,
                            modifier = Modifier.fillMaxWidth().testTag("lock_status").semantics { liveRegion = LiveRegionMode.Polite },
                        )
                    }
                    if (answer.isNotEmpty()) {
                        Spacer(Modifier.height(16.dp))
                        Column(
                            Modifier.fillMaxWidth().background(c.s2, RoundedCornerShape(Radii.sheet)).padding(horizontal = 20.dp, vertical = 18.dp)
                                .semantics(mergeDescendants = true) { contentDescription = "$answerDesc: $answer"; liveRegion = LiveRegionMode.Polite },
                        ) {
                            Text(answer, style = MaterialTheme.typography.headlineSmall, color = c.t1, modifier = Modifier.testTag("lock_answer"))
                        }
                    }
                    if (phase == LockPhase.IDLE) {
                        Spacer(Modifier.height(20.dp))
                        val lang = remember { LockChip.langOf(Locale.getDefault().language) }
                        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            for (chip in LockChip.entries) {
                                AssistChip(
                                    onClick = { askChip(chip.query(lang)) },
                                    label = { Text(stringResource(chip.label())) },
                                    modifier = Modifier.testTag("lock_chip_${chip.name.lowercase()}"),
                                )
                            }
                        }
                    }
                }
                Column(
                    Modifier.widthIn(max = 560.dp).fillMaxWidth().imePadding().padding(top = 12.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    val unlockQuestion = { askUnlock(heard.ifBlank { null }?.takeIf { answer.isEmpty() || unlockNeeded() }) }
                    if (phase == LockPhase.NEEDS_UNLOCK) {
                        Button(onClick = unlockQuestion, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).testTag("lock_unlock")) {
                            Text(stringResource(io.github.enricof64.eri.R.string.lock_unlock_ask, assistantLabel()), style = MaterialTheme.typography.titleMedium)
                        }
                    } else {
                        TextButton(onClick = unlockQuestion, modifier = Modifier.testTag("lock_unlock")) {
                            Text(stringResource(io.github.enricof64.eri.R.string.lock_unlock_ask, assistantLabel()))
                        }
                    }
                    Spacer(Modifier.height(8.dp))
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        if (canListen()) {
                            IconButton(
                                onClick = { toggleListening() },
                                modifier = Modifier.testTag("lock_mic"),
                            ) {
                                Icon(
                                    if (listening) Icons.Rounded.Stop else Icons.Rounded.Mic,
                                    stringResource(if (listening) io.github.enricof64.eri.R.string.lock_mic_stop else io.github.enricof64.eri.R.string.lock_mic),
                                    tint = if (listening) c.t1 else c.t2,
                                )
                            }
                        }
                        OutlinedTextField(
                            value = typed,
                            onValueChange = { typed = it },
                            modifier = Modifier.weight(1f).testTag("lock_input"),
                            placeholder = { Text(stringResource(io.github.enricof64.eri.R.string.lock_input_hint)) },
                            singleLine = true,
                            shape = CircleShape,
                            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                            keyboardActions = KeyboardActions(onSend = { sendTyped() }),
                        )
                        IconButton(onClick = { sendTyped() }, enabled = typed.isNotBlank(), modifier = Modifier.testTag("lock_send")) {
                            Icon(Icons.AutoMirrored.Rounded.Send, stringResource(io.github.enricof64.eri.R.string.lock_send))
                        }
                    }
                    TextButton(onClick = { log("chiuso dall'utente"); finish() }, modifier = Modifier.testTag("lock_close")) { // i18n-ok: diagnostic log text, not shown to the user
                        Text(stringResource(io.github.enricof64.eri.R.string.lock_close), color = c.t2)
                    }
                }
            }
            // the orb: lock-screen place and size → the pill's orb (scale + move), drawn above both layers
            if (orbCenter != Offset.Zero) {
                val scale = lerp(1f, with(density) { pillOrbDp.toPx() } / orbPx, travel)
                Box(
                    Modifier.size(orbDp)
                        .offset { IntOffset((orbCenter.x - orbPx / 2).roundToInt(), (orbCenter.y - orbPx / 2).roundToInt()) }
                        .graphicsLayer {
                            translationX = (target.x - orbCenter.x) * travel
                            translationY = (target.y - orbCenter.y) * travel
                            scaleX = scale
                            scaleY = scale
                        }
                        .semantics { contentDescription = orbDesc },
                ) { VoiceOrb(visuals, size = orbDp, style = orbStyle) }
            }
        }
    }

    private fun LockChip.label(): Int = when (this) {
        LockChip.TIME -> io.github.enricof64.eri.R.string.lock_chip_time
        LockChip.DATE -> io.github.enricof64.eri.R.string.lock_chip_date
        LockChip.WEATHER -> io.github.enricof64.eri.R.string.lock_chip_weather
        LockChip.TIMER -> io.github.enricof64.eri.R.string.lock_chip_timer
        LockChip.ALARM -> io.github.enricof64.eri.R.string.lock_chip_alarm
    }

    private fun toggleListening() {
        if (listening) {
            listenJob?.cancel()
            listening = false
            busy = false
            micLevel = 0f
            status = ""
        } else listen()
    }

    private fun askChip(q: String) {
        listenJob?.cancel()
        listening = false
        micLevel = 0f
        ask(q)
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
        /** The hand-over animation lasts ~420 ms; this is only the cap if it never runs. */
        private const val HANDOVER_MAX_MS = 1_200L

        fun intent(context: Context, source: String): Intent =
            Intent(context, AssistLockActivity::class.java)
                .putExtra(EXTRA_SOURCE, source)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
    }
}
