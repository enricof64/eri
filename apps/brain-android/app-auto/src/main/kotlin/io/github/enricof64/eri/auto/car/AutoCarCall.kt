// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.auto.car

import android.media.AudioManager
import android.media.MediaRecorder
import android.util.Log
import androidx.car.app.CarContext
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.assist.car.CAR_TAG
import io.github.enricof64.eri.assist.car.CAR_TTS_USAGE
import io.github.enricof64.eri.assist.car.CarAudioFocus
import io.github.enricof64.eri.assist.car.CarMicCapture
import io.github.enricof64.eri.assist.car.CarVoiceConfirmer
import io.github.enricof64.eri.assist.car.hasCarMicrophone
import io.github.enricof64.eri.assist.voice.LazySileroVad
import io.github.enricof64.eri.assist.voice.MicCapture
import io.github.enricof64.eri.assist.voice.TrackPlayback
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.auto.BuildConfig
import io.github.enricof64.eri.auto.AutoContainer
import io.github.enricof64.eri.auto.R
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.shared.assist.car.CarCall
import io.github.enricof64.eri.shared.assist.car.CarCallStage
import io.github.enricof64.eri.shared.assist.car.CarCallView
import io.github.enricof64.eri.shared.assist.car.CarFocusPolicy
import io.github.enricof64.eri.shared.assist.car.PhoneCallPause
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.DeviceAction
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * SPEC §170 (ERI Auto): a spoken conversation with ERI from the car screen, the same
 * pipeline as ERI Chat's voice mode:
 * one [AssistVoiceSession] over `/v1/assist/ws` as `client: chat` in a new
 * conversation of the history (so the call is in ERI Chat afterwards, like a
 * phone voice chat). Car differences:
 * - the CAR's microphone ([CarMicCapture], CarAudioRecord, car API ≥ 5),
 *   otherwise the phone's ([MicCapture], fallback for older hosts);
 * - ERI's voice on the voice-guidance channel ([CAR_TTS_USAGE]) with the car
 *   audio focus ([CarAudioFocus]: music paused while listening, ducked while she speaks);
 * - turn-based ([CarCall.VOICE]: no barge-in, a tap interrupts);
 * - «basta» / «ciao ERI» end the call ([CarCall.isGoodbye]);
 * - `hello.mode = car`: the server knows the person is driving.
 * SPEC §172: the phone tools of the pill, car-safe ([autoCarAgent]): calls on
 * the car's hands-free (ERI pauses during the call: [PhoneCallPause]),
 * navigation on the car screen, music, volume, timers and contacts. ERI Auto has
 * NO SMS, no «leggimi i messaggi» and no calendar tools: they need permissions
 * Google Play restricts. A confirmation is asked by voice ([CarCallVoiceConfirm])
 * with «Conferma»/«Annulla» on the car screen ([pending]).
 */
