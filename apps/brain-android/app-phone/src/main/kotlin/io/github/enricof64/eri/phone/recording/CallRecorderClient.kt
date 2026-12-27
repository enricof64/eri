// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.recording

import android.content.ComponentName
import android.content.Context
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.os.IBinder
import android.os.ParcelFileDescriptor
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.phone.BuildConfig
import io.github.enricof64.eri.phone.domain.CaptureMode
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.phone.domain.RecorderGate
import io.github.enricof64.eri.phone.domain.TalkLevels
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import rikka.shizuku.Shizuku
import java.io.File

/** A recording in progress or just finished. */
data class RecordingState(
    val number: String,
    val outgoing: Boolean,
    val startedAtMillis: Long,
    val file: File,
    val mode: CaptureMode,
    val durationMs: Long = 0,
    val finished: Boolean = false,
    val error: String? = null,
    /** G17: a cut call (Telecom took over for an emergency): deleted, never uploaded. */
    val discarded: Boolean = false,
    /** Set when this is a VoIP call of another app (§189.27): its package. */
    val voipPackage: String? = null,
)

/**
 * The app side of the experimental recorder (SPEC §189.8): Shizuku's state and
 * permission, binding [CallRecorderService] as a UserService, the file, the
 * live levels. Everything degrades to «not available» — never a crash — when
 * Shizuku is absent, stopped, or refuses.
 */
