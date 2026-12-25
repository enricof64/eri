// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.wake

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.util.Log
import io.github.enricof64.eri.assist.voice.offline.SherpaWakeWord
import io.github.enricof64.eri.assist.voice.offline.VoicePackStore
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.offline.WakeWordSpec
import io.github.enricof64.eri.shared.assist.voice.wake.CachedServerSpec
import io.github.enricof64.eri.shared.assist.voice.wake.EnrollEvent
import io.github.enricof64.eri.shared.assist.voice.wake.EnrollState
import io.github.enricof64.eri.shared.assist.voice.wake.KwsTokenizer
import io.github.enricof64.eri.shared.assist.voice.wake.LocalOnlyRemote
import io.github.enricof64.eri.shared.assist.voice.wake.ResolvedWakeWord
import io.github.enricof64.eri.shared.assist.voice.wake.SampleProblem
import io.github.enricof64.eri.shared.assist.voice.wake.SentencePieceVocab
import io.github.enricof64.eri.shared.assist.voice.wake.TestState
import io.github.enricof64.eri.shared.assist.voice.wake.WakeSampleQuality
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordEnrollment
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfile
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfileSync
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordRemote
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordResolver
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordTest
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * The person's custom wake word on this phone: keeps the profile, drives the enrolment (three takes, offline
 * analysis) and the «say it now» test, and tells the wake-word service what to listen for. EXPERIMENTAL.
 *
 * [assistantName] is the person's assistant name (null until the app knows it); [remote] the server copy
 * (`LocalOnlyRemote` until the voice-profile contract lands: the sync switch is then not offered).
 */
