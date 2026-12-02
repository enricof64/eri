// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.util.Log

/** Which physical output a voice note should play through right now. */
enum class EarpieceRoute { EARPIECE, SPEAKER, DEFAULT }

/**
 * AOSP's own proximity-to-"near" rule (see `PhoneWindowManager`/`ProximitySensorManager`):
 * `< 5` cm counts as near on a sensor with a wide range, but a binary near/far sensor (the
 * common case — maximum range *is* the "near" value, e.g. 5 or 8) must still trip, so the
 * threshold is capped at the sensor's own maximum rather than a bare `5f`. `distanceCm` is
 * [SensorEvent.values]`[0]` for [Sensor.TYPE_PROXIMITY].
 */
fun isNearProximity(distanceCm: Float, sensorMaximumRange: Float): Boolean {
    val threshold = minOf(5f, sensorMaximumRange)
    return distanceCm in 0f..<threshold
}

/**
 * Whether an external output the user chose themselves is currently plugged in/connected —
 * if so, a proximity event must never fight it by forcing the speaker or earpiece. Bluetooth
 * SCO is deliberately excluded: `TYPE_BLUETOOTH_SCO` shows up for any connected hands-free
 * profile device (e.g. a car kit) even when no call/SCO audio is actually routed there, so
 * treating it as "external" would silently disable this feature for a phone that merely has a
 * car paired. Hearing aids, A2DP, BLE and wired are real deliberate choices and are included.
 */
fun hasExternalAudioRoute(outputDeviceTypes: List<Int>): Boolean = outputDeviceTypes.any { it in EXTERNAL_ROUTE_TYPES }

private val EXTERNAL_ROUTE_TYPES = setOf(
    AudioDeviceInfo.TYPE_WIRED_HEADSET,
    AudioDeviceInfo.TYPE_WIRED_HEADPHONES,
    AudioDeviceInfo.TYPE_BLUETOOTH_A2DP,
    AudioDeviceInfo.TYPE_BLE_HEADSET,
    AudioDeviceInfo.TYPE_BLE_SPEAKER,
    AudioDeviceInfo.TYPE_HEARING_AID,
    AudioDeviceInfo.TYPE_USB_HEADSET,
)

/** Wait this long after the sensor says «near» before switching to the earpiece, and this long after
 * «far» before going back to the speaker: a proximity sensor flaps (a finger, a pocket edge, the
 * phone swinging toward the ear), and every flap used to re-route the audio and make it stutter. */
const val NEAR_DEBOUNCE_MS = 120L
const val FAR_DEBOUNCE_MS = 250L

/** The volume is dropped to zero while the output changes, then brought back in [FADE_STEPS] small
 * steps [FADE_STEP_MS] apart, after [ROUTE_SETTLE_MS] (the time the audio policy needs to move the
 * stream): the switch becomes a short dip instead of a click or a burst at the wrong volume. */
const val ROUTE_SETTLE_MS = 70L
const val FADE_STEPS = 5
const val FADE_STEP_MS = 35L

/** `[0.2, 0.4, …, 1.0]`: ascending, never 0, always ends at full volume. */
fun fadeInSteps(count: Int = FADE_STEPS): List<Float> = (1..count.coerceAtLeast(1)).map { it.toFloat() / count.coerceAtLeast(1) }

/** A route change is only worth doing when the route is actually different: the sensor repeats
 * the same value, and re-applying the same output restarts the stream for nothing. */
fun shouldSwitchRoute(current: EarpieceRoute?, next: EarpieceRoute): Boolean = current != next

/**
 * The audio usage the voice note plays with. With an external output (Bluetooth earbuds, wired
 * headphones, a hearing aid) the note is plain media: `USAGE_VOICE_COMMUNICATION` made Android treat it
 * as a call — forced to the speaker, or squeezed through the low-quality hands-free link — which is
 * why the audio ignored the headphones. Without one it stays a communication stream, which is what
 * lets the earpiece route sound right when the phone is brought to the ear.
 */
