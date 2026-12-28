// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioTimestamp
import android.media.AudioDeviceInfo
import android.media.AudioDeviceCallback
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.util.Log
import androidx.core.content.ContextCompat
import com.konovalov.vad.silero.VadSilero
import com.konovalov.vad.silero.config.FrameSize
import com.konovalov.vad.silero.config.Mode
import com.konovalov.vad.silero.config.SampleRate
import io.github.enricof64.eri.shared.assist.voice.AudioCapture
import io.github.enricof64.eri.shared.assist.voice.AudioPlayback
import io.github.enricof64.eri.shared.assist.voice.EnergyVad
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.PlaybackStallDetector
import io.github.enricof64.eri.shared.assist.voice.VoiceActivityDetector
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import io.github.enricof64.eri.shared.assist.voice.VoiceOutput
import io.github.enricof64.eri.shared.assist.voice.pickVoiceOutput
import io.github.enricof64.eri.shared.assist.voice.voiceRouteToggleAvailable
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.isActive
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

private const val TAG = "BrainVoice"

/** SPEC §897.4: a pause between two audio blocks of one answer that is worth a log line. */
private const val GAP_LOG_MS = 2_000L

/** The whole last answer is kept for «play again»: 8 MB = ~170 s of 24 kHz speech. */
private const val MAX_REPLAY_BYTES = 8 * 1024 * 1024

fun Context.hasMicPermission(): Boolean =
    ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

/**
 * Il microfono vero: AudioRecord PCM16 16 kHz mono, frame da 512 campioni (32 ms).
 *
 * Sorgente VOICE_COMMUNICATION, e non VOICE_RECOGNITION, di proposito: è quella
 * a cui i telefoni agganciano la cancellazione d'eco hardware. Senza AEC il
 * microfono sente la voce di ERI dall'altoparlante e il barge-in scatta da solo.
 * DA VERIFICARE sul telefono di prova: quanto eco resta col vivavoce.
 */
