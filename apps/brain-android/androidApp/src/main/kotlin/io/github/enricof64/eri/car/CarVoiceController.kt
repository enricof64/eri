package io.github.enricof64.eri.car

import android.media.MediaRecorder
import android.os.BatteryManager
import android.util.Log
import androidx.car.app.CarContext
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.assist.car.CAR_TTS_USAGE
import io.github.enricof64.eri.assist.car.CarAudioFocus
import io.github.enricof64.eri.assist.car.CarMicCapture
import io.github.enricof64.eri.assist.car.hasCarMicrophone
import io.github.enricof64.eri.assist.voice.LazySileroVad
import io.github.enricof64.eri.assist.voice.MicCapture
import io.github.enricof64.eri.assist.voice.TrackPlayback
import io.github.enricof64.eri.assist.voice.VoiceController
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.car.CarFocusPolicy
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.VoiceConfig
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.DeviceAction
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * P6: la sessione voce comune ([AssistVoiceSession]) collegata ai pezzi
 * dell'AUTO. Differenze dal telefono ([VoiceController]):
 * - microfono: CarAudioRecord (livello API dell'auto ≥ 5), altrimenti quello del
 *   telefono come ripiego, con sorgente VOICE_RECOGNITION;
 * - NIENTE modalità comunicazione (CommunicationRoute): l'eco la toglie l'auto;
 * - voce di ERI come guida vocale ([CAR_TTS_USAGE]) con focus audio transitorio;
 * - `hello.mode = car` e `context.mode = "car"`;
 * - Device Agent dell'auto ([carDeviceAgent]): navigazione e chiamate sullo schermo dell'auto.
 */
class CarVoiceController(private val carContext: CarContext) {
    private val app = carContext.applicationContext.container

    @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))
    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    val usesCarMic: Boolean = carContext.hasCarMicrophone()
    private val playback = TrackPlayback(usage = CAR_TTS_USAGE)
    private val focus = CarAudioFocus(carContext)
    @Volatile private var micOpen = false
    @Volatile private var lastPhase = VoicePhase.IDLE
    val agent = carDeviceAgent(carContext, app.deviceAgent)

    val session = AssistVoiceSession(
        scope = scope,
        connect = { hello -> app.repository.assistSocket().connect(hello) },
        hello = ClientMessage.Hello(
            deviceId = VoiceController.deviceId(carContext),
            appVersion = BuildConfig.VERSION_NAME,
            mode = AssistMode.CAR,
            // stesso elenco, stesso ordine del telefono: il prompt resta in cache
            deviceTools = agent.specs(),
            tts = true,
        ),
        capture = if (usesCarMic) CarMicCapture(carContext) else MicCapture(carContext, MediaRecorder.AudioSource.VOICE_RECOGNITION),
        vad = LazySileroVad(carContext.applicationContext),
        playback = playback,
        agent = agent,
        config = VoiceConfig(),
        onMicActive = { active ->
            micOpen = active
            uiScope.launch { focus.set(CarFocusPolicy.need(lastPhase, micOpen)) }
        },
        log = { Log.i(CAR_TAG, it) },
        contextProvider = { currentContext() },
        contextEveryTurn = true,
    )

    init {
        Log.i(CAR_TAG, "auto: API host ${carContext.carAppApiLevel}, microfono ${if (usesCarMic) "dell'auto" else "del telefono (ripiego)"}")
        if (!carContext.hasMicPermission()) session.setMicAvailable(false)
        // Focus anche quando ERI parla senza microfono (azione rapida scritta).
        uiScope.launch {
            session.state.collect { s -> lastPhase = s.phase; focus.set(CarFocusPolicy.need(s.phase, micOpen)) }
        }
    }

    fun refreshPermission() = session.setMicAvailable(carContext.hasMicPermission())

    /** Tasto «Parla con ERI»: ascolta / chiudi la frase / interrompi, secondo la fase. */
    fun talk() = session.toggleMic()

    /** Apre il WebSocket subito (prewarm del server), senza ascoltare. */
    fun warmUp() = session.start(listenNow = false)

    fun sendText(text: String) = session.sendText(text)

    /**
     * Esegue subito uno strumento del telefono (azioni rapide «Portami a casa»,
     * «Musica»), senza passare dal modello: niente rete, niente attesa.
     */
    fun runLocal(name: String, args: kotlinx.serialization.json.JsonObject, onResult: (Boolean, String?) -> Unit) {
        scope.launch {
            val r = agent.execute(DeviceAction(id = "car-${System.currentTimeMillis()}", name = name, args = args))
            uiScope.launch { onResult(r.ok, r.error) }
        }
    }

    fun close() {
        focus.release()
        session.close { scope.cancel() }
        uiScope.cancel()
    }

    private fun currentContext(): ClientMessage.Context {
        val bm = carContext.getSystemService(BatteryManager::class.java)
        return ClientMessage.Context(
            battery = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)?.takeIf { it in 0..100 },
            localTime = OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
            timezone = ZoneId.systemDefault().id,
            mode = "car",
        )
    }
}