fun playbackUsage(externalRoute: Boolean): Int =
    if (externalRoute) AudioAttributes.USAGE_MEDIA else AudioAttributes.USAGE_VOICE_COMMUNICATION

/** Pure decision: given whether the ear is near the phone right now and whether an external
 * route is already in use, which device the player should prefer. An external route always
 * wins — [EarpieceRoute.DEFAULT] (i.e. `setPreferredDevice(null)`) leaves Android's own routing
 * alone instead of yanking audio away from a headset/car/hearing aid the user picked. */
fun routeFor(near: Boolean, externalRouteActive: Boolean): EarpieceRoute = when {
    externalRouteActive -> EarpieceRoute.DEFAULT
    near -> EarpieceRoute.EARPIECE
    else -> EarpieceRoute.SPEAKER
}

/**
 * Pure decision: whether the proximity screen-off wake lock
 * ([PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK]) should be held right now — mirrors
 * [io.github.enricof64.eri.phone.incall.InCallActivity]'s own `earpiece` gate, which only turns
 * the screen off while audio is actually routed to the earpiece. Gating on [route] rather than
 * bare `near` matters: with a headset/car/hearing aid connected, [routeFor] returns
 * [EarpieceRoute.DEFAULT] even when the sensor reports near (e.g. a hand briefly over it) — the
 * user is looking at the screen, not holding the phone to their ear, so it must stay on.
 * [levelSupported] is [PowerManager.isWakeLockLevelSupported] for that wake lock level — not
 * every device has it, and this must degrade to "never hold it" rather than crash or no-op into
 * an exception.
 */
fun shouldHoldScreenOffLock(route: EarpieceRoute, levelSupported: Boolean): Boolean =
    levelSupported && route == EarpieceRoute.EARPIECE

/** What a debounced proximity reading means for the playback. */
sealed interface ProximityAction {
    /** Move the output to [route] (the router still skips a no-op change). */
    data class Apply(val route: EarpieceRoute) : ProximityAction

    /** The ear was against the phone and is now away: pause the note and hand back route/screen. */
    data object PauseAndRelease : ProximityAction
}

/**
 * The WhatsApp rule «phone to the ear, then away from it: the note pauses», as a pure state
 * machine fed with DEBOUNCED readings (so a flapping sensor or the very first FAR event right
 * after registration can never pause anything). It is armed only once a NEAR was really applied
 * to the earpiece; with an external output (headset, Bluetooth, hearing aid) proximity is
 * ignored altogether and never arms.
 */
class ProximityGate {
    private var nearApplied = false

    fun onDebouncedProximity(near: Boolean, externalRouteActive: Boolean): ProximityAction {
        if (externalRouteActive) {
            nearApplied = false
            return ProximityAction.Apply(EarpieceRoute.DEFAULT)
        }
        if (near) {
            nearApplied = true
            return ProximityAction.Apply(EarpieceRoute.EARPIECE)
        }
        if (nearApplied) {
            nearApplied = false
            return ProximityAction.PauseAndRelease
        }
        return ProximityAction.Apply(EarpieceRoute.SPEAKER)
    }

    fun reset() {
        nearApplied = false
    }
}

