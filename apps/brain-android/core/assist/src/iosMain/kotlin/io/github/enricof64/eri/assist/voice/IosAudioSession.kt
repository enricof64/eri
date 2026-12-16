// SPDX-License-Identifier: MPL-2.0
@file:OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)

package io.github.enricof64.eri.assist.voice

import io.github.enricof64.eri.shared.assist.voice.AppleAudioNotifications
import io.github.enricof64.eri.shared.assist.voice.AudioSystemEvent
import io.github.enricof64.eri.shared.assist.voice.MicPermission
import io.github.enricof64.eri.shared.assist.voice.MicPermissionState
import io.github.enricof64.eri.shared.assist.voice.VoiceOutput
import io.github.enricof64.eri.shared.assist.voice.VoiceRouteControl
import io.github.enricof64.eri.shared.assist.voice.VoiceRouteState
import io.github.enricof64.eri.shared.assist.voice.voiceRouteToggleAvailable
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.CPointer
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.ObjCObjectVar
import kotlinx.cinterop.alloc
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.useContents
import kotlinx.cinterop.value
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import platform.AVFAudio.AVAudioApplication
import platform.AVFAudio.AVAudioApplicationRecordPermissionDenied
import platform.AVFAudio.AVAudioApplicationRecordPermissionGranted
import platform.AVFAudio.AVAudioEngine
import platform.AVFAudio.AVAudioEngineConfigurationChangeNotification
import platform.AVFAudio.AVAudioSession
import platform.AVFAudio.AVAudioSessionCategoryOptionAllowBluetooth
import platform.AVFAudio.AVAudioSessionCategoryOptionDefaultToSpeaker
import platform.AVFAudio.AVAudioSessionCategoryPlayAndRecord
import platform.AVFAudio.AVAudioSessionInterruptionNotification
import platform.AVFAudio.AVAudioSessionInterruptionOptionKey
import platform.AVFAudio.AVAudioSessionInterruptionTypeKey
import platform.AVFAudio.AVAudioSessionModeVoiceChat
import platform.AVFAudio.AVAudioSessionPortBuiltInReceiver
import platform.AVFAudio.AVAudioSessionPortBuiltInSpeaker
import platform.AVFAudio.AVAudioSessionPortDescription
import platform.AVFAudio.AVAudioSessionRouteChangeNotification
import platform.AVFAudio.AVAudioSessionRouteChangeReasonKey
import platform.AVFAudio.AVAudioSessionSetActiveOptionNotifyOthersOnDeactivation
import platform.AVFAudio.currentRoute
import platform.AVFAudio.setActive
import platform.Foundation.NSError
import platform.Foundation.NSLock
import platform.Foundation.NSNotification
import platform.Foundation.NSNotificationCenter
import platform.Foundation.NSNumber
import platform.Foundation.NSOperationQueue
import platform.Foundation.NSProcessInfo
import platform.UIKit.UIDevice
import platform.UIKit.UIUserInterfaceIdiomPhone
import kotlin.coroutines.resume

/** Runs an Objective-C call that reports failure through `NSError**` and turns a failure into an exception. */
internal fun nsCheck(what: String, call: (CPointer<ObjCObjectVar<NSError?>>) -> Boolean) {
    memScoped {
        val err = alloc<ObjCObjectVar<NSError?>>()
        if (!call(err.ptr)) throw IllegalStateException("$what: ${err.value?.localizedDescription ?: "errore"}")
    }
}

private fun iosAtLeast17(): Boolean =
    NSProcessInfo.processInfo.operatingSystemVersion.useContents { majorVersion } >= 17

/**
 * Microphone permission: `AVAudioApplication` on iOS 17+, `AVAudioSession`
 * before. The usage string (`NSMicrophoneUsageDescription`) belongs to the app.
 */
class IosMicPermission : MicPermission {
    override fun state(): MicPermissionState {
        @Suppress("DEPRECATION")
        return if (iosAtLeast17()) {
            when (AVAudioApplication.sharedInstance.recordPermission) {
                AVAudioApplicationRecordPermissionGranted -> MicPermissionState.GRANTED
                AVAudioApplicationRecordPermissionDenied -> MicPermissionState.DENIED
                else -> MicPermissionState.UNDETERMINED
            }
        } else {
            when (AVAudioSession.sharedInstance().recordPermission) {
                platform.AVFAudio.AVAudioSessionRecordPermissionGranted -> MicPermissionState.GRANTED
                platform.AVFAudio.AVAudioSessionRecordPermissionDenied -> MicPermissionState.DENIED
                else -> MicPermissionState.UNDETERMINED
            }
        }
    }