class CustomWakeWord(
    context: Context,
    private val store: VoicePackStore,
    private val scope: CoroutineScope,
    private val assistantName: () -> String?,
    val remote: WakeWordRemote = LocalOnlyRemote,
) {
    private val prefs = WakeWordPrefs(context.getSharedPreferences("wake_name", Context.MODE_PRIVATE))
    private val sync = WakeWordProfileSync(prefs, remote) { prefs.optIn }

    private val _profile = MutableStateFlow(prefs.load())
    val profile: StateFlow<WakeWordProfile?> = _profile.asStateFlow()
    private val _state = MutableStateFlow<EnrollState>(EnrollState.Idle)
    val state: StateFlow<EnrollState> = _state.asStateFlow()
    private val _test = MutableStateFlow<TestState>(TestState.Idle)
    val test: StateFlow<TestState> = _test.asStateFlow()
    private val _busy = MutableStateFlow(false)
    /** A take is being recorded or analysed. */
    val busy: StateFlow<Boolean> = _busy.asStateFlow()

    /** The server copy exists as a feature only when the app has a real remote. */
    val syncAvailable: Boolean get() = remote !== LocalOnlyRemote
    var optIn: Boolean
        get() = prefs.optIn
        set(v) { prefs.optIn = v; if (v) scope.launch { _profile.value?.let { sync.save(it) } ?: sync.pull(); _profile.value = prefs.load(); refreshSpec() } }

    private val takes = ArrayList<WakeTake>()
    private var testJob: Job? = null

    // Cached only once it has loaded: a pack installed later must work without restarting the app.
    @Volatile private var vocab: KwsTokenizer? = null
    private val tokenizer: KwsTokenizer?
        get() = vocab ?: runCatching { SentencePieceVocab.parse(File(store.dirOf(VoicePacks.KWS_WAKE_WORD), "bpe.model").readBytes()) }
            .onFailure { Log.w(TAG, "bpe.model unreadable: ${it.message}") }.getOrNull().also { vocab = it }

    // The service asks for the spec at every frame: remember the last answer.
    private var memo: Triple<String?, WakeWordProfile?, ResolvedWakeWord>? = null

    @Volatile private var bpeSha: String? = null
    /** sha256 of the pack's `bpe.model`: the server's lines are used only if they were made with this very file. */
    private fun localBpeSha256(): String? = bpeSha ?: runCatching {
        java.security.MessageDigest.getInstance("SHA-256").digest(File(store.dirOf(VoicePacks.KWS_WAKE_WORD), "bpe.model").readBytes())
            .joinToString("") { "%02x".format(it) }
    }.getOrNull().also { bpeSha = it }

    /** What to listen for: the custom word if enrolled for the current name, else [fallback] («Hey ERI» by default). */
    @Synchronized fun resolve(fallback: WakeWordSpec): ResolvedWakeWord {
        val name = assistantName()
        val p = _profile.value ?: return ResolvedWakeWord(fallback, false)
        memo?.let { (n, pr, r) -> if (n == name && pr == p && r.spec.let { it === fallback || r.custom }) return r }
        return WakeWordResolver.resolve(name, p, tokenizer, fallback, prefs.serverSpec, localBpeSha256()).also { memo = Triple(name, p, it) }
    }

    fun nameNow(): String? = assistantName()

    /** The profile was enrolled for the current name and model (otherwise «Hey ERI» is in use). */
    fun isCurrent(p: WakeWordProfile): Boolean =
        p.modelId == WakeWordProfile.MODEL_ID && assistantName()?.let { WakeWordResolver.sameName(it, p.name) } == true

    // ── Enrolment ───────────────────────────────────────────────────────────

    fun begin() {
        takes.clear()
        val name = assistantName()
        val tk = tokenizer
        _state.value = if (name.isNullOrBlank() || tk == null) EnrollState.Idle
        else WakeWordEnrollment.reduce(EnrollState.Idle, EnrollEvent.Start(name, tk))
    }

    fun consent() { _state.value = WakeWordEnrollment.reduce(_state.value, EnrollEvent.ConsentGiven) }

    fun restart() { takes.clear(); _state.value = WakeWordEnrollment.reduce(_state.value, EnrollEvent.Restart) }

    fun cancel() { takes.clear(); _state.value = WakeWordEnrollment.reduce(_state.value, EnrollEvent.Cancel) }

    /** Records the next take (call after the screen asked for the microphone), and analyses after the third. */
    fun recordTake() {
        val s = _state.value as? EnrollState.Recording ?: return
        if (_busy.value) return
        scope.launch {
            _busy.value = true
            try {
                val take = withContext(Dispatchers.IO) { WakeWordTakeRecorder.record() }
                val problem: SampleProblem? = if (take == null) SampleProblem.NO_VOICE else WakeSampleQuality.evaluate(take.voicedMs, take.clipFraction)
                if (problem == null && take != null) takes.add(take)
                val next = WakeWordEnrollment.reduce(s, EnrollEvent.TakeRecorded(problem))
                _state.value = next
                if (next is EnrollState.Analysing) {
                    val word = next.word
                    val result = withContext(Dispatchers.Default) { WakeWordAnalyzer(store).analyse(word, takes.toList()) }
                    takes.clear() // the audio is dropped as soon as it is analysed
                    _state.value = WakeWordEnrollment.reduce(next, EnrollEvent.Analysed(result))
                }
            } catch (e: Exception) {
                Log.w(TAG, "enrolment take failed: ${e.message}")
                takes.clear()
                _state.value = EnrollState.Idle
            } finally {
                _busy.value = false
            }
        }
    }

    /** Stores the verified or marginal result and (if the person opted in) sends it to their other devices. */
    fun adopt() {
        val s = _state.value as? EnrollState.Finished ?: return
        if (!WakeWordEnrollment.adoptable(s)) return
        val name = assistantName() ?: return
        val p = WakeWordProfile.of(name, s.result, System.currentTimeMillis()) ?: return
        _profile.value = p
        _state.value = EnrollState.Idle
        scope.launch { sync.save(p); refreshSpec() }
    }

    /** Deletes the profile here and on the server; the app falls back to «Hey ERI». */
    fun delete() {
        _profile.value = null
        _state.value = EnrollState.Idle
        scope.launch { sync.delete(); prefs.serverSpec = null }
    }

    /** At start and after login: retries what was pending and adopts the server's profile on a new device. */
    suspend fun pull() {
        sync.pull()
        _profile.value = prefs.load() // a profile may have arrived from, or been removed on, another device
        refreshSpec()
    }

    /** Asks the server for the keyword lines of the current name and keeps them for offline use. */
    suspend fun refreshSpec() {
        if (!syncAvailable) return
        val spec = runCatching { remote.spec() }.getOrNull() ?: return
        prefs.serverSpec = CachedServerSpec.of(spec)
        synchronized(this) { memo = null }
    }

    private var poller: Job? = null

    /** While the app lives and the person opted in: look for changes made on their other devices. */
    fun startPolling() {
        if (!syncAvailable || poller?.isActive == true) return
        poller = scope.launch {
            while (isActive) {
                if (prefs.optIn) runCatching { pull() }
                kotlinx.coroutines.delay(POLL_MS)
            }
        }
    }

    // ── «Say it now» ────────────────────────────────────────────────────────

    /** Listens for the word now in use ([spec]) for up to ten seconds and reports the first hit. */
    @SuppressLint("MissingPermission") // the screen asks for it first
    fun startTest(spec: WakeWordSpec) {
        if (testJob?.isActive == true) return
        testJob = scope.launch(Dispatchers.IO) {
            val kws = SherpaWakeWord(store) { spec.keywords }
            val min = AudioRecord.getMinBufferSize(16_000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, 16_000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(min, 512 * 16))
            try {
                if (rec.state != AudioRecord.STATE_INITIALIZED) { _test.value = TestState.TimedOut; return@launch }
                rec.startRecording()
                var s: TestState = WakeWordTest.start()
                _test.value = s
                val frame = ShortArray(512)
                while (isActive && s is TestState.Listening) {
                    var off = 0
                    while (off < frame.size) {
                        val n = rec.read(frame, off, frame.size - off)
                        if (n < 0) throw IllegalStateException("AudioRecord.read=$n")
                        off += n
                    }
                    s = WakeWordTest.tick(s, 32, kws.accept(frame))
                    _test.value = s
                }
            } catch (e: Exception) {
                Log.w(TAG, "wake-word test failed: ${e.message}")
                _test.value = TestState.TimedOut
            } finally {
                runCatching { rec.stop() }
                rec.release()
                kws.release()
            }
        }
    }

    fun stopTest() { testJob?.cancel(); _test.value = TestState.Idle }

    private companion object { const val TAG = "BrainVoice"; const val POLL_MS = 10 * 60_000L }
}
