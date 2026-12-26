// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.speaker

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.R
import io.github.enricof64.eri.approvals.ApprovalsCore
import io.github.enricof64.eri.assist.voice.MicCapture
import io.github.enricof64.eri.assist.voice.LazySileroVad
import io.github.enricof64.eri.assist.voice.offline.PackStatus
import io.github.enricof64.eri.download.DownloadCenter
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.speaker.ConflatedWorker
import io.github.enricof64.eri.shared.assist.voice.speaker.EnrollmentMath
import io.github.enricof64.eri.shared.assist.voice.speaker.LockedPolicy
import io.github.enricof64.eri.shared.assist.voice.speaker.LockedVoiceCheck
import io.github.enricof64.eri.shared.assist.voice.speaker.EnrollmentStep
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerCentroid
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerGate
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerGateConfig
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerProfile
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerProfileStore
import io.github.enricof64.eri.shared.assist.voice.speaker.TakeProblem
import io.github.enricof64.eri.shared.assist.voice.speaker.TestSession
import io.github.enricof64.eri.shared.assist.voice.speaker.TestSessions
import io.github.enricof64.eri.shared.assist.voice.speaker.TakeQuality
import io.github.enricof64.eri.shared.download.DownloadState
import io.github.enricof64.eri.shared.download.FileDownload
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.takeWhile
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/** Why a recorded step was not accepted (the UI shows the text). */
enum class EnrollmentProblem { NO_MODEL, NO_MIC, NOTHING_HEARD, TOO_SHORT, CLIPPING, NOISY, TOO_LITTLE_VOICE, INCOHERENT }

/** What one recorded step produced. */
data class EnrollmentResult(val ok: Boolean, val problem: EnrollmentProblem? = null, val detail: String? = null)

/**
 * Voice recognition on this phone (docs/design/2026-12-08-voice-in-noise.md): the on/off
 * flag, the model (downloaded on demand), the owner's profile, enrollment and the test-session
 * recorder. OFF by default. The profile is biometric data: it is a file in the app's
 * `noBackupFilesDir` (excluded from Android backups), keyed by the user, never logged,
 * never exported. Only embeddings are stored, never the enrollment audio. It is the person's ONE profile,
 * kept encrypted on their own ERI server and cached here ([SpeakerProfileSync], SPEC §850.6).
 */