    override suspend fun request(): Boolean {
        if (state() == MicPermissionState.GRANTED) return true
        if (state() == MicPermissionState.DENIED) return false   // the system never asks twice: Settings
        return suspendCancellableCoroutine { cont ->
            val done: (Boolean) -> Unit = { granted -> if (cont.isActive) cont.resume(granted) }
            @Suppress("DEPRECATION")
            if (iosAtLeast17()) AVAudioApplication.requestRecordPermissionWithCompletionHandler(done)
            else AVAudioSession.sharedInstance().requestRecordPermission(done)
        }
    }
}

/**
 * The one `AVAudioEngine` of a conversation, shared by the microphone and the
 * speaker: echo cancellation (voice processing) only works when input and
 * output go through the same I/O unit, and `.voiceChat` alone does not cancel
 * the echo of an AVAudioEngine. Counted users (mic, speaker): the first one
 * activates the session and creates the engine, the last one tears it down.
 */
internal class IosVoiceEngine(private val log: (String) -> Unit) {
    private val lock = NSLock()
    private var users = 0
    private var engine: AVAudioEngine? = null
    private val observers = mutableListOf<Any>()
    private val notifications = NSOperationQueue().apply { maxConcurrentOperationCount = 1 }
    private val reconfigure = mutableListOf<() -> Unit>()

    val events = MutableSharedFlow<AudioSystemEvent>(extraBufferCapacity = 8)

    /** The engine, created (and the audio session activated) by the first user. */
    fun acquire(onReconfigure: (() -> Unit)?): AVAudioEngine {
        lock.lock()
        try {
            if (users == 0) open()
            users++
            if (onReconfigure != null) reconfigure += onReconfigure
            return engine!!
        } finally { lock.unlock() }
    }

    fun release(onReconfigure: (() -> Unit)?) {
        lock.lock()
        try {
            if (onReconfigure != null) reconfigure -= onReconfigure
            if (users == 0) return
            if (--users == 0) close()
        } finally { lock.unlock() }
    }

    /** Starts the engine if it is not running (idempotent). Throws if the system refuses. */
    fun start() {
        lock.lock()
        try {
            val e = engine ?: return
            if (!e.isRunning()) {
                // an interruption that ended without «should resume» leaves the session inactive
                runCatching { nsCheck("riattivazione") { AVAudioSession.sharedInstance().setActive(true, it) } }
                e.prepare()
                nsCheck("avvio del motore audio") { e.startAndReturnError(it) }
            }
        } finally { lock.unlock() }
    }

    val running: Boolean get() = engine?.isRunning() == true

    /** The category with the loudspeaker as the default output, or without it when the person chose the earpiece. */
    private fun applyCategory() {
        val options = if (earpiece) AVAudioSessionCategoryOptionAllowBluetooth
            else AVAudioSessionCategoryOptionDefaultToSpeaker or AVAudioSessionCategoryOptionAllowBluetooth
        nsCheck("sessione audio") {
            AVAudioSession.sharedInstance().setCategory(AVAudioSessionCategoryPlayAndRecord, AVAudioSessionModeVoiceChat, options, it)
        }
    }

    /** Loudspeaker (default) or earpiece, now if the session is open and for the next one otherwise. */
    private var earpiece = false
    private val routeState = MutableStateFlow(VoiceRouteState())

    /** The button of the voice screen: [VoiceRouteState.available] follows the system route, [VoiceRouteControl.setEarpiece] is the person's choice. */
    val routeControl: VoiceRouteControl = object : VoiceRouteControl {
        override val state: StateFlow<VoiceRouteState> get() = routeState
        override fun setEarpiece(on: Boolean) = chooseEarpiece(on)
    }

    private fun chooseEarpiece(on: Boolean) {
        lock.lock()
        try {
            earpiece = on
            if (engine != null) runCatching { applyCategory() }.onFailure { log("audio: ${it.message}") }
        } finally { lock.unlock() }
        publishRoute()
    }

