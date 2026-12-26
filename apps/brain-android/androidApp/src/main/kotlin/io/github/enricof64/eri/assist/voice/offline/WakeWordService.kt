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

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            container.offlineVoice.update { it.copy(wakeWord = false) }
            stopSelf()
            return START_NOT_STICKY
        }
        // startForeground PRIMA di ogni controllo: avviato con startForegroundService,
        // un stopSelf senza startForeground fa uccidere l'app dal sistema.
        try {
            startForeground(NOTIFICATION_ID, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } catch (e: Exception) {
            Log.w(TAG, "parola di attivazione: servizio rifiutato dal sistema: ${e.message}")
            stopSelf()
            return START_NOT_STICKY
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED ||
            !container.offlineVoice.wakeWord.isAvailable()
        ) {
            Log.w(TAG, "parola di attivazione: manca il permesso del microfono o il modello")
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        if (!running) {
            running = true
            worker = Thread(::listenLoop, "brain-wake-word").also { it.isDaemon = true; it.start() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        worker?.interrupt()
        super.onDestroy()
    }

    @SuppressLint("MissingPermission") // controllato in onStartCommand
    private fun listenLoop() {
        val kws = container.offlineVoice.wakeWord
        // Un errore DENTRO onnxruntime è un abort nativo: chiude l'app e nessun
        // try/catch lo ferma (successo il 06/10 col modello «-mobile»). Con
        // START_STICKY il sistema riavvierebbe il servizio → abort → all'infinito.
        // Guardia: si segna «in prova» prima del primo decode e si toglie dopo;
        // se all'avvio il segno c'è ancora, l'ultima volta è morto lì: si spegne.
        val prefs = getSharedPreferences("voce_offline", MODE_PRIVATE)
        if (prefs.getBoolean(PROBE_KEY, false)) {
            Log.e(TAG, "parola di attivazione: il modello ha fatto chiudere l'app all'ultimo avvio, la spengo")
            prefs.edit().remove(PROBE_KEY).apply()
            container.offlineVoice.update { it.copy(wakeWord = false) }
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
            val rate = 16_000
            val frame = ShortArray(512)
            val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(min, frame.size * 2 * 8))
            if (rec.state != AudioRecord.STATE_INITIALIZED) {
                rec.release()
                Log.w(TAG, "parola di attivazione: microfono non disponibile, riprovo fra 5 s")
                sleep(5_000)
                continue
            }
            var heard = false
            try {
                rec.startRecording()
                Log.i(TAG, "parola di attivazione: in ascolto")
                kws.reset()
                while (running && !heard) {
                    var off = 0
                    while (off < frame.size) {
                        val n = rec.read(frame, off, frame.size - off)
                        if (n < 0) throw IllegalStateException("AudioRecord.read=$n")
                        off += n
                    }
                    heard = kws.accept(frame)
                    if (probing) {
                        probing = false
                        prefs.edit().remove(PROBE_KEY).apply()
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "parola di attivazione: ${e.message}")
                sleep(2_000)
            } finally {
                runCatching { rec.stop() }
                rec.release()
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
        private const val PROBE_KEY = "kws_in_prova"

        fun start(context: Context) {
            try {
                ContextCompat.startForegroundService(context, Intent(context, WakeWordService::class.java))
            } catch (e: Exception) {
                Log.w(TAG, "parola di attivazione non avviata: ${e.message}")
            }
        }

        fun stop(context: Context) {
            runCatching { context.stopService(Intent(context, WakeWordService::class.java)) }
        }
    }
}