class AutoCarCall(
    private val carContext: CarContext,
    private val app: AutoContainer,
    private val speaker: CarVoiceConfirmer,
) {
    @OptIn(ExperimentalCoroutinesApi::class)
    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    private val focus = CarAudioFocus(carContext)
    private val stage = MutableStateFlow(CarCallStage.OFF)
    private val voice = MutableStateFlow(VoiceState(micAvailable = carContext.hasMicPermission()))
    private val onPhone = MutableStateFlow(false)
    private var failure: String? = null

    /** What the car screen shows now. */
    val view: StateFlow<CarCallView> = combine(stage, voice, onPhone) { st, v, p -> CarCall.view(st, v, failure, p) }
        .stateIn(uiScope, SharingStarted.Eagerly, CarCall.view(CarCallStage.OFF, voice.value))

    /** A phone action waiting for «Confermi?» (a call): the session shows the buttons. */
    val pending: StateFlow<DeviceAction?> = voice.map { v -> v.pendingAction?.takeIf { v.phase == VoicePhase.CONFIRMING } }
        .stateIn(uiScope, SharingStarted.Eagerly, null)

    /** An approval asked by ERI during the call (SPEC §26): the session shows it on the car. */
    var onApproval: (ApprovalCard) -> Unit = {}

    /** A timer set in the car ended (SPEC §172): the session says it. */
    var onTimerEnd: (String?) -> Unit = {}

    /** The phone tools of the call; the timers it keeps live as long as the car session. */
    private val agent = autoCarAgent(carContext, uiScope) { label -> onTimerEnd(label) }

    // SPEC §172: ERI pauses while the phone rings or is in a call, and listens again after
    private val audio = carContext.getSystemService(AudioManager::class.java)
    private val callPause = PhoneCallPause()
    private val modeListener = AudioManager.OnModeChangedListener { mode -> uiScope.launch { onAudioMode(mode) } }
    private var modeListening = false

    private var scope: CoroutineScope? = null
    private var session: AssistVoiceSession? = null
    private var runner: Job? = null
    @Volatile private var micOpen = false
    /** SPEC §183: the text of [ask] waiting for the call to open. */
    private var firstText: String? = null

    val active: Boolean get() = stage.value == CarCallStage.STARTING || stage.value == CarCallStage.ACTIVE

    /** «Parla con ERI». */
    fun tap() {
        when (CarCall.tap(stage.value, voice.value)) {
            CarCall.Tap.START -> start()
            CarCall.Tap.TOGGLE -> session?.toggleMic()
            CarCall.Tap.ASK_MIC, CarCall.Tap.NOTHING -> Unit
        }
    }

    /** The microphone permission changed (granted on the phone). */
    fun refreshPermission() {
        val ok = carContext.hasMicPermission()
        voice.value = voice.value.copy(micAvailable = ok)
        session?.setMicAvailable(ok)
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    private fun start() {
        if (active) return
        failure = null
        stage.value = CarCallStage.STARTING
        runner = uiScope.launch {
            val cid = try {
                if (app.profiles.state.value.active == null) throw IllegalStateException(carContext.getString(R.string.car_sign_in_first))
                app.history.createConversation(ConversationCreate()).id
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(CAR_TAG, "chiamata in auto: nessuna conversazione: ${e.message}")
                failure = e.message ?: e::class.simpleName
                firstText = null
                stage.value = CarCallStage.FAILED
                return@launch
            }
            Log.i(CAR_TAG, "chiamata in auto: conversazione $cid (API host ${carContext.carAppApiLevel})")
            val s = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))
            val sess = AssistVoiceSession(
                scope = s,
                connect = { hello -> app.repository.assistSocket().connect(hello) },
                hello = ClientMessage.Hello(
                    deviceId = app.deviceId,
                    appVersion = BuildConfig.VERSION_NAME,
                    lang = Locale.getDefault().language.ifBlank { "it" },
                    mode = AssistMode.CAR,
                    tts = true,
                    client = ConversationViewModel.CHAT_CLIENT,
                    conversationId = cid,
                    // same list, same order every turn: the prompt stays cached (SPEC §172)
                    deviceTools = agent.specs(),
                ),
                capture = if (carContext.hasCarMicrophone()) {
                    CarMicCapture(carContext)
                } else {
                    MicCapture(carContext, MediaRecorder.AudioSource.VOICE_RECOGNITION)
                },
                vad = LazySileroVad(carContext.applicationContext),
                playback = TrackPlayback(usage = CAR_TTS_USAGE),
                agent = agent,
                config = CarCall.VOICE,
                onMicActive = { on ->
                    micOpen = on
                    uiScope.launch { focus.set(CarFocusPolicy.need(voice.value.phase, micOpen)) }
                },
                log = { Log.i(CAR_TAG, it) },
                contextProvider = {
                    ClientMessage.Context(
                        localTime = OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
                        timezone = ZoneId.systemDefault().id,
                        mode = "car",
                    )
                },
                // SPEC §82/§172: «Mando a Anna: …. Confermi?» said, the answer heard by the car's microphone
                voiceConfirm = CarCallVoiceConfirm(app, speaker),
            )
            scope = s
            session = sess
            if (!carContext.hasMicPermission()) sess.setMicAvailable(false)
            stage.value = CarCallStage.ACTIVE
            listenToPhoneCalls(true)
            launch {
                var lastTurn: String? = null
                sess.state.collect { v ->
                    voice.value = v
                    focus.set(CarFocusPolicy.need(v.phase, micOpen))
                    // «basta», «ciao ERI»: the call ends as soon as the words are understood
                    val id = v.turnId
                    if (id != null && id != lastTurn && v.phase != VoicePhase.HEARING && v.phase != VoicePhase.LISTENING &&
                        v.transcript.isNotBlank()
                    ) {
                        lastTurn = id
                        if (CarCall.isGoodbye(v.transcript)) {
                            Log.i(CAR_TAG, "chiamata in auto: saluto, chiudo")
                            end()
                        }
                    }
                }
            }
            launch {
                sess.events.collect { e -> if (e is VoiceEvent.ApprovalRequested) onApproval(e.approval) }
            }
            val first = firstText
            firstText = null
            sess.start(listenNow = first == null)
            if (first != null) sess.sendText(first)
        }
    }

    /**
     * SPEC §183: a quick action run on the phone right away («Portami a casa»,
     * «Musica»), without the model: no network, no wait, no call needed.
     */
    fun runLocal(name: String, args: JsonObject, onResult: (Boolean, String?) -> Unit) {
        uiScope.launch {
            val r = withContext(Dispatchers.Default) {
                agent.execute(DeviceAction(id = "car-quick-${System.currentTimeMillis()}", name = name, args = args), source = "local:car-quick")
            }
            onResult(r.ok, r.error)
        }
    }

    /**
     * SPEC §183: a request asked to ERI as a written turn of the call
     * («Leggi i messaggi»): sent at once in an open call, else the call starts
     * and the text is its first turn (no listening first).
     */
    fun ask(text: String) {
        val s = session
        if (s != null && stage.value == CarCallStage.ACTIVE) {
            s.sendText(text)
            return
        }
        firstText = text
        if (!active) start()
    }

    /** The «Conferma»/«Annulla» buttons of the car screen (the voice may answer first). */
    fun resolveConfirmation(ok: Boolean) {
        session?.resolveConfirmation(ok)
    }

    private fun listenToPhoneCalls(on: Boolean) {
        val am = audio ?: return
        if (on == modeListening) return
        modeListening = on
        if (on) {
            am.addOnModeChangedListener(ContextCompat.getMainExecutor(carContext), modeListener)
            onAudioMode(am.mode)
        } else {
            runCatching { am.removeOnModeChangedListener(modeListener) }
            callPause.reset()
            onPhone.value = false
        }
    }

    /** SPEC §172: a phone call rings or starts → ERI stops; it ends → ERI listens again. */
    private fun onAudioMode(mode: Int) {
        when (callPause.onAudioMode(PhoneCallPause.busy(mode), active)) {
            PhoneCallPause.Action.PAUSE -> {
                Log.i(CAR_TAG, "chiamata in auto: telefonata in corso, ERI in pausa")
                onPhone.value = true
                session?.interrupt()
            }
            PhoneCallPause.Action.RESUME -> {
                onPhone.value = false
                uiScope.launch {
                    // the call's own audio (the hang-up tone, the car switching back) first
                    delay(RESUME_AFTER_CALL_MS)
                    if (active && !callPause.paused && voice.value.phase == VoicePhase.IDLE) {
                        Log.i(CAR_TAG, "chiamata in auto: telefonata finita, ERI ascolta")
                        session?.toggleMic()
                    }
                }
            }
            PhoneCallPause.Action.NONE -> Unit
        }
    }

    /** «Fine», «basta», the car disconnected: microphone, voice and socket close; the chat stays in the history. */
    fun end() {
        listenToPhoneCalls(false)
        firstText = null
        runner?.cancel()
        runner = null
        val s = scope
        val sess = session
        scope = null
        session = null
        micOpen = false
        if (sess != null && s != null) sess.close { s.cancel() } else s?.cancel()
        focus.release()
        voice.value = VoiceState(micAvailable = carContext.hasMicPermission())
        stage.value = CarCallStage.OFF
    }

    fun close() {
        end()
        uiScope.cancel()
    }

    private companion object {
        const val RESUME_AFTER_CALL_MS = 1_500L
    }
}
