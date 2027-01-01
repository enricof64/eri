// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.offline

import io.github.enricof64.eri.shared.profile.assistantName
import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.IBinder
import android.util.Log
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.MainActivity
import io.github.enricof64.eri.R
import io.github.enricof64.eri.assist.BrainVoiceInteractionService
import io.github.enricof64.eri.container

/**
 * La parola di attivazione ([WakeWordConfig]) per chiamare ERI senza toccare il telefono (SPEC §4.C).
 *
 * SPENTO di default; si accende in Profili → Voce offline, solo se il pacchetto
 * KWS è scaricato e il microfono è concesso. Finché è acceso:
 * - servizio in primo piano di tipo `microphone` con notifica FISSA («ERI ti
 *   ascolta per «<parola>»») e un tasto per spegnerlo — Android lo esige e
 *   l'utente deve vederlo;
 * - il microfono è aperto sempre (AudioRecord 16 kHz, frame da 32 ms nel KWS
 *   da 3,3 M parametri): costa batteria, quanto è DA MISURARE sul telefono di prova;
 * - sentita la parola, si chiude il microfono (l'Assist apre il suo), si apre
 *   l'Assist con `showSession` del VoiceInteractionService (serve che Second
 *   Brain sia l'assistente predefinito; altrimenti una notifica da toccare), e
 *   si riprende ad ascoltare quando nessun'altra registrazione dell'app è attiva.
 * Android 14+: un servizio `microphone` si può avviare solo con l'app in primo
 * piano: lo si accende dalle impostazioni, e dopo un riavvio va riacceso.
 */
class WakeWordService : Service() {
    @Volatile private var running = false
    private var worker: Thread? = null