    /** Re-reads the route: the toggle is offered on an iPhone with nothing but its own receiver and speaker in use. */
    private fun publishRoute() {
        val outputs = AVAudioSession.sharedInstance().currentRoute.outputs.mapNotNull { (it as? AVAudioSessionPortDescription)?.portType }
        val external = outputs.any { it != AVAudioSessionPortBuiltInReceiver && it != AVAudioSessionPortBuiltInSpeaker }
        val kinds = buildSet {
            if (UIDevice.currentDevice.userInterfaceIdiom == UIUserInterfaceIdiomPhone) { add(VoiceOutput.EARPIECE); add(VoiceOutput.SPEAKER) }
            if (external) add(VoiceOutput.WIRED)
        }
        routeState.value = VoiceRouteState(available = voiceRouteToggleAvailable(kinds), earpiece = earpiece)
    }

    private fun open() {
        val s = AVAudioSession.sharedInstance()
        // .voiceChat: the mode that tunes the route for a conversation; the echo
        // canceller is the voice-processing I/O enabled below
        applyCategory()
        nsCheck("attivazione della sessione audio") { s.setActive(true, it) }
        val e = AVAudioEngine()
        // before anything else touches the graph: it changes the I/O formats
        runCatching { nsCheck("voice processing") { err -> e.inputNode.setVoiceProcessingEnabled(true, err) } }
            .onFailure { log("audio: senza cancellazione dell'eco (${it.message})") }
        publishRoute()
        e.mainMixerNode   // connects mixer → output now, so a microphone-only engine has an output side
        engine = e
        val nc = NSNotificationCenter.defaultCenter
        // a private serial queue: a notification posted from inside engine.start() (which holds our lock) never re-enters it
        observers += nc.addObserverForName(AVAudioSessionInterruptionNotification, s, notifications) { n -> onInterruption(n) }
        observers += nc.addObserverForName(AVAudioSessionRouteChangeNotification, s, notifications) { n -> onRouteChange(n) }
        observers += nc.addObserverForName(AVAudioEngineConfigurationChangeNotification, e, notifications) { _ -> recover("configurazione") }
    }

    private fun close() {
        val nc = NSNotificationCenter.defaultCenter
        observers.forEach { nc.removeObserver(it) }
        observers.clear()
        reconfigure.clear()
        engine?.stop()
        engine = null
        // the engine has to be stopped before the session is deactivated
        runCatching {
            nsCheck("disattivazione") { AVAudioSession.sharedInstance().setActive(false, AVAudioSessionSetActiveOptionNotifyOthersOnDeactivation, it) }
        }.onFailure { log("audio: ${it.message}") }
    }

    private fun onInterruption(n: NSNotification?) {
        val info = n?.userInfo ?: return
        val type = (info[AVAudioSessionInterruptionTypeKey] as? NSNumber)?.longValue ?: return
        val options = (info[AVAudioSessionInterruptionOptionKey] as? NSNumber)?.longValue ?: 0L
        val ev = AppleAudioNotifications.interruption(type, options) ?: return
        events.tryEmit(ev)
        if (ev is AudioSystemEvent.Resumed && ev.canResume) {
            runCatching { nsCheck("riattivazione") { AVAudioSession.sharedInstance().setActive(true, it) } }
            recover("fine interruzione")
        }
    }

    private fun onRouteChange(n: NSNotification?) {
        val reason = (n?.userInfo?.get(AVAudioSessionRouteChangeReasonKey) as? NSNumber)?.longValue ?: return
        AppleAudioNotifications.routeChange(reason)?.let { events.tryEmit(it) }
        publishRoute()
    }

    /**
     * The engine stopped by itself (route or format change, end of a call): the
     * users rebuild their part (tap with the new input format, player
     * connection) and the engine starts again.
     */
    private fun recover(why: String) {
        lock.lock()
        val callbacks = try { reconfigure.toList() } finally { lock.unlock() }
        if (engine == null) return
        log("audio: ripristino ($why)")
        callbacks.forEach { cb -> runCatching(cb).onFailure { log("audio: ${it.message}") } }
        runCatching { start() }.onFailure { log("audio: motore non riavviato: ${it.message}") }
    }
}