class MicCapture(
    private val context: Context,
    /** P6: in auto (ripiego senza CarAudioRecord) VOICE_RECOGNITION, senza modalità comunicazione. */
    private val source: Int = MediaRecorder.AudioSource.VOICE_COMMUNICATION,
) : AudioCapture {
    @SuppressLint("MissingPermission") // controllato sotto, con un errore leggibile
    override fun frames(): Flow<ShortArray> = flow {
        if (!context.hasMicPermission()) throw SecurityException("permesso del microfono non concesso")
        val rate = sampleRate
        val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = AudioRecord.Builder()
            .setAudioSource(source)
            .setAudioFormat(
                AudioFormat.Builder().setSampleRate(rate)
                    .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build(),
            )
            .setBufferSizeInBytes(maxOf(min, frameSamples * 2 * 8))
            .build()
        if (rec.state != AudioRecord.STATE_INITIALIZED) {
            rec.release()
            throw IOException("AudioRecord non inizializzato (microfono occupato?)")
        }
        val aec = if (AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(rec.audioSessionId)?.apply { enabled = true } else null
        val ns = if (NoiseSuppressor.isAvailable()) NoiseSuppressor.create(rec.audioSessionId)?.apply { enabled = true } else null
        Log.i(TAG, "microfono aperto: sorgente=$source AEC=${aec != null} NS=${ns != null}")
        rec.startRecording()
        // Diagnostica (rumore, 11/10): quanto ci mette il microfono a dare audio
        // vero dopo l'apertura (il passaggio in modalità comunicazione può dare
        // qualche centinaio di ms di zeri) e il livello del rumore di fondo.
        val t0 = System.nanoTime()
        var firstSound = false
        var frames = 0
        var floorDb = 0.0
        try {
            while (currentCoroutineContext().isActive) {
                val buf = ShortArray(frameSamples)
                var off = 0
                while (off < buf.size) {
                    val n = rec.read(buf, off, buf.size - off)
                    if (n < 0) throw IOException("AudioRecord.read = $n")
                    off += n
                }
                if (frames < 32) {   // primo secondo
                    val db = Pcm.dbfs(buf)
                    if (!firstSound && db > -90.0) {
                        firstSound = true
                        Log.i(TAG, "microfono: primo audio dopo ${(System.nanoTime() - t0) / 1_000_000} ms")
                    }
                    floorDb += db
                    if (++frames == 32) Log.i(TAG, "microfono: livello medio del primo secondo ${(floorDb / 32).toInt()} dBFS")
                }
                emit(buf)
            }
        } finally {
            runCatching { rec.stop() }
            rec.release()
            aec?.release()
            ns?.release()
            Log.i(TAG, "microfono chiuso")
        }
    }.flowOn(Dispatchers.IO)
}

/**
 * GANCIO DI PROVA (solo build di debug): al posto del microfono, un WAV letto
 * a velocità reale. L'emulatore headless non ha un microfono; così VAD, fine
 * del parlato, streaming e misure girano su audio vero e con i tempi veri.
 *
 * Sequenza: [leadMs] di silenzio, il WAV, poi silenzio per sempre (la VAD vede
 * la fine del parlato e il seguito va in timeout). Il WAV si suona una volta per
 * istanza: per un'altra domanda si riapre l'Assist.
 * Uso: `adb push domanda.wav /sdcard/Android/data/io.github.enricof64.eri.debug/files/voice-test.wav`.
 */
class WavFileCapture(private val file: File, private val leadMs: Int = 1200) : AudioCapture {
    private var played = false

    override fun frames(): Flow<ShortArray> = flow {
        val pcm = if (played) ShortArray(0) else readWav16kMono(file)
        played = true
        Log.i(TAG, "GANCIO WAV: ${file.name}, ${pcm.size / 16} ms di audio")
        val lead = ShortArray(leadMs * 16)
        val all = lead + pcm
        var i = 0
        val t0 = System.nanoTime()
        var n = 0L
        while (currentCoroutineContext().isActive) {
            val frame = ShortArray(frameSamples)
            if (i < all.size) {
                val k = minOf(frameSamples, all.size - i)
                all.copyInto(frame, 0, i, i + k)
                i += k
            }
            n++
            // passo reale: il frame n esce a n × 32 ms dall'inizio, come dal microfono
            val due = t0 + n * 32_000_000L
            val wait = (due - System.nanoTime()) / 1_000_000L
            if (wait > 0) delay(wait)
            emit(frame)
        }
    }.flowOn(Dispatchers.Default)

    companion object {
        /** WAV PCM16 (qualsiasi frequenza, mono o stereo) → PCM16 16 kHz mono. */
        fun readWav16kMono(file: File): ShortArray {
            RandomAccessFile(file, "r").use { f ->
                val bytes = ByteArray(f.length().toInt()); f.readFully(bytes)
                fun le16(o: Int) = (bytes[o].toInt() and 0xFF) or ((bytes[o + 1].toInt() and 0xFF) shl 8)
                fun le32(o: Int) = le16(o) or (le16(o + 2) shl 16)
                var p = 12
                var channels = 1; var rate = 16_000; var dataOff = -1; var dataLen = 0
                while (p + 8 <= bytes.size) {
                    val id = String(bytes, p, 4, Charsets.US_ASCII)
                    val len = le32(p + 4)
                    if (id == "fmt ") { channels = le16(p + 10); rate = le32(p + 12) }
                    if (id == "data") { dataOff = p + 8; dataLen = minOf(len, bytes.size - dataOff); break }
                    p += 8 + len + (len and 1)
                }
                require(dataOff > 0) { "WAV senza blocco data" }
                val all = Pcm.toShorts(bytes.copyOfRange(dataOff, dataOff + dataLen))
                val mono = if (channels == 1) all else ShortArray(all.size / channels) { all[it * channels] }
                if (rate == 16_000) return mono
                val n = (mono.size.toLong() * 16_000 / rate).toInt()
                val step = rate / 16_000.0
                return ShortArray(n) { i ->
                    val x = i * step; val j = x.toInt(); val fr = x - j
                    val a = mono[j].toInt(); val b = if (j + 1 < mono.size) mono[j + 1].toInt() else a
                    (a + (b - a) * fr).toInt().toShort()
                }
            }
        }
    }
}

/**
 * Silero VAD (rete neurale ONNX, ~2 MB, gira sulla CPU del telefono in ~1 ms
 * per frame) tramite `gkonovalov/android-vad` (MIT). Durate 0/0: vogliamo il
 * sì/no grezzo per frame, la logica di inizio/fine sta nell'Endpointer comune.
 * Si carica al primo frame (non blocca l'apertura dell'Assist); se il modello
 * non si carica si ripiega sulla VAD a energia, e lo si scrive nel log.
 */
class LazySileroVad(private val context: Context) : VoiceActivityDetector {
    private var vad: VadSilero? = null
    private var fallback: VoiceActivityDetector? = null

    override fun isSpeech(frame: ShortArray): Boolean {
        fallback?.let { return it.isSpeech(frame) }
        val v = vad ?: try {
            VadSilero(context, SampleRate.SAMPLE_RATE_16K, FrameSize.FRAME_SIZE_512, Mode.NORMAL, 0, 0).also { vad = it }
        } catch (t: Throwable) {
            Log.w(TAG, "Silero non disponibile, VAD a energia: ${t.message}")
            return EnergyVad().also { fallback = it }.isSpeech(frame)
        }
        return v.isSpeech(frame)
    }

    override fun close() {
        runCatching { vad?.close() }
        vad = null
    }
}

/**
 * L'altoparlante: AudioTrack in streaming, PCM16 mono alla frequenza del server
 * (24 kHz). Un thread scrive in modo non bloccante; [stop] butta tutto subito
 * (barge-in). Il livello di ciò che sta suonando ADESSO si ricava dalla
 * posizione della testina, non da ciò che è stato accodato: il bagliore pulsa
 * con la voce che si sente, non con quella che arriverà fra mezzo secondo.
 */
class TrackPlayback(
    /**
     * P6: in auto non c'è la modalità comunicazione (l'eco la toglie l'auto):
     * la voce di ERI esce come guida vocale (USAGE_ASSISTANCE_NAVIGATION_GUIDANCE).
     */
    private val usage: Int = AudioAttributes.USAGE_VOICE_COMMUNICATION,
    /**
     * With a [context] and [takeFocus]: the answer asks for transient audio focus that lets others duck
     * (a navigation app keeps talking, lower), instead of playing without any focus.
     */
    context: Context? = null,
    private val takeFocus: Boolean = false,
) : AudioPlayback {
    private val am: AudioManager? = context?.getSystemService(AudioManager::class.java)
    private var focus: AudioFocusRequest? = null
    private val stall = PlaybackStallDetector()
    @Volatile private var troubleListener: ((String) -> Unit)? = null
    @Volatile private var troubleSent = false
    private val answerPcm = java.io.ByteArrayOutputStream()

    private class Chunk(val gen: Int, val pcm: ByteArray)

    private val queue = LinkedBlockingQueue<Chunk>()
    private val lock = Any()
    @Volatile private var track: AudioTrack? = null
    @Volatile private var gen = 0
    @Volatile private var rate = 24_000
    @Volatile private var writtenFrames = 0L
    @Volatile private var queuedFrames = 0L
    /** [queuedFrames] at the last [start]: where the current answer begins in the track. */
    @Volatile private var answerStart = 0L
    @Volatile private var released = false
    // Riserva anti-scatti (06/10): pocket-tts genera a ~0,6x il tempo reale e con la CPU
    // occupata a tratti rallenta; si suona solo con almeno 450 ms in riserva (300 ms dopo
    // un vuoto). Se la riserva finisce si mette in pausa e si riaccumula, invece di
    // suonare a singhiozzo. A fine risposta (drain) si suona quello che c'è.
    @Volatile private var playing = false
    @Volatile private var ending = false
    @Volatile private var rebuffering = false
    private var underruns = 0
    // SPEC §897.4: diagnostics of a frozen voice (numbers only, never the spoken text)
    @Volatile private var lastBlockNs = 0L
    @Volatile private var rebufferSinceNs = 0L
    private val levels = ArrayDeque<Pair<Long, Float>>()
    private var writer: Thread? = null

    override fun setTroubleListener(listener: ((String) -> Unit)?) { troubleListener = listener }

    /** Once per answer: logs the reason and tells the listener (the card shows «play»). */
    private fun trouble(why: String) {
        if (troubleSent) return
        troubleSent = true
        Log.w(TAG, "voce: la risposta non si sente ($why) uscita=${routeInfo()}")
        troubleListener?.invoke(why)
    }

    private fun routeInfo(): String =
        runCatching { track?.routedDevice?.let { "${it.type}/${it.productName}" } ?: "nessuna" }.getOrDefault("?")

    private fun requestFocus() {
        val a = am ?: return
        if (!takeFocus || focus != null) return
        val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(usage).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setOnAudioFocusChangeListener { change -> Log.i(TAG, "voce: focus audio cambiato ($change)") }
            .build()
        val r = runCatching { a.requestAudioFocus(req) }.getOrDefault(AudioManager.AUDIOFOCUS_REQUEST_FAILED)
        // not granted (a call, an exclusive holder): the audio is still played, only the log tells
        Log.i(TAG, "voce: focus audio richiesto → ${if (r == AudioManager.AUDIOFOCUS_REQUEST_GRANTED) "concesso" else "NON concesso ($r)"}")
        focus = req
    }

    private fun abandonFocus() {
        val f = focus ?: return
        focus = null
        runCatching { am?.abandonAudioFocusRequest(f) }
    }

    override fun replayLast(): Boolean {
        val pcm = synchronized(lock) { answerPcm.toByteArray() }
        if (pcm.isEmpty() || released) return false
        val r = rate
        stop()
        start(r)
        write(pcm)
        ending = true
        Log.i(TAG, "voce: riascolto manuale della risposta (${pcm.size / 2 * 1000L / r} ms)")
        return true
    }

    override fun start(sampleRate: Int) {
        synchronized(lock) {
            troubleSent = false; stall.reset(); answerPcm.reset()
            requestFocus()
            ending = false; rebuffering = false
            answerStart = queuedFrames
            lastBlockNs = 0L; rebufferSinceNs = 0L
            if (track != null && rate == sampleRate) return
            closeTrack()
            rate = sampleRate
            val min = AudioTrack.getMinBufferSize(sampleRate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
            track = AudioTrack.Builder()
                .setAudioAttributes(
                    AudioAttributes.Builder()
                        // VOICE_COMMUNICATION e non ASSISTANT: è il flusso che l'AEC del
                        // telefono usa come riferimento per togliere la voce di ERI dal
                        // microfono (vedi [CommunicationRoute]).
                        .setUsage(usage)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build(),
                )
                .setAudioFormat(
                    AudioFormat.Builder().setSampleRate(sampleRate)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build(),
                )
                .setTransferMode(AudioTrack.MODE_STREAM)
                .setBufferSizeInBytes(maxOf(min, sampleRate * 2))   // 1 s: la riserva ci sta tutta
                .build()
            playing = false
            writtenFrames = 0; queuedFrames = 0; answerStart = 0
            levels.clear()
            if (writer == null) writer = Thread(::writeLoop, "brain-tts-out").also { it.isDaemon = true; it.start() }
        }
    }

    override fun write(pcm: ByteArray) {
        if (released) return
        val g = gen
        // a pause longer than GAP_LOG_MS between two audio blocks of the same answer: the audio did not arrive
        val now = System.nanoTime()
        val prev = lastBlockNs
        lastBlockNs = now
        if (prev != 0L && (now - prev) / 1_000_000 > GAP_LOG_MS) {
            Log.i(TAG, "voce: pausa di ${(now - prev) / 1_000_000} ms tra due blocchi audio")
        }
        synchronized(lock) {
            // un livello ogni 40 ms di audio, legato alla sua posizione nel flusso
            val win = rate / 25
            val shorts = Pcm.toShorts(pcm)
            var i = 0
            while (i < shorts.size) {
                val end = minOf(shorts.size, i + win)
                levels.addLast((queuedFrames + i) to Pcm.level(shorts, i, end))
                i = end
            }
            queuedFrames += shorts.size
            if (answerPcm.size() < MAX_REPLAY_BYTES) answerPcm.write(pcm)
            while (levels.size > 400) levels.removeFirst()
        }
        queue.offer(Chunk(g, pcm))
    }

    private fun writeLoop() {
        while (!released) {
            val c = queue.poll(20, TimeUnit.MILLISECONDS)
            if (c == null) { pump(); continue }
            var off = 0
            while (off < c.pcm.size && c.gen == gen && !released) {
                val t = track ?: break
                val n = try {
                    t.write(c.pcm, off, c.pcm.size - off, AudioTrack.WRITE_NON_BLOCKING)
                } catch (e: IllegalStateException) { -1 }
                if (n < 0) {
                    // the track is dead (a route change, a Bluetooth reconnect): never silent any more
                    trouble("write_failed:$n")
                    break
                }
                if (n == 0) { pump(); Thread.sleep(8) } else { off += n; writtenFrames += n / 2 }
            }
            pump()
        }
    }

    /** Avvia, mette in pausa o lascia suonare in base alla riserva di audio già scritta. */
    private fun pump() {
        val t = track ?: return
        val head = runCatching { t.playbackHeadPosition.toLong() and 0xFFFFFFFFL }.getOrDefault(0L)
        val buffered = writtenFrames - head
        if (stall.stalled(System.currentTimeMillis(), head, buffered, playing)) trouble("stalled")
        runCatching {
            if (!playing) {
                val need = rate.toLong() * (if (rebuffering) 300 else 450) / 1000
                if (buffered > 0 && (buffered >= need || ending)) {
                    t.play(); playing = true
                    Log.i(TAG, "voce: play() uscita=${routeInfo()} stato=${t.playState} focus=${if (focus != null) "chiesto" else "no"}")
                    val since = rebufferSinceNs
                    if (since != 0L) {
                        rebufferSinceNs = 0L
                        Log.i(TAG, "voce: ripresa dopo ${(System.nanoTime() - since) / 1_000_000} ms")
                    }
                }
            } else if (buffered <= 0 && queue.isEmpty() && !ending) {
                // riserva finita a metà risposta: pausa e si riaccumula (niente singhiozzo)
                t.pause(); playing = false; rebuffering = true
                rebufferSinceNs = System.nanoTime()
                underruns++
                Log.i(TAG, "voce: riserva esaurita, riaccumulo (vuoti: $underruns)")
            } else if (ending && buffered <= 0 && queue.isEmpty()) {
                abandonFocus()   // a replay has no drain(): the others get their volume back here
            }
        }
    }

    override suspend fun drain() {
        val g = gen
        try { drainAnswer(g) } finally { if (g == gen) abandonFocus() }   // done speaking: the others get their volume back
    }

    private suspend fun drainAnswer(g: Int) {
        ending = true   // fine risposta: si suona quello che c'è anche sotto la soglia
        val deadline = System.currentTimeMillis() + 2_000 + queuedFrames * 1000 / rate
        while (g == gen && System.currentTimeMillis() < deadline) {
            val t = track ?: return
            val head = runCatching { t.playbackHeadPosition.toLong() and 0xFFFFFFFFL }.getOrDefault(Long.MAX_VALUE)
            if (queue.isEmpty() && head >= queuedFrames) {
                awaitPresented(t, g, deadline)
                return
            }
            delay(30)
        }
    }

    /**
     * La testina (playbackHeadPosition) dice cosa ha preso il mixer, NON cosa è
     * uscito dall'altoparlante: restano 100-300 ms nella catena audio (di più in
     * Bluetooth). Se subito dopo si chiude il microfono si esce dalla modalità
     * comunicazione e quella coda si perde: ERI "si mangiava" l'ultima parola
     * (telefono di prova, 06/10). Si aspetta il fotogramma davvero presentato
     * (getTimestamp); se il dispositivo non lo dà, un margine fisso.
     */
    private suspend fun awaitPresented(t: AudioTrack, g: Int, deadline: Long) {
        val ts = AudioTimestamp()
        var gotTimestamp = false
        while (g == gen && System.currentTimeMillis() < deadline) {
            val ok = runCatching { t.getTimestamp(ts) }.getOrDefault(false)
            if (!ok) break
            gotTimestamp = true
            if (ts.framePosition >= queuedFrames) break
            delay(20)
        }
        delay(if (gotTimestamp) 60L else 300L)
    }

    override fun stop() {
        synchronized(lock) {
            gen++
            queue.clear()
            closeTrack()
            abandonFocus()
            levels.clear()
        }
    }

    override fun level(): Float {
        val t = track ?: return 0f
        val head = runCatching { t.playbackHeadPosition.toLong() and 0xFFFFFFFFL }.getOrDefault(0L)
        synchronized(lock) {
            var lv = 0f
            for ((pos, l) in levels) { if (pos <= head) lv = l else break }
            return if (head >= queuedFrames) 0f else lv
        }
    }

    override fun playedMs(): Long? {
        val t = track ?: return null
        val head = runCatching { t.playbackHeadPosition.toLong() and 0xFFFFFFFFL }.getOrNull() ?: return null
        val played = (minOf(head, queuedFrames) - answerStart).coerceAtLeast(0L)
        return played * 1000 / rate
    }

    override fun release() {
        stop()
        released = true
    }

    private fun closeTrack() {
        playing = false
        track?.let { runCatching { it.pause(); it.flush() }; it.release() }
        track = null
    }
}

/**
 * Modalità "comunicazione" per la durata della conversazione, come un'app di
 * chiamate. Senza, sul telefono di prova il microfono sentiva ERI dall'altoparlante e il
 * barge-in la interrompeva da sola (06/10): l'AEC hardware dei Samsung toglie
 * l'eco solo se microfono (VOICE_COMMUNICATION) e uscita (USAGE_VOICE_COMMUNICATION)
 * stanno nella stessa modalità. In comunicazione Android userebbe l'auricolare:
 * si sceglie esplicitamente cuffia > Bluetooth > altoparlante.
 * Il [BargeInGate] comune resta come seconda difesa se l'AEC non basta.
 */
class CommunicationRoute(
    context: Context,
    preferEarpiece: Boolean = false,
    private val takeFocus: Boolean = false,
    /**
     * The call is a Telecom call (self-managed, e.g. started from the car): Telecom then owns the audio mode, the focus and
     * the route (car kit, Bluetooth, speaker), and Android's docs say not to touch `setCommunicationDevice` / the mode while it
     * does. Every method is then a no-op and the toggle is never offered.
     */
    private val telecomManaged: Boolean = false,
) {
    private val am = context.getSystemService(AudioManager::class.java)
    private var previousMode: Int? = null
    private var focus: AudioFocusRequest? = null
    @Volatile private var preferEarpiece = preferEarpiece

    /** What is used right now and whether the speaker/earpiece toggle makes sense (UI: show or hide the button). */
    data class State(val output: VoiceOutput? = null, val toggleAvailable: Boolean = false, val earpiece: Boolean = false)

    private val _state = MutableStateFlow(State(earpiece = preferEarpiece))
    val state: StateFlow<State> = _state.asStateFlow()

    // a headset plugged in or out while talking: re-pick (the toggle hides itself while a headset is in)
    private val devices = object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>) { reapply() }
        override fun onAudioDevicesRemoved(removed: Array<out AudioDeviceInfo>) { reapply() }
    }

    private fun kindOf(type: Int): VoiceOutput? = when (type) {
        AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_USB_HEADSET -> VoiceOutput.WIRED
        AudioDeviceInfo.TYPE_BLE_HEADSET, AudioDeviceInfo.TYPE_BLUETOOTH_SCO -> VoiceOutput.BLUETOOTH
        AudioDeviceInfo.TYPE_BUILTIN_EARPIECE -> VoiceOutput.EARPIECE
        AudioDeviceInfo.TYPE_BUILTIN_SPEAKER -> VoiceOutput.SPEAKER
        else -> null
    }

    /** Picks and applies the output (minSdk is 31: `setCommunicationDevice`, no legacy `setSpeakerphoneOn` path needed). */
    private fun reapply() {
        if (telecomManaged) return
        val a = am ?: return
        if (previousMode == null) return
        runCatching {
            val list = a.availableCommunicationDevices
            val byKind = list.mapNotNull { d -> kindOf(d.type)?.let { it to d } }
            val kinds = byKind.map { it.first }.toSet()
            val want = pickVoiceOutput(kinds, preferEarpiece)
            // among the devices of that kind the first (the old order: wired, USB, BLE, SCO)
            val pick = want?.let { w -> byKind.firstOrNull { it.first == w }?.second }
            if (pick != null) a.setCommunicationDevice(pick)
            _state.value = State(want, voiceRouteToggleAvailable(kinds), preferEarpiece)
            Log.i(TAG, "modalità comunicazione: uscita ${pick?.type}")
        }.onFailure { Log.w(TAG, "uscita non scelta: ${it.message}") }
    }

    /** The person's choice (the voice screen's button); applied now if the conversation audio is up, else at the next [enter]. */
    fun setEarpiece(on: Boolean) {
        preferEarpiece = on
        _state.value = _state.value.copy(earpiece = on)
        reapply()
    }

    fun enter() {
        if (telecomManaged) return
        if (am == null || previousMode != null) return
        runCatching {
            previousMode = am.mode
            am.mode = AudioManager.MODE_IN_COMMUNICATION
            // audio focus for a call-like stream: music pauses, and we are told if someone else takes it
            if (takeFocus) focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(
                    AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build(),
                )
                .setOnAudioFocusChangeListener { }
                .build().also { am.requestAudioFocus(it) }
            am.registerAudioDeviceCallback(devices, null)
            reapply()
        }.onFailure { Log.w(TAG, "modalità comunicazione non attivata: ${it.message}") }
    }

    fun exit() {
        if (telecomManaged) return
        val prev = previousMode ?: return
        previousMode = null
        runCatching {
            am?.unregisterAudioDeviceCallback(devices)
            am?.clearCommunicationDevice()
            am?.mode = prev
            focus?.let { am?.abandonAudioFocusRequest(it) }
            focus = null
        }
    }
}