    // Pocket pause (optional, off by default): the proximity listener exists only while the setting is ON.
    private val pocket = io.github.enricof64.eri.shared.assist.voice.offline.PocketDebounce()
    @Volatile private var proximityCovered = false
    @Volatile private var proximityListener: android.hardware.SensorEventListener? = null
    @Volatile private var pocketPaused = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            Log.i(TAG, "wake word stop: reason=user_toggle (Turn off button)")
            container.offlineVoice.update { it.copy(wakeWord = false) }
            WakeWordStatus.setReason(this, WakeStopReason.NONE)
            WakeWordLiveness.cancelAlert(this)
            stopSelf()
            return START_NOT_STICKY
        }
        if (intent == null) {
            // START_STICKY redelivery: the process was killed and the system is bringing the service back.
            Log.w(TAG, "wake word restarted with a null intent: the process was killed (START_STICKY redelivery)")
        }
        if (intent?.action == ACTION_REACTIVATE) {
            // An explicit tap (notification action, card button): the one way to retry after the crash guard.
            Log.i(TAG, "wake word reactivation requested by the user")
            getSharedPreferences("voce_offline", MODE_PRIVATE).edit().remove(PROBE_KEY).apply()
            WakeWordStatus.setReason(this, WakeStopReason.NONE)
        }
        // startForeground PRIMA di ogni controllo: avviato con startForegroundService,
        // un stopSelf senza startForeground fa uccidere l'app dal sistema.
        try {
            startForeground(NOTIFICATION_ID, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } catch (e: Exception) {
            Log.w(TAG, "wake word start refused by the system: ${e.javaClass.simpleName} (intent=${intent?.action ?: if (intent == null) "null" else "start"})")
            // The setting stays ON: the person is told and gets a «Reactivate» action.
            WakeWordStatus.setReason(this, WakeStopReason.START_REFUSED, e.javaClass.simpleName)
            WakeWordLiveness.postAlert(this, WakeStopReason.START_REFUSED)
            stopSelf()
            return START_NOT_STICKY
        }
        val micOk = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        if (!micOk || !container.offlineVoice.wakeWord.isAvailable()) {
            val why = if (!micOk) WakeStopReason.NO_PERMISSION else WakeStopReason.MODEL_MISSING
            Log.w(TAG, "wake word not started: reason=${why.code}")
            WakeWordStatus.setReason(this, why)
            WakeWordLiveness.postAlert(this, why)
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        if (!running) {
            running = true
            WakeWordStatus.setRunning(this, true)
            worker = Thread(::listenLoop, "brain-wake-word").also { it.isDaemon = true; it.start() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        stopProximity()
        WakeWordStatus.setRunning(this, false) // a clean stop: the persisted flag is cleared, so a later death shows as a kill
        worker?.interrupt()
        super.onDestroy()
    }

    @SuppressLint("MissingPermission") // controllato in onStartCommand
    private fun listenLoop() {
        val base = container.offlineVoice.wakeWord
        val saver = container.offlineVoice.settings.value.batterySaver
        val first: io.github.enricof64.eri.shared.assist.voice.offline.WakeWord =
            if (saver) io.github.enricof64.eri.shared.assist.voice.offline.GatedWakeWord(base) else base
        val gate = first as? io.github.enricof64.eri.shared.assist.voice.offline.GatedWakeWord
        val twoStage = if (container.offlineVoice.settings.value.twoStage) io.github.enricof64.eri.shared.assist.voice.offline.TwoStageWakeWord(first, log = { Log.i(TAG, it) }) else null
        val kws: io.github.enricof64.eri.shared.assist.voice.offline.WakeWord = twoStage ?: first
        // Battery saver also lets the scheduler park this thread on little cores; the buffer below is large enough for that.
        if (saver) runCatching { android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_BACKGROUND) }
        Log.i(TAG, "wake word listening mode: battery_saver=$saver")
        val am = getSystemService(AudioManager::class.java)
        // Un errore DENTRO onnxruntime è un abort nativo: chiude l'app e nessun
        // try/catch lo ferma (successo il 06/10 col modello «-mobile»). Con
        // START_STICKY il sistema riavvierebbe il servizio → abort → all'infinito.
        // Guardia: si segna «in prova» prima del primo decode e si toglie dopo;
        // se all'avvio il segno c'è ancora, l'ultima volta è morto lì: si spegne.
        val prefs = getSharedPreferences("voce_offline", MODE_PRIVATE)
        if (prefs.getBoolean(PROBE_KEY, false)) {
            // Used to switch the setting OFF silently. Now it stays ON: the reason is recorded, the person is
            // told, and only an explicit tap («Try again») loads the model once more.
            Log.e(TAG, "wake word paused: reason=${WakeStopReason.PROBE_GUARD.code} (the app closed while the model was loading last time)")
            prefs.edit().remove(PROBE_KEY).apply()
            WakeWordStatus.setReason(this, WakeStopReason.PROBE_GUARD)
            WakeWordLiveness.postAlert(this, WakeStopReason.PROBE_GUARD)
            running = false
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return
        }
        var probing = true
        prefs.edit().putBoolean(PROBE_KEY, true).commit()
        wakeTestWav()?.let { wav ->
            runWavTest(wav, kws)
            prefs.edit().remove(PROBE_KEY).apply()
            probing = false
        }
        while (running) {
            if (shouldPause(am, ownSession = -1)) { pauseWhileBusy(am); continue }
            val rate = 16_000
            val frame = ShortArray(512)
            // One blocking read fills BATCH frames (128 ms): the thread wakes 8 times a second instead of 31. The model
            // still gets 32 ms frames one by one, so detection is identical; only the first sample waits up to 96 ms more.
            val batch = ShortArray(frame.size * BATCH_FRAMES)
            val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(min, batch.size * 2 * 4))
            if (rec.state != AudioRecord.STATE_INITIALIZED) {
                rec.release()
                Log.w(TAG, "wake word: microphone not available (another app may hold it), retry in 5 s")
                WakeWordStatus.setReason(this, WakeStopReason.MIC_UNAVAILABLE, "audio_record_uninitialized")
                sleep(5_000)
                continue
            }
            var heard = false
            try {
                rec.startRecording()
                Log.i(TAG, "wake word: listening")
                WakeWordStatus.setReason(this, WakeStopReason.NONE)
                WakeWordLiveness.cancelAlert(this)
                kws.reset()
                var sinceCheck = 0
                while (running && !heard) {
                    sinceCheck += BATCH_FRAMES
                    if (sinceCheck >= 31) {
                        sinceCheck = 0
                        if (shouldPause(am, rec.audioSessionId)) break // about once a second
                    }
                    var off = 0
                    while (off < batch.size) {
                        val n = rec.read(batch, off, batch.size - off)
                        if (n < 0) throw IllegalStateException("AudioRecord.read=$n")
                        off += n
                    }
                    var f = 0
                    while (f < BATCH_FRAMES && !heard) {
                        System.arraycopy(batch, f * frame.size, frame, 0, frame.size)
                        heard = try { kws.accept(frame) } catch (e: Exception) { throw ModelFailure(e) }
                        f++
                    }
                    if (probing) {
                        probing = false
                        prefs.edit().remove(PROBE_KEY).apply()
                    }
                }
            } catch (e: ModelFailure) {
                Log.w(TAG, "wake word model error: ${e.cause?.javaClass?.simpleName}, retrying")
                WakeWordStatus.setReason(this, WakeStopReason.MODEL_ERROR, e.cause?.javaClass?.simpleName)
                sleep(5_000)
            } catch (e: Exception) {
                Log.w(TAG, "wake word: microphone read failed (${e.javaClass.simpleName}: ${e.message}), retry in 2 s")
                WakeWordStatus.setReason(this, WakeStopReason.MIC_UNAVAILABLE, e.javaClass.simpleName)
                sleep(2_000)
            } finally {
                runCatching { rec.stop() }
                rec.release()
                gate?.let { Log.i(TAG, "wake word gate: model fed ${it.framesFed} of ${it.framesIn} frames") }
                twoStage?.let { Log.i(TAG, "wake two-stage: ${it.triggers} triggers, ${it.accepted} accepted, verify max ${it.verifyMicrosMax} us") }
            }
            if (heard) {
                onWake()
                waitForAssistToFinish()
            }
        }
    }

    /** GANCIO DI PROVA (solo debug, come voice-test.wav): `wake-test.wav` al posto del microfono, una volta. */
    private fun wakeTestWav(): java.io.File? = if (io.github.enricof64.eri.BuildConfig.DEBUG) {
        getExternalFilesDir(null)?.let { java.io.File(it, "wake-test.wav") }?.takeIf { it.isFile }
    } else null

    private fun runWavTest(wav: java.io.File, kws: io.github.enricof64.eri.shared.assist.voice.offline.WakeWord) {
        val pcm = io.github.enricof64.eri.assist.voice.WavFileCapture.readWav16kMono(wav)
        Log.i(TAG, "GANCIO WAKE: ${wav.name}, ${pcm.size / 16} ms di audio")
        kws.reset()
        var i = 0
        var cpu = 0L
        while (running && i + 512 <= pcm.size) {
            val t0 = System.nanoTime()
            val hit = kws.accept(pcm.copyOfRange(i, i + 512))
            cpu += System.nanoTime() - t0
            i += 512
            if (hit) {
                Log.i(TAG, "MISURA parola di attivazione sentita a ${i / 16} ms del WAV; CPU KWS ${cpu / 1_000_000} ms per ${i / 16} ms di audio")
                onWake()
                waitForAssistToFinish()
                return
            }
            sleep(32)
        }
        Log.i(TAG, "MISURA parola di attivazione NON sentita nel WAV; CPU KWS ${cpu / 1_000_000} ms per ${i / 16} ms di audio")
    }

    private fun onWake() {
        if (BrainVoiceInteractionService.isActive()) {
            BrainVoiceInteractionService.reopen()
        } else {
            // Non siamo l'assistente predefinito: niente avvio di Activity dal background, una notifica.
            val pi = PendingIntent.getActivity(this, 1, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
            val n = Notification.Builder(this, CHANNEL)
                .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
                .setColor(io.github.enricof64.eri.push.Notifier.ORB_ACCENT)
                .setContentTitle("Mi hai chiamato?")
                .setContentText("Imposta ERI Brain come assistente digitale per aprire ERI con «${container.offlineVoice.wakeWordSpec().label}».")
                .setContentIntent(pi).setAutoCancel(true).build()
            getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID + 1, n)
        }
    }

    /** Si riascolta quando nessun'altra registrazione di quest'app è attiva (l'Assist ha chiuso il microfono). */
    private fun waitForAssistToFinish() {
        val am = getSystemService(AudioManager::class.java)
        sleep(2_500) // il tempo che l'Assist apra il suo microfono
        var idle = 0
        while (running && idle < 3) {
            val busy = runCatching { am.activeRecordingConfigurations.isNotEmpty() }.getOrDefault(false)
            idle = if (busy) 0 else idle + 1
            sleep(500)
        }
    }

    /** Phone/VoIP call, another recording, or (optional) the phone sitting in a pocket: hand the microphone back. */
    private fun shouldPause(am: AudioManager, ownSession: Int): Boolean {
        val inCall = am.mode == AudioManager.MODE_IN_CALL || am.mode == AudioManager.MODE_IN_COMMUNICATION || am.mode == AudioManager.MODE_CALL_SCREENING
        val other = runCatching { am.activeRecordingConfigurations.any { it.clientAudioSessionId != ownSession } }.getOrDefault(false)
        val pocketOn = container.offlineVoice.settings.value.pocketPause
        val inPocket = pocketOn && pocketCovered()
        if (inPocket != pocketPaused) {
            pocketPaused = inPocket
            Log.i(TAG, "wake word pocket pause: ${if (inPocket) "paused" else "resumed"}")
        }
        return io.github.enricof64.eri.shared.assist.voice.offline.WakePausePolicy.shouldPause(inCall, other, pocketOn, inPocket)
    }

    /** Debounced «screen off and sensor covered». Registers or drops the sensor listener to follow the setting. */
    private fun pocketCovered(): Boolean {
        if (!container.offlineVoice.settings.value.pocketPause) {
            stopProximity(); pocket.reset(); return false
        }
        startProximity()
        val screenOff = runCatching { !getSystemService(android.os.PowerManager::class.java).isInteractive }.getOrDefault(false)
        return pocket.update(android.os.SystemClock.elapsedRealtime(), screenOff, proximityCovered)
    }

    private fun startProximity() {
        if (proximityListener != null) return
        val sm = getSystemService(android.hardware.SensorManager::class.java) ?: return
        val sensor = sm.getDefaultSensor(android.hardware.Sensor.TYPE_PROXIMITY) ?: return // no sensor: never pauses
        val l = object : android.hardware.SensorEventListener {
            override fun onSensorChanged(e: android.hardware.SensorEvent) {
                proximityCovered = e.values.isNotEmpty() && e.values[0] < sensor.maximumRange.coerceAtMost(5f)
            }
            override fun onAccuracyChanged(s: android.hardware.Sensor?, accuracy: Int) {}
        }
        if (sm.registerListener(l, sensor, android.hardware.SensorManager.SENSOR_DELAY_NORMAL)) proximityListener = l
    }

    private fun stopProximity() {
        val l = proximityListener ?: return
        runCatching { getSystemService(android.hardware.SensorManager::class.java)?.unregisterListener(l) }
        proximityListener = null
        proximityCovered = false
    }

    private fun pauseWhileBusy(am: AudioManager) {
        Log.i(TAG, "wake word paused: call, another recording or pocket pause is active (microphone released), checking every second")
        while (running && shouldPause(am, ownSession = -1)) sleep(1_000)
        Log.i(TAG, "wake word resumed")
    }

    private class ModelFailure(cause: Throwable) : RuntimeException(cause)

    private fun sleep(ms: Long) = try { Thread.sleep(ms) } catch (_: InterruptedException) { }

    private fun notification(): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL, getString(io.github.enricof64.eri.R.string.ch_wake_name), NotificationManager.IMPORTANCE_LOW).apply {
                    description = getString(io.github.enricof64.eri.R.string.ch_wake_desc, container.offlineVoice.wakeWordSpec().label)
                    setShowBadge(false)
                },
            )
        }
        val stop = PendingIntent.getService(this, 0, Intent(this, WakeWordService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(io.github.enricof64.eri.core.designsystem.R.drawable.ic_stat_eri_orb)
            .setColor(io.github.enricof64.eri.push.Notifier.ORB_ACCENT)
            .setContentTitle(getString(io.github.enricof64.eri.R.string.wake_notif_title, container.offlineVoice.wakeWordSpec().label, container.profiles.assistantName()))
            .setContentText("Il microfono resta aperto sul telefono (niente va in rete). Consuma batteria.")
            .setOngoing(true)
            .setCategory(Notification.CATEGORY_SERVICE)
            .addAction(Notification.Action.Builder(null, "Spegni", stop).build())
            .build()
    }

    companion object {
        private const val TAG = "BrainVoice"
        private const val CHANNEL = "parola_attivazione"
        private const val NOTIFICATION_ID = 4310
        private const val ACTION_STOP = "io.github.enricof64.eri.WAKE_WORD_STOP"
        private const val ACTION_REACTIVATE = "io.github.enricof64.eri.WAKE_WORD_REACTIVATE"
        private const val PROBE_KEY = "kws_in_prova"
        private const val BATCH_FRAMES = 4

        /**
         * Starts the service. [explicit] = the person asked (toggle, button): it also clears a crash-guard
         * pause. Returns false when the system refused at once; the reason is recorded and notified.
         */
        fun start(context: Context, explicit: Boolean = false): Boolean {
            return try {
                val i = Intent(context, WakeWordService::class.java)
                if (explicit) i.action = ACTION_REACTIVATE
                ContextCompat.startForegroundService(context, i)
                true
            } catch (e: Exception) {
                Log.w(TAG, "wake word start refused by the system: ${e.javaClass.simpleName}")
                WakeWordStatus.setReason(context, WakeStopReason.START_REFUSED, e.javaClass.simpleName)
                WakeWordLiveness.postAlert(context, WakeStopReason.START_REFUSED)
                false
            }
        }

        /** The «Reactivate» notification action. */
        fun reactivateIntent(context: Context): PendingIntent =
            PendingIntent.getForegroundService(context, 3, Intent(context, WakeWordService::class.java).setAction(ACTION_REACTIVATE), PendingIntent.FLAG_IMMUTABLE)

        fun stop(context: Context) {
            Log.i(TAG, "wake word stop: reason=user_toggle (switch off)")
            runCatching { context.stopService(Intent(context, WakeWordService::class.java)) }
        }
    }
}
