package io.github.enricof64.eri.chat.car

import android.util.Log
import androidx.car.app.CarContext
import io.github.enricof64.eri.assist.car.CAR_TAG
import io.github.enricof64.eri.assist.car.CAR_TTS_USAGE
import io.github.enricof64.eri.assist.car.CarAudioFocus
import io.github.enricof64.eri.assist.car.CarMicCapture
import io.github.enricof64.eri.assist.voice.LazySileroVad
import io.github.enricof64.eri.assist.voice.TrackPlayback
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.chat.BuildConfig
import io.github.enricof64.eri.chat.ChatContainer
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.shared.assist.car.CarCall
import io.github.enricof64.eri.shared.assist.car.CarCallStage
import io.github.enricof64.eri.shared.assist.car.CarCallView
import io.github.enricof64.eri.shared.assist.car.CarFocusPolicy
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.launch
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * SPEC §170: a spoken conversation with ERI from the car screen, the same
 * pipeline as ERI Chat's voice mode ([io.github.enricof64.eri.chat.voice.ChatVoiceChat]):
 * one [AssistVoiceSession] over `/v1/assist/ws` as `client: chat` in a new
 * conversation of the history (so the call is in ERI Chat afterwards, like a
 * phone voice chat). Car differences:
 * - the CAR's microphone ([CarMicCapture], CarAudioRecord, car API ≥ 5);
 * - ERI's voice on the voice-guidance channel ([CAR_TTS_USAGE]) with the car
 *   audio focus ([CarAudioFocus]: music paused while listening, ducked while she speaks);
 * - turn-based ([CarCall.VOICE]: no barge-in, a tap interrupts);
 * - «basta» / «ciao ERI» end the call ([CarCall.isGoodbye]);
 * - `hello.mode = car`: the server knows the person is driving.
 */
class ChatCarCall(private val carContext: CarContext, private val app: ChatContainer) {
    @OptIn(ExperimentalCoroutinesApi::class)
    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    private val focus = CarAudioFocus(carContext)
    private val stage = MutableStateFlow(CarCallStage.OFF)
    private val voice = MutableStateFlow(VoiceState(micAvailable = carContext.hasMicPermission()))
    private var failure: String? = null

    /** What the car screen shows now. */
    val view: StateFlow<CarCallView> = combine(stage, voice) { st, v -> CarCall.view(st, v, failure) }
        .stateIn(uiScope, SharingStarted.Eagerly, CarCall.view(CarCallStage.OFF, voice.value))

    /** An approval asked by ERI during the call (SPEC §26): the session shows it on the car. */
    var onApproval: (ApprovalCard) -> Unit = {}

    private var scope: CoroutineScope? = null
    private var session: AssistVoiceSession? = null
    private var runner: Job? = null
    @Volatile private var micOpen = false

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
                if (app.profiles.state.value.active == null) throw IllegalStateException("accedi prima a ERI Chat sul telefono")
                app.history.createConversation(ConversationCreate()).id
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(CAR_TAG, "chiamata in auto: nessuna conversazione: ${e.message}")
                failure = e.message ?: e::class.simpleName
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
                ),
                capture = CarMicCapture(carContext),
                vad = LazySileroVad(carContext.applicationContext),
                playback = TrackPlayback(usage = CAR_TTS_USAGE),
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
            )
            scope = s
            session = sess
            if (!carContext.hasMicPermission()) sess.setMicAvailable(false)
            stage.value = CarCallStage.ACTIVE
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
            sess.start(listenNow = true)
        }
    }

    /** «Fine», «basta», the car disconnected: microphone, voice and socket close; the chat stays in the history. */
    fun end() {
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
}