/**
 * WhatsApp-style "bring the phone to your ear and it switches off loudspeaker, and the screen
 * goes dark and ignores touches" for voice-note playback (see
 * [io.github.enricof64.eri.messaggi.ui.AudioPlaybackController]) — same proximity-screen-off
 * wake lock pattern as [io.github.enricof64.eri.phone.incall.InCallActivity.proximity] for calls,
 * toggled per playback instead of per call: held only while actively playing AND near, released
 * the moment either playback stops or the ear moves away.
 *
 * Needs no runtime permission: [Sensor.TYPE_PROXIMITY] is a normal sensor.
 *
 * [start] is idempotent — calling it again (e.g. pause → resume on the same bubble) always
 * unregisters first, so the listener is never registered twice for one playback.
 *
 * Bug fix (post-v1.0.50, real-device report: "se avvicino all'orecchio succede nulla" — bringing
 * the phone to the ear did nothing): this used to call [MediaPlayer.setPreferredDevice], which
 * Android's own docs describe as only a HINT the audio policy is free to ignore — and on a real
 * device it did. [AudioManager.setCommunicationDevice] (API 31+) is the documented, actually
 * effective API for forcing a specific output during a communication-style session; this app's
 * `minSdk` is 31, so no version gate is needed. It is a property of the [AudioManager] itself,
 * not of any one [MediaPlayer] — [stop] below must therefore explicitly release the forced route
 * with [AudioManager.clearCommunicationDevice] (nothing like a `MediaPlayer.release()` does that
 * implicitly for us here), or it would keep forcing speaker/earpiece after playback stops.
 */
class ProximityEarpieceRouter(context: Context, private val onFarAfterNear: () -> Unit = {}) {
    private val gate = ProximityGate()
    private val sensorManager = context.getSystemService(SensorManager::class.java)
    private val audioManager = context.getSystemService(AudioManager::class.java)
    private val powerManager = context.getSystemService(PowerManager::class.java)
    private val proximitySensor = sensorManager?.getDefaultSensor(Sensor.TYPE_PROXIMITY)

    private var listener: SensorEventListener? = null

    private val handler = Handler(Looper.getMainLooper())
    /** The route applied now (null = none yet): [applyRoute] does nothing when asked for the same one. */
    private var currentRoute: EarpieceRoute? = null
    /** The player of this playback, for the volume dip around a route change; null when stopped. */
    private var player: MediaPlayer? = null
    private var pendingSwitch: Runnable? = null
    private var pendingFade: List<Runnable> = emptyList()

    /** Lazily created, same pattern as [io.github.enricof64.eri.phone.incall.InCallActivity]'s
     * own `proximity` field — only allocated the first time it is actually needed. */
    private var screenOff: PowerManager.WakeLock? = null

    /** `audioManager.mode` as it was before [start] put it into [AudioManager.MODE_IN_COMMUNICATION]
     * — restored verbatim by [stop]. `setCommunicationDevice()` is scoped to an active
     * communication use case; on stricter OEM implementations (Samsung in particular) it can be
     * refused while mode is still [AudioManager.MODE_NORMAL], even with a [MediaPlayer] using
     * `USAGE_VOICE_COMMUNICATION`/`CONTENT_TYPE_SPEECH` already playing. */
    private var previousAudioMode: Int? = null

    private val TAG = "ProximityEarpieceRouter"

