// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice

import android.content.Context
import android.os.BatteryManager
import android.util.Log
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.assist.earcons.EarconDriver
import io.github.enricof64.eri.assist.local.SystemSpeaker
import io.github.enricof64.eri.assist.voice.speaker.RecordingCapture
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.vision.TurnImageProvider
import io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.VoiceConfig
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoiceVolumePolicy
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.io.File
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.UUID

/**
 * Collega la sessione voce comune ([AssistVoiceSession]) ai pezzi Android:
 * microfono (o il WAV di prova), Silero, AudioTrack, Device Agent, servizio in
 * primo piano. Una per apertura dell'Assist (o per conversazione nella chat).
 */
class VoiceController(
    context: Context,
    mode: AssistMode,
    private val foregroundApp: () -> String? = { null },
    /** P3: testo dello schermo già filtrato (app escluse, password, FLAG_SECURE), o null. */
    private val screenText: () -> String? = { null },
    /** P3: immagine da allegare al turno (schermo su richiesta, foto, fotocamera). */
    images: TurnImageProvider? = null,
    /** SPEC §189.30: the tool profile of the pill being shown (ERI Telefono's), or null. */
    private val pill: () -> io.github.enricof64.eri.assist.PillRequest.Active? = { null },
) {
    private val appContext = context.applicationContext
    private val app = appContext.container

    // Un solo thread per la sessione: stato, frame e messaggi senza lock (vedi AssistVoiceSession).
    @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))

    // SPEC §897: one volume for the whole voice: the answers and the cues use the same stream
    private val volume = VoiceVolumeStore.get(appContext).mode
    private val playback = TrackPlayback(usage = VoiceVolumePolicy.stream(volume).toUsage(), context = appContext, takeFocus = true)
    private val route = CommunicationRoute(appContext)

    /** Il WAV di prova (solo debug): se c'è, sostituisce il microfono. */
    val testWav: File? = if (BuildConfig.DEBUG) {
        appContext.getExternalFilesDir(null)?.let { File(it, "voice-test.wav") }?.takeIf { it.isFile }
    } else null

    /** «Registra sessione di test» (Impostazioni → Riconoscimento della mia voce): null se spento. */
    private val recorder = app.speakerVoice.newRecorder()

    private val capture: AudioCapture = (testWav?.let { WavFileCapture(it) } ?: MicCapture(appContext))
        .let { c -> recorder?.let { RecordingCapture(c, it) } ?: c }

    /** P4: voce delle risposte dei livelli 0-1 dette dalla sessione (TextToSpeech di sistema). */
    private val speaker = SystemSpeaker(appContext)

    /** P4b: server quando si può, telefono (STT/TTS locali) offline, con rete scarsa o in modalità privata. */
    private val hybrid = app.offlineVoice.connector(scope) { hello -> app.repository.assistSocket().connect(hello) }

    val session = AssistVoiceSession(
        scope = scope,
        connect = { hello ->
            // P4: un fallimento qui fa considerare il server «offline» per un minuto (router a 4 livelli).
            try {
                hybrid.connect(hello)
            } catch (e: Exception) {
                app.connectivity.markServerFailure()
                throw e
            }
        },
        hello = ClientMessage.Hello(
            deviceId = deviceId(appContext),
            appVersion = BuildConfig.VERSION_NAME,
            mode = mode,
            deviceTools = app.deviceAgent.specs(),
            tts = true,
            // SPEC §91: the pill shows what it understood while you speak (car mode does not ask)
            partials = true,
        ),
        capture = capture,
        vad = LazySileroVad(appContext),
        playback = playback,
        agent = app.deviceAgent,
        config = VoiceConfig(),
        // voice recognition: null (= nothing changes) unless the person turned it on and enrolled
        speakerGate = app.speakerVoice.gateOrNull { Log.i(TAG, it); recorder?.log(it) },
        onMicActive = { active ->
            if (active) VoiceCaptureService.start(appContext) else VoiceCaptureService.stop(appContext)
            // Modalità comunicazione solo finché il microfono è aperto (ascolto,
            // ERI che pensa o parla): a conversazione ferma l'audio del telefono
            // torna normale anche se la chat resta aperta.
            if (testWav == null && VoiceVolumePolicy.usesCommunicationMode(volume)) { if (active) route.enter() else route.exit() }
        },
        log = { Log.i(TAG, it); recorder?.log(it) },
        contextProvider = { currentContext() },
        // P3: il contesto (con lo schermo del momento) riparte a ogni turno.
        contextEveryTurn = true,
        images = images,
        // P4: livelli 0-1 sul telefono prima del server (SPEC §4.B).
        local = app.localFirst,
        speaker = speaker,
        // A drop with nothing in flight (a deploy restarting brain-assist): the session
        // retries the server alone for a while, then takes `connect` (the phone's path).
        reconnect = { hello -> hybrid.connectServer(hello) },
        // the orb's «answered on the phone» cue
        transportLocal = { hybrid.decision.value.local },
        // SPEC §82: the pill's confirmation card is answered by voice too (question
        // said by the phone's TTS, answer read by the server's speech-to-text)
        voiceConfirm = if (mode == AssistMode.OVERLAY) PillVoiceConfirm(app, speaker) else null,
    )

    /**
     * SPEC §41: voice cues of the pill only (not the in-app voice chat). Null
     * unless the active profile turned them on and they are on disk: then the
     * pill behaves exactly as without the feature.
     */
    private val earcons: EarconDriver? = if (mode == AssistMode.OVERLAY) EarconDriver.create(appContext, session) else null

    init {
        earcons?.attach(scope)
        // SPEC §26.3: an approval asked in this Assist conversation opens the
        // approval screen over the pill (unlock + Approva/Nega) instead of a push.
        scope.launch {
            session.events.collect { e ->
                if (e is VoiceEvent.ApprovalRequested && e.approval.actionable(System.currentTimeMillis())) {
                    val profileId = app.profiles.state.value.active?.id
                    runCatching {
                        appContext.startActivity(
                            io.github.enricof64.eri.approvals.ApprovalsCore.detailIntent(appContext, e.approval.id, profileId, e.approval.nonce),
                        )
                    }.onFailure { Log.w(TAG, "approval screen not opened: ${it.message}") }
                }
            }
        }
        if (testWav != null) Log.i(TAG, "GANCIO DI PROVA attivo: il microfono è sostituito da ${testWav.path}")
        else if (!appContext.hasMicPermission()) session.setMicAvailable(false)
        // P4: offline il modello locale serve subito: lo si carica mentre l'utente parla/scrive.
        if (!app.connectivity.online() || app.localModels.state.value.privateMode) app.localModels.model.prewarm()
    }

    val usingTestWav: Boolean get() = testWav != null

    /** Volume di ciò che ERI sta dicendo adesso (per il bagliore). */
    fun outputLevel(): Float = playback.level()

    /** Da chiamare quando il permesso cambia (ritorno dalla schermata del permesso). */
    fun refreshPermission() {
        session.setMicAvailable(testWav != null || appContext.hasMicPermission())
    }

    fun start(listen: Boolean = true) {
        session.start(listen)
        earcons?.opened()
    }

    fun close() {
        runCatching { earcons?.release() }
        runCatching { recorder?.finish() }
        speaker.shutdown()
        route.exit()
        session.close { scope.cancel() }
        VoiceCaptureService.stop(appContext)
    }

    private fun currentContext(): ClientMessage.Context {
        val bm = appContext.getSystemService(BatteryManager::class.java)
        return ClientMessage.Context(
            foregroundApp = foregroundApp(),
            screenText = screenText(),
            battery = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)?.takeIf { it in 0..100 },
            localTime = OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
            timezone = ZoneId.systemDefault().id,
            profile = pill()?.profile,
            subjectNumber = pill()?.number,
        )
    }

    companion object {
        const val TAG = "BrainVoice"

        /** Identificativo casuale dell'installazione: niente ANDROID_ID, non serve. */
        fun deviceId(context: Context): String {
            val prefs = context.getSharedPreferences("voice", Context.MODE_PRIVATE)
            return prefs.getString("device_id", null) ?: UUID.randomUUID().toString().also {
                prefs.edit().putString("device_id", it).apply()
            }
        }
    }
}

/**
 * SPEC §82: what the pill needs to answer «Confermi?» by voice. The question is
 * said with the phone's TTS (the server has no message to say a sentence in the
 * middle of a turn); the answer goes to the server's speech-to-text, the same
 * Whisper as the turns (`POST /v1/app/transcribe`, nothing stored). Offline or
 * on error: no words, so the buttons decide.
 */
private class PillVoiceConfirm(
    private val app: io.github.enricof64.eri.AppContainer,
    private val speaker: SystemSpeaker,
) : io.github.enricof64.eri.shared.assist.voice.VoiceConfirmPort {
    private fun lang() = java.util.Locale.getDefault().language.ifBlank { "it" }

    override suspend fun say(text: String) = speaker.speak(text, lang())

    override suspend fun transcribe(wav: ByteArray): List<String> = runCatching {
        app.repository.transcribe().transcribe(wav, lang())
    }.onFailure { Log.i(VoiceController.TAG, "conferma a voce: trascrizione non riuscita (${it::class.simpleName})") }
        .getOrNull()?.trim()?.takeIf { it.isNotEmpty() }?.let { listOf(it) }.orEmpty()
}