class CallRecorderClient(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("phone_recorder", Context.MODE_PRIVATE)

    private val _availability = MutableStateFlow(RecorderAvailability.OFF)
    val availability: StateFlow<RecorderAvailability> = _availability.asStateFlow()
    private val _levels = MutableStateFlow<TalkLevels?>(null)
    /** Real levels while recording (null otherwise): the waveforms prefer them to the stylised ones. */
    val levels: StateFlow<TalkLevels?> = _levels.asStateFlow()
    private val _state = MutableStateFlow<RecordingState?>(null)
    val state: StateFlow<RecordingState?> = _state.asStateFlow()

    private val _metering = MutableStateFlow(false)
    /** §189.30: the orb's levels come from the call sources, measured only (nothing recorded). */
    val metering: StateFlow<Boolean> = _metering.asStateFlow()

    private var service: ICallRecorder? = null
    private var pendingStart: (() -> Unit)? = null

    /**
     * §189.30 opt-in (off by default): during a call, the orb breathes with the real voices through
     * Shizuku even when not recording. Only levels leave the shell service; no audio is kept.
     */
    var meterEnabled: Boolean
        get() = prefs.getBoolean("meter", false)
        set(v) { prefs.edit { putBoolean("meter", v) }; if (!v) stopMeter() }

    /** The «sperimentale» switch (off by default; device-bound, §182.1). */
    var enabled: Boolean
        get() = prefs.getBoolean("enabled", false)
        set(v) { prefs.edit { putBoolean("enabled", v) }; refresh() }

    private val args = Shizuku.UserServiceArgs(ComponentName(app.packageName, CallRecorderService::class.java.name))
        .daemon(false).processNameSuffix("rec").debuggable(BuildConfig.DEBUG).version(BuildConfig.VERSION_CODE)

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, binder: IBinder?) {
            service = binder?.takeIf { it.pingBinder() }?.let { ICallRecorder.Stub.asInterface(it) }
            // G12: the shell process dies (Shizuku stopped, killed) → the recording is over, said so
            runCatching { binder?.linkToDeath({ died() }, 0) }
            pendingStart?.invoke(); pendingStart = null
        }
        override fun onServiceDisconnected(name: ComponentName?) { service = null }
    }

    // §189.32: the two directions arrive at very different loudness: calibrated per channel
    private var calibration = io.github.enricof64.eri.phone.domain.TalkCalibration()
    private var lastLevelAt = 0L
    private fun publishLevels(you: Float, them: Float) {
        val now = android.os.SystemClock.elapsedRealtime()
        val dt = if (lastLevelAt == 0L) 0.06f else ((now - lastLevelAt) / 1000f).coerceIn(0.01f, 0.5f)
        lastLevelAt = now
        _levels.value = calibration.feed(TalkLevels(you, them), dt)
    }
    private fun resetCalibration() { calibration = io.github.enricof64.eri.phone.domain.TalkCalibration(); lastLevelAt = 0L }

    private val listener = object : IRecorderListener.Stub() {
        override fun onLevels(you: Float, them: Float) { publishLevels(you, them) }
        override fun onStopped(durationMs: Long, error: String?) {
            _levels.value = null
            _state.value = _state.value?.copy(finished = true, durationMs = durationMs, error = error)
        }
    }

    private val _meterStatus = MutableStateFlow(MeterStatus.OFF)
    /** §189.32: why the waves are (or are not) the real voices — shown under the badge. */
    val meterStatus: StateFlow<MeterStatus> = _meterStatus.asStateFlow()
    @Volatile private var wantMeter = false
    @Volatile private var meterRetries = 0

    private val meterListener = object : IRecorderListener.Stub() {
        override fun onLevels(you: Float, them: Float) {
            if (_state.value?.finished != false) publishLevels(you, them)
        }
        override fun onStopped(durationMs: Long, error: String?) {
            _metering.value = false
            if (_state.value?.finished != false) _levels.value = null
            if (error != null) Log.w(TAG, "meter stopped: $error")
            // a modem that gave no audio for a moment: try again (3 times per call)
            if (error != null && wantMeter && meterRetries < 3) {
                meterRetries++
                _meterStatus.value = MeterStatus.STARTING
                android.os.Handler(android.os.Looper.getMainLooper()).postDelayed({ if (wantMeter) meterFollows(true) }, 1_500)
            } else if (error != null) _meterStatus.value = MeterStatus.FAILED
        }
    }

    /**
     * §189.30: the meter follows the call — on while a call is active and nothing records (a
     * recording sends its own levels and takes the sources), off otherwise. Idempotent; never
     * binds the shell when the opt-in is off or Shizuku is not ready. §189.32: the reason is
     * kept in [meterStatus] and logged, so «onde stilizzate» always says why.
     */
    fun meterFollows(callActive: Boolean) {
        val recording = _state.value?.finished == false
        // §189.32: whoever turned on recording (Shizuku capture) gets the real waves too
        val opted = meterEnabled || enabled
        wantMeter = callActive && opted && !recording
        if (!callActive) meterRetries = 0
        if (!wantMeter) {
            if (_metering.value) stopMeter()
            _meterStatus.value = when {
                recording -> MeterStatus.RECORDING
                !opted -> MeterStatus.OFF
                else -> MeterStatus.IDLE
            }
            return
        }
        if (_metering.value || meterStarting) return
        if (!shellReady()) { _meterStatus.value = MeterStatus.NO_SHIZUKU; Log.i(TAG, "meter: Shizuku not ready"); return }
        meterStarting = true
        _meterStatus.value = MeterStatus.STARTING
        val go = {
            kotlin.concurrent.thread(name = "eri-meter-start") {
                resetCalibration()
                val code = runCatching { service?.startMeter(meterListener) }.onFailure { Log.w(TAG, "startMeter", it) }.getOrNull()
                val ok = code?.let { CaptureMode.of(it) != CaptureMode.FAILED } == true
                Log.i(TAG, "meter start: code=$code ok=$ok")
                _metering.value = ok
                _meterStatus.value = if (ok) MeterStatus.LIVE else MeterStatus.FAILED
                meterStarting = false
            }
            Unit
        }
        if (service != null) go() else {
            pendingStart = go
            runCatching { Shizuku.bindUserService(args, connection) }.onFailure {
                pendingStart = null; meterStarting = false; _meterStatus.value = MeterStatus.FAILED
            }
        }
    }

    @Volatile private var meterStarting = false

    fun stopMeter() {
        wantMeter = false
        meterStarting = false
        runCatching { service?.stopMeter() }
        _metering.value = false
        if (_state.value?.finished != false) _levels.value = null
    }

    init {
        runCatching {
            Shizuku.addBinderReceivedListenerSticky { refresh() }
            Shizuku.addBinderDeadListener { service = null; refresh() }
            Shizuku.addRequestPermissionResultListener { _, _ -> refresh() }
        }
    }

    fun refresh() {
        _availability.value = runCatching {
            val alive = Shizuku.pingBinder()
            val version = if (alive && !Shizuku.isPreV11()) Shizuku.getVersion() else 0
            val granted = alive && version >= 11 && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
            RecorderGate.availability(enabled, alive, version, granted)
        }.getOrDefault(if (enabled) RecorderAvailability.NO_SHIZUKU else RecorderAvailability.OFF)
    }

    /** Shizuku up and allowing ERI, whatever the recording switch says (the clone's chat needs only this). */
    fun shellReady(): Boolean = runCatching {
        Shizuku.pingBinder() && !Shizuku.isPreV11() && Shizuku.getVersion() >= 11 &&
            Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
    }.getOrDefault(false)

    /** Opens a wa.me chat in another Android user through the shell service; [done] gets true on success. */
    fun openChatInUser(uri: String, pkg: String, userId: Int, done: (Boolean) -> Unit) {
        if (!shellReady()) return done(false)
        val go = {
            val ok = runCatching { service?.openChatInUser(uri, pkg, userId) == 0 }.getOrDefault(false)
            done(ok)
        }
        if (service != null) go() else {
            pendingStart = go
            runCatching { Shizuku.bindUserService(args, connection) }.onFailure { pendingStart = null; done(false) }
        }
    }

    /** §189.31: a WhatsApp call through the shell (from the car). Blocking: call off the main thread. */
    fun openWhatsAppCall(row: String, mime: String, pkg: String): Boolean =
        withServiceBlocking { it.openWhatsAppCall(row, mime, pkg) == 0 } == true

    /** §189.26: Wi-Fi calling of [subId] through the shell (null = unknown / Shizuku off). Blocking: call off the main thread. */
    fun wifiCalling(subId: Int): Boolean? = withServiceBlocking { s -> s.getWifiCalling(subId).takeIf { it >= 0 }?.let { it == 1 } }

    /** True when the shell switched it. Blocking: call off the main thread. */
    fun setWifiCalling(subId: Int, enabled: Boolean): Boolean = withServiceBlocking { s -> s.setWifiCalling(subId, enabled) == 0 } == true

    /** Binds the shell service if needed (≤ 5 s) and runs [f] there; null when Shizuku is not ready. */
    private fun <T> withServiceBlocking(f: (ICallRecorder) -> T?): T? {
        if (!shellReady()) return null
        if (service == null) {
            val latch = java.util.concurrent.CountDownLatch(1)
            pendingStart = { latch.countDown() }
            runCatching { Shizuku.bindUserService(args, connection) }.onFailure { pendingStart = null; return null }
            latch.await(5, java.util.concurrent.TimeUnit.SECONDS)
        }
        val s = service ?: return null
        return runCatching { f(s) }.getOrNull()
    }

    /** §189.27: the VoIP app on a call now, through the shell (null = none / Shizuku off). Blocking. */
    fun activeVoipApp(): String? = withServiceBlocking { it.activeVoipApp() }

    fun requestPermission() {
        runCatching { Shizuku.requestPermission(REQUEST) }
    }

    /** Starts recording [number] (bind first if needed). [onStarted] gets the mode, FAILED included. */
    fun start(number: String, outgoing: Boolean, onStarted: (CaptureMode) -> Unit) =
        startAny(number, outgoing, voipPackage = null, onStarted)

    /** §189.27: record a VoIP call of [voipPackage] (Teams, WhatsApp…), not a cellular call. */
    fun startVoip(voipPackage: String, onStarted: (CaptureMode) -> Unit) =
        startAny(voipPackage, outgoing = false, voipPackage = voipPackage, onStarted)

    private fun startAny(number: String, outgoing: Boolean, voipPackage: String?, onStarted: (CaptureMode) -> Unit) {
        if (_availability.value != RecorderAvailability.READY) return onStarted(CaptureMode.FAILED)
        val go = { kotlin.concurrent.thread(name = "eri-rec-start") { startNow(number, outgoing, voipPackage, onStarted) }; Unit }
        if (service != null) go() else {
            pendingStart = go
            runCatching { Shizuku.bindUserService(args, connection) }.onFailure { pendingStart = null; onStarted(CaptureMode.FAILED) }
        }
    }

    /** The binder call of [start], on a worker thread (G12: never on the main thread). */
    private fun startNow(number: String, outgoing: Boolean, voipPackage: String?, onStarted: (CaptureMode) -> Unit) {
        val s = service
        if (s == null) { onStarted(CaptureMode.FAILED); return }
        val now = System.currentTimeMillis()
        val dir = File(app.noBackupFilesDir, "recordings").apply { mkdirs() }
        val f = File(dir, io.github.enricof64.eri.phone.domain.RecordingBacklog.audioName(now))
        resetCalibration()
        val mode = runCatching {
            val pfd = ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_CREATE or ParcelFileDescriptor.MODE_READ_WRITE or ParcelFileDescriptor.MODE_TRUNCATE)
            CaptureMode.of(if (voipPackage != null) s.startVoip(pfd, listener) else s.start(pfd, listener)).also { pfd.close() }
        }.onFailure { Log.w(TAG, "start failed", it) }.getOrDefault(CaptureMode.FAILED)
        if (mode != CaptureMode.FAILED) _state.value = RecordingState(number, outgoing, now, f, mode, voipPackage = voipPackage)
        else f.delete()
        onStarted(mode)
    }

    /** Oneway on the service side: safe from the main thread. */
    fun stop() {
        runCatching { service?.stop() }
    }

    /** The recording that is stopping now is dropped (G17). */
    fun discardOnStop() { _state.value?.takeIf { !it.finished }?.let { _state.value = it.copy(discarded = true) } }

    /** Held call: pause writing (oneway). */
    fun setPaused(pause: Boolean) {
        if (_state.value?.finished == false) runCatching { service?.setPaused(pause) }
    }

    private fun died() {
        service = null
        _levels.value = null
        _metering.value = false
        _state.value?.takeIf { !it.finished }?.let { _state.value = it.copy(finished = true, error = "recorder process died") }
        refresh()
    }

    /** The finished recording has been handed to the Brain (or dropped): forget it. */
    fun consume(deleteFile: Boolean) {
        _state.value?.takeIf { deleteFile }?.file?.delete()
        _state.value = null
    }


    private companion object {
        const val TAG = "EriRecorderClient"
        const val REQUEST = 4188
    }
}


/** §189.32: the state of the real-levels meter, said under the in-call badge. */
enum class MeterStatus { OFF, IDLE, NO_SHIZUKU, STARTING, LIVE, FAILED, RECORDING }

/** Shizuku's own app (manager), to start it again («Avvia» via wireless debugging). */
object ShizukuApp { const val PACKAGE = "moe.shizuku.privileged.api" }