class SpeakerVoice(
    private val context: Context,
    private val appScope: CoroutineScope,
    private val downloads: DownloadCenter,
    private val wifiOnly: () -> Boolean,
    /** The user this phone is signed in as (the profile's `user_id`; the profile id if the server did not say). */
    private val userKey: () -> String,
) {
    private val prefs = context.getSharedPreferences("voice_speaker", Context.MODE_PRIVATE)
    private val modelDir = File(context.noBackupFilesDir, "speaker-model").apply { mkdirs() }
    val modelFile: File get() = File(modelDir, SpeakerModel.FILE)

    private val _enabled = MutableStateFlow(prefs.getBoolean("enabled", false))
    private val _strict = MutableStateFlow(prefs.getBoolean("strict", false))
    private val _testMode = MutableStateFlow(prefs.getBoolean("test_mode", false))
    val enabled: StateFlow<Boolean> = _enabled.asStateFlow()
    val strict: StateFlow<Boolean> = _strict.asStateFlow()
    val testMode: StateFlow<Boolean> = _testMode.asStateFlow()

    // «Da bloccato» (SPEC §850.5): both off by default; only ever consulted by the lock-screen panel.
    private val _lockedUse = MutableStateFlow(prefs.getBoolean("locked_use", false))
    private val _lockedPersonal = MutableStateFlow(prefs.getBoolean("locked_personal", false))
    val lockedUse: StateFlow<Boolean> = _lockedUse.asStateFlow()
    val lockedPersonal: StateFlow<Boolean> = _lockedPersonal.asStateFlow()

    // One profile per person, shared by all of their devices (SPEC §850.6). `shared` = the person agreed to keep
    // it on their ERI server; `onChanged` / `onDeleted` are wired to [SpeakerProfileSync] by the application.
    private val _shared = MutableStateFlow(prefs.getBoolean("shared", false))
    val shared: StateFlow<Boolean> = _shared.asStateFlow()
    var onChanged: ((SpeakerProfile, Boolean) -> Unit)? = null
    var onDeleted: (() -> Unit)? = null
    fun setShared(v: Boolean) { _shared.value = v; prefs.edit().putBoolean("shared", v).apply() }
    fun userId(): String = userKey()

    /** Takes a profile that came from the server (new device) or was merged with it. Never starts the feature. */
    fun adopt(p: SpeakerProfile) {
        if (p.modelId != SpeakerModel.ID) return
        store().save(p)
        _profile.value = p
        setShared(true)
    }

    private val _model = MutableStateFlow<PackStatus>(if (modelFile.isFile) PackStatus.Installed else PackStatus.Missing)
    val model: StateFlow<PackStatus> = _model.asStateFlow()

    private val _profile = MutableStateFlow<SpeakerProfile?>(null)
    val profile: StateFlow<SpeakerProfile?> = _profile.asStateFlow()

    val verifier = SherpaSpeakerVerifier { modelFile }
    private val worker by lazy { ConflatedWorker(appScope) }

    init { reload() }

    // ── flags ───────────────────────────────────────────────────────────────────

    fun setEnabled(v: Boolean) { _enabled.value = v; prefs.edit().putBoolean("enabled", v).apply() }
    fun setStrict(v: Boolean) { _strict.value = v; prefs.edit().putBoolean("strict", v).apply() }
    fun setTestMode(v: Boolean) { _testMode.value = v; prefs.edit().putBoolean("test_mode", v).apply() }
    fun setLockedUse(v: Boolean) { _lockedUse.value = v; prefs.edit().putBoolean("locked_use", v).apply() }
    fun setLockedPersonal(v: Boolean) { _lockedPersonal.value = v; prefs.edit().putBoolean("locked_personal", v).apply() }

    /** The policy in force: nothing is allowed unless voice recognition itself is usable (on, model, profile). */
    fun lockedPolicy(): LockedPolicy =
        if (usable()) LockedPolicy(enabled = _lockedUse.value, personal = _lockedPersonal.value) else LockedPolicy()

    /**
     * Is the voice in [pcm] (16 kHz mono, the speech of one lock-screen question) the owner's? Blocking
     * (about 10-40 ms per 1.5 s window): call from a background dispatcher, next to the transcription,
     * never from the audio loop. False when anything is missing or unsure: the caller then asks to unlock.
     */
    fun verifyClipIsOwner(pcm: ShortArray): Boolean {
        if (!usable()) return false
        val p = _profile.value ?: return false
        val scores = LockedVoiceCheck.windows(pcm.size).mapNotNull { r ->
            verifier.embed(pcm.copyOfRange(r.first, r.last + 1))?.let { p.score(it) }
        }
        val clip = LockedVoiceCheck.clipScore(scores)
        val accept = if (_strict.value) 0.55f else SpeakerGateConfig().acceptAt
        Log.i(TAG, "lock screen voice check: ${scores.size} windows, score=${clip?.let { "%.2f".format(it) }} accept>=${maxOf(accept, LockedVoiceCheck.MIN_ACCEPT)}")
        return LockedVoiceCheck.isOwner(clip, accept)
    }

    // ── profile (per user, private) ──────────────────────────────────────────────

    private fun store(): SpeakerProfileStore = FileProfileStore(File(context.noBackupFilesDir, "speaker-profile"), userKey())

    fun reload() { _profile.value = store().load()?.takeIf { it.modelId == SpeakerModel.ID } }

    /** Deletes the owner's voice profile (and turns the feature off). Nothing else holds a copy. */
    fun deleteProfile() {
        val wasShared = _shared.value
        store().delete()
        _profile.value = null
        setEnabled(false)
        setShared(false)
        if (wasShared) onDeleted?.invoke()
    }

    /** The server's profile was deleted elsewhere: drop this phone's copy and turn the feature off, without calling the server back. */
    fun dropLocalCopy() {
        store().delete()
        _profile.value = null
        setEnabled(false)
        setShared(false)
    }

    fun deleteLanguage(lang: String) {
        val p = _profile.value ?: return
        val q = p.withoutLanguage(lang)
        if (q.isEmpty) deleteProfile() else { store().save(q); _profile.value = q; onChanged?.invoke(q, true) }
    }

    /** True when the gate can run: on, model present, a profile made with this model. */
    fun usable(): Boolean = _enabled.value && modelFile.isFile && _profile.value?.let { !it.isEmpty && it.modelId == SpeakerModel.ID } == true

    /** A gate for one voice session, or null (= the session behaves as without the feature). */
    fun gateOrNull(log: (String) -> Unit): SpeakerGate? {
        if (!usable()) return null
        val p = _profile.value ?: return null
        verifier.report = log
        val cfg = if (_strict.value) SpeakerGateConfig(acceptAt = 0.55f, rejectAt = 0.35f) else SpeakerGateConfig()
        return SpeakerGate(cfg, p, verifier, submit = worker::submit, log = log)
    }

    fun newRecorder(): TestSessionRecorder? {
        if (!_testMode.value) return null
        appScope.launch { retryPending() }      // what an earlier session could not send (no network)
        return TestSessionRecorder(context) { onSessionSaved() }
    }

    // ── test sessions: with «Registra sessione di test» on, each one goes to the server (SPEC §850.7) ──

    private val _sessions = MutableStateFlow<List<TestSession>>(emptyList())
    val testSessions: StateFlow<List<TestSession>> = _sessions.asStateFlow()
    private val sending = HashSet<String>()

    private fun sessionsDir() = TestSessionRecorder.sessionsDir(context)

    /** Re-reads the folder and drops what is older than [TestSessions.RETENTION_DAYS] (the server keeps the same). */
    fun refreshSessions() {
        val dir = sessionsDir()
        val cutoff = System.currentTimeMillis() - TestSessions.RETENTION_DAYS * 86_400_000L
        dir.listFiles()?.filter { it.isFile && it.lastModified() < cutoff }?.forEach { it.delete() }
        _sessions.value = TestSessions.scan(dir.listFiles()?.map { TestSessions.Entry(it.name, it.length()) }.orEmpty())
    }

    private fun onSessionSaved() {
        refreshSessions()
        appScope.launch { retryPending() }
    }

    /** Sends every session that is not on the server yet; a failure leaves it for the next time. Only while the switch is on. */
    suspend fun retryPending() {
        if (!_testMode.value) return
        refreshSessions()
        for (s in TestSessions.pending(_sessions.value)) uploadSession(s.stamp)
    }

    /** Sends the log, then the audio, of one session. null = done (or already running); otherwise the reason. */
    private suspend fun uploadSession(stamp: String): String? = withContext(Dispatchers.IO) {
        synchronized(sending) { if (!sending.add(stamp)) return@withContext null }
        val dir = sessionsDir()
        try {
            val api = ApprovalsCore.api(context, null) ?: return@withContext context.getString(R.string.speaker_send_no_profile)
            for (name in TestSessions.filesOf(stamp)) {
                val f = File(dir, name)
                if (f.isFile) api.voiceTestUpload(name, f.readBytes())
            }
            File(dir, TestSessions.uploadedMarker(stamp)).writeText("1")
            null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(TAG, "test session upload: ${e.message}")
            e.message ?: e::class.java.simpleName
        } finally {
            synchronized(sending) { sending.remove(stamp) }
            refreshSessions()
        }
    }

    /** Removes the session's files from the server (the phone's copy stays). null = done. */
    suspend fun deleteSessionOnServer(stamp: String): String? = withContext(Dispatchers.IO) {
        val api = ApprovalsCore.api(context, null) ?: return@withContext context.getString(R.string.speaker_send_no_profile)
        try {
            for (name in TestSessions.filesOf(stamp)) runCatching { api.voiceTestDelete(name) }
            File(sessionsDir(), TestSessions.uploadedMarker(stamp)).delete()
            null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            e.message ?: e::class.java.simpleName
        } finally {
            refreshSessions()
        }
    }

    fun deleteSessionOnPhone(stamp: String) {
        val dir = sessionsDir()
        (TestSessions.filesOf(stamp) + TestSessions.uploadedMarker(stamp)).forEach { File(dir, it).delete() }
        refreshSessions()
    }

    // ── model download (27.9 MB, on demand) ───────────────────────────────────────

    private fun id() = "voce:speaker-model"

    fun downloadModel() {
        val spec = FileDownload(SpeakerModel.URL, SpeakerModel.SHA256, SpeakerModel.BYTES, modelFile.path)
        downloads.run(id(), SpeakerModel.TITLE, spec) { report ->
            try {
                var ok = false
                downloads.download(spec, wifiOnly = wifiOnly).collect { st ->
                    report(st, null)
                    when (st) {
                        is DownloadState.Running -> _model.value = PackStatus.Downloading(st.fraction, st.done)
                        is DownloadState.Waiting -> _model.value = PackStatus.Waiting(st.fraction, st.done, st.message)
                        DownloadState.Verifying -> _model.value = PackStatus.Verifying
                        is DownloadState.Failed -> _model.value = PackStatus.Failed(st.message)
                        is DownloadState.Done -> ok = true
                    }
                }
                if (ok) _model.value = PackStatus.Installed
            } catch (e: CancellationException) {
                _model.value = if (modelFile.isFile) PackStatus.Installed else PackStatus.Missing
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "speaker model: ${e.message}")
                _model.value = PackStatus.Failed(context.getString(R.string.speaker_download_failed, e.message ?: e::class.java.simpleName))
            }
        }
    }

    fun deleteModel() {
        downloads.cancel(id())
        verifier.release()
        modelFile.delete()
        File(modelFile.path + ".part").delete()
        _model.value = PackStatus.Missing
        setEnabled(false)
    }

    // ── enrollment ────────────────────────────────────────────────────────────────

    /** Creates the (empty) profile at the moment the person gives the explicit consent. */
    fun giveConsent() {
        if (_profile.value == null) {
            val p = SpeakerProfile(userKey(), SpeakerModel.ID, System.currentTimeMillis())
            store().save(p)
            _profile.value = p
        }
        // the consent text says the fingerprint is kept on the person's ERI server and shared with their devices
        setShared(true)
    }

    /**
     * Records one guided step (until [maxMs], or until [stop] says so) and, if it is good, adds
     * its centroid to the profile. The audio exists only in memory and is dropped here.
     */
    suspend fun recordStep(
        step: EnrollmentStep,
        maxMs: Int = 18_000,
        stop: StateFlow<Boolean>,
        onProgress: (voicedMs: Int, level: Float) -> Unit,
    ): EnrollmentResult = withContext(Dispatchers.Default) {
        if (!modelFile.isFile) return@withContext EnrollmentResult(false, EnrollmentProblem.NO_MODEL)
        val vad = LazySileroVad(context)
        val frames = ArrayList<ShortArray>()
        val voiced = ArrayList<Boolean>()
        try {
            MicCapture(context).frames().takeWhile { !stop.value && frames.size * 32 < maxMs }.collect { f ->
                frames += f
                val v = vad.isSpeech(f)
                voiced += v
                onProgress(voiced.count { it } * 32, Pcm.level(f))
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            return@withContext EnrollmentResult(false, EnrollmentProblem.NO_MIC, e.message ?: e::class.java.simpleName)
        } finally {
            vad.close()
        }
        if (frames.isEmpty()) return@withContext EnrollmentResult(false, EnrollmentProblem.NOTHING_HEARD)
        val samples = frames.sumOf { it.size }
        val clipped = frames.sumOf { f -> f.count { it >= 32_000 || it <= -32_000 } }
        val loud = frames.indices.filter { voiced[it] }.map { Pcm.dbfs(frames[it]) }
        val rest = frames.indices.filter { !voiced[it] }.map { Pcm.dbfs(frames[it]) }
        val snr = if (loud.isNotEmpty() && rest.size >= 10) loud.average() - rest.average() else null
        val q = TakeQuality.evaluate(voiced.count { it } * 32, clipped.toFloat() / samples, snr, step.condition.id == "noisy")
        if (!q.ok) return@withContext EnrollmentResult(false, when (q.problem) {
            TakeProblem.CLIPPING -> EnrollmentProblem.CLIPPING
            TakeProblem.NOISY -> EnrollmentProblem.NOISY
            else -> EnrollmentProblem.TOO_SHORT
        })
        // windows of 1.5 s every 0.75 s, only where the voice dominates
        val win = 47
        val hop = 23
        val embs = ArrayList<FloatArray>()
        var s = 0
        while (s + win <= frames.size) {
            if ((s until s + win).count { voiced[it] } >= win * 6 / 10) {
                val pcm = ShortArray(win * 512)
                for (i in 0 until win) frames[s + i].copyInto(pcm, i * 512)
                verifier.embed(pcm)?.let { embs += it }
            }
            s += hop
        }
        val cen = EnrollmentMath.centroid(embs) ?: return@withContext EnrollmentResult(false, EnrollmentProblem.TOO_LITTLE_VOICE)
        if (EnrollmentMath.coherence(embs, cen) < EnrollmentMath.MIN_COHERENCE) {
            return@withContext EnrollmentResult(false, EnrollmentProblem.INCOHERENT)
        }
        val base = _profile.value ?: SpeakerProfile(userKey(), SpeakerModel.ID, System.currentTimeMillis())
        val next = base.withCentroid(SpeakerCentroid(step.lang, step.condition.id, cen.toList(), System.currentTimeMillis()))
        store().save(next)
        _profile.value = next
        onChanged?.invoke(next, false)
        EnrollmentResult(true)
    }

    private companion object {
        const val TAG = "BrainVoice"
    }
}

/** One JSON file per user under the app's no-backup directory. Nobody else's file is ever touched. */
private class FileProfileStore(private val dir: File, user: String) : SpeakerProfileStore {
    private val file = File(dir, user.replace(Regex("[^A-Za-z0-9_-]"), "_") + ".json")

    override fun load(): SpeakerProfile? = runCatching { if (file.isFile) SpeakerProfile.decode(file.readText()) else null }.getOrNull()

    override fun save(profile: SpeakerProfile) {
        dir.mkdirs()
        val tmp = File(dir, file.name + ".tmp")
        tmp.writeText(profile.encode())
        tmp.renameTo(file)
    }

    override fun delete() {
        file.delete()
        File(dir, file.name + ".tmp").delete()
    }
}