    /** Registers the proximity listener and immediately forces the speaker route — a
     * [MediaPlayer] with `USAGE_VOICE_COMMUNICATION` (see [io.github.enricof64.eri.messaggi.ui.
     * AudioPlaybackController]) otherwise defaults to the earpiece with no external route present
     * (AOSP's own in-call strategy), which is the exact inverse of the loudspeaker-by-default
     * behaviour this feature must preserve until the ear actually gets close. [player] itself is
     * no longer touched directly (see this class's own doc on why routing moved to the
     * [AudioManager] level) — kept as a parameter only so call sites read the same way as before
     * ("start routing for THIS playback"). No-ops (but still applies the speaker route) when the
     * device has no proximity sensor at all. */
    /**
     * Is something other than the phone's own speaker/earpiece connected right now — Bluetooth earbuds
     * (A2DP), wired headphones, a hearing aid, USB audio? Asked of ALL output devices: the previous check
     * only looked at `availableCommunicationDevices`, where A2DP earbuds do not appear, so with Bluetooth
     * headphones on the router saw «nothing external» and forced the loudspeaker.
     */
    fun externalRouteActive(): Boolean {
        val am = audioManager ?: return false
        val all = runCatching { am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).map { it.type } }.getOrDefault(emptyList())
        val comm = runCatching { am.availableCommunicationDevices.map { it.type } }.getOrDefault(emptyList())
        return hasExternalAudioRoute(all) || hasExternalAudioRoute(comm)
    }

    fun start(player: MediaPlayer) {
        stop()
        this.player = player
        // Headphones/earbuds on: the note is plain media, played where the person already listens. No
        // communication mode, no forced device, no proximity switching, the screen stays on.
        if (externalRouteActive()) return
        audioManager?.let {
            // Bug fix (real-device, post-MODIFY_AUDIO_SETTINGS-permission-fix follow-up): now that
            // setMode() actually takes effect, blindly forcing MODE_IN_COMMUNICATION would step on
            // an ERI Telefono call already in MODE_IN_CALL/MODE_IN_COMMUNICATION if the owner plays a
            // voice note mid-call — [stop] would then hand the call's own mode back to whatever
            // this router saved, not necessarily what the call itself needs. Leaving the mode alone
            // in that case means [previousAudioMode] stays null, so [stop] later correctly does
            // nothing to it either (see that field's own doc).
            if (it.mode != AudioManager.MODE_IN_CALL && it.mode != AudioManager.MODE_IN_COMMUNICATION) {
                previousAudioMode = it.mode
                it.mode = AudioManager.MODE_IN_COMMUNICATION
            }
        }
        gate.reset()
        applyRoute(routeFor(near = false, externalRouteActive = false), smooth = false)
        val sensor = proximitySensor ?: return
        val mgr = sensorManager ?: return
        val l = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent) {
                val near = isNearProximity(event.values[0], sensor.maximumRange)
                Log.i(TAG, "onSensorChanged: near=$near")
                scheduleRoute(near)
            }

            override fun onAccuracyChanged(sensor: Sensor, accuracy: Int) = Unit
        }
        listener = l
        mgr.registerListener(l, sensor, SensorManager.SENSOR_DELAY_NORMAL)
    }

    /** Unregisters the listener AND releases the forced communication device — called whenever
     * playback stops for any reason (pause, completion, replaced by another bubble, screen
     * leaving composition): never leaves a listener registered, or a forced route active, with
     * nothing playing. Also restores `audioManager.mode` to whatever it was before [start] — the
     * mode change is scoped to this router's own "communication use case", so [start]/[stop] is
     * the single place that owns both ends of it.
     *
     * Also releases [screenOff] the same way: never leaves the screen stuck off/unresponsive
     * because playback ended or the screen left composition while the ear was still near. */
    fun stop() {
        listener?.let { sensorManager?.unregisterListener(it) }
        listener = null
        pendingSwitch?.let { handler.removeCallbacks(it) }
        pendingSwitch = null
        pendingFade.forEach { handler.removeCallbacks(it) }
        pendingFade = emptyList()
        runCatching { player?.setVolume(1f, 1f) }
        player = null
        currentRoute = null
        gate.reset()
        runCatching { audioManager?.clearCommunicationDevice() }
        previousAudioMode?.let { mode -> audioManager?.let { it.mode = mode } }
        previousAudioMode = null
        releaseScreenOff()
    }

    /** A sensor change, after a short wait that a flapping sensor cannot keep resetting forever: only
     * the LAST value within [NEAR_DEBOUNCE_MS]/[FAR_DEBOUNCE_MS] is applied. */
    private fun scheduleRoute(near: Boolean) {
        pendingSwitch?.let { handler.removeCallbacks(it) }
        val task = Runnable { onDebouncedProximity(near) }
        pendingSwitch = task
        handler.postDelayed(task, if (near) NEAR_DEBOUNCE_MS else FAR_DEBOUNCE_MS)
    }

    /** Volume to zero before [change], back to full in small steps after the route has settled. */
    private fun fadeAround(change: () -> Unit) {
        val p = player
        pendingFade.forEach { handler.removeCallbacks(it) }
        runCatching { p?.setVolume(0f, 0f) }
        change()
        val steps = fadeInSteps().mapIndexed { i, v ->
            Runnable { runCatching { p?.setVolume(v, v) } }.also {
                handler.postDelayed(it, ROUTE_SETTLE_MS + i * FADE_STEP_MS)
            }
        }
        pendingFade = steps
    }

    /** The decision is taken BEFORE any AudioManager call: on [ProximityAction.PauseAndRelease] the
     * callback pauses the player, which calls [stop] (clears the forced device, restores the mode,
     * releases the wake lock) — touching the route here as well would leave a forced device behind
     * with nothing playing. */
    private fun onDebouncedProximity(near: Boolean) {
        if (audioManager == null) return
        // ALL output devices, not just the communication ones: A2DP/BLE earbuds connected while the note is
        // already playing never appear in availableCommunicationDevices.
        val external = externalRouteActive()
        when (val action = gate.onDebouncedProximity(near, external)) {
            ProximityAction.PauseAndRelease -> onFarAfterNear()
            is ProximityAction.Apply -> applyRoute(action.route, smooth = true)
        }
    }

    /** True while the audio is on the earpiece (the ear is against the phone): the screen may be dark
     * by the proximity lock, which must not be mistaken for the app going to the background. */
    fun onEarpiece(): Boolean = currentRoute == EarpieceRoute.EARPIECE

    private fun applyRoute(route: EarpieceRoute, smooth: Boolean) {
        val manager = audioManager ?: return
        // Per setCommunicationDevice()'s own docs, the device passed in must come from
        // getAvailableCommunicationDevices() — not the general output-device list, which can
        // include devices that aren't valid communication-route targets.
        val devices = manager.availableCommunicationDevices
        if (!shouldSwitchRoute(currentRoute, route)) return
        currentRoute = route
        val target = when (route) {
            EarpieceRoute.EARPIECE -> devices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_EARPIECE }
            EarpieceRoute.SPEAKER -> devices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
            EarpieceRoute.DEFAULT -> null
        }
        val apply: () -> Unit = {
            if (target != null) {
                runCatching { manager.setCommunicationDevice(target) }
                    .onSuccess { success ->
                        Log.i(TAG, "setCommunicationDevice(${target.type}) -> $success, mode=${manager.mode}")
                    }
                    .onFailure { e ->
                        Log.i(TAG, "setCommunicationDevice(${target.type}) threw $e, mode=${manager.mode}")
                    }
            } else {
                runCatching { manager.clearCommunicationDevice() }
            }
        }
        if (smooth) fadeAround(apply) else apply()
        applyScreenOff(route)
    }

    private fun applyScreenOff(route: EarpieceRoute) {
        val pm = powerManager ?: return
        val supported = pm.isWakeLockLevelSupported(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK)
        if (mayHoldProximityScreenOff(route, supported, externalRouteActive())) {
            if (screenOff == null) {
                runCatching {
                    pm.newWakeLock(PowerManager.PROXIMITY_SCREEN_OFF_WAKE_LOCK, "eri:voicenote").also {
                        it.setReferenceCounted(false)
                        // Safety-net timeout, same reasoning as InCallActivity's own (scaled down
                        // to a voice note instead of a 3-hour call): stop() always releases this
                        // on its own, but if some future bug skipped that, this guarantees the
                        // screen cannot stay off forever.
                        it.acquire(10 * 60 * 1000L)
                    }
                }.onSuccess { screenOff = it }
            }
        } else {
            releaseScreenOff()
        }
    }

    private fun releaseScreenOff() {
        // Plain release(), not RELEASE_FLAG_WAIT_FOR_NO_PROXIMITY — same reasoning as
        // InCallActivity.proximity(false): that flag would keep the screen dark until the sensor
        // reports "far" again, leaving a black screen for seconds after playback has already
        // stopped (e.g. the phone is still against a cheek/pocket/case right as it ends), even
        // though there is nothing left to protect against an accidental touch for.
        runCatching { screenOff?.let { if (it.isHeld) it.release() } }
        screenOff = null
    }
}
