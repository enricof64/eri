package io.github.enricof64.eri.messaggi.data

import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.MediaPlayer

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
 * WhatsApp-style "bring the phone to your ear and it switches off loudspeaker" for voice-note
 * playback (see [io.github.enricof64.eri.messaggi.ui.AudioPlaybackController]) — audio routing
 * only, no screen dimming (that needs a proximity wake lock, which is finicky/partially
 * deprecated and out of scope here; only the routing was asked for).
 *
 * Needs no runtime permission: [Sensor.TYPE_PROXIMITY] is a normal sensor.
 *
 * [start] is idempotent — calling it again (e.g. pause → resume on the same bubble) always
 * unregisters first, so the listener is never registered twice for one playback.
 */
class ProximityEarpieceRouter(context: Context) {
    private val sensorManager = context.getSystemService(SensorManager::class.java)
    private val audioManager = context.getSystemService(AudioManager::class.java)
    private val proximitySensor = sensorManager?.getDefaultSensor(Sensor.TYPE_PROXIMITY)

    private var listener: SensorEventListener? = null

    /** Registers the proximity listener for [player] and immediately forces the speaker route —
     * [MediaPlayer] with `USAGE_VOICE_COMMUNICATION` otherwise defaults to the earpiece with no
     * external route present (AOSP's own in-call strategy), which is the exact inverse of the
     * loudspeaker-by-default behaviour this feature must preserve until the ear actually gets
     * close. No-ops (but still applies the speaker route) when the device has no proximity
     * sensor at all. */
    fun start(player: MediaPlayer) {
        stop()
        applyRoute(near = false, player = player)
        val sensor = proximitySensor ?: return
        val mgr = sensorManager ?: return
        val l = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent) {
                val near = isNearProximity(event.values[0], sensor.maximumRange)
                applyRoute(near, player)
            }

            override fun onAccuracyChanged(sensor: Sensor, accuracy: Int) = Unit
        }
        listener = l
        mgr.registerListener(l, sensor, SensorManager.SENSOR_DELAY_NORMAL)
    }

    /** Unregisters the listener — called whenever playback stops for any reason (pause,
     * completion, replaced by another bubble, screen leaving composition): never leaves a
     * listener registered with nothing playing. */
    fun stop() {
        listener?.let { sensorManager?.unregisterListener(it) }
        listener = null
    }

    private fun applyRoute(near: Boolean, player: MediaPlayer) {
        val devices = audioManager?.getDevices(AudioManager.GET_DEVICES_OUTPUTS) ?: return
        val external = hasExternalAudioRoute(devices.map { it.type })
        val target = when (routeFor(near, external)) {
            EarpieceRoute.EARPIECE -> devices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_EARPIECE }
            EarpieceRoute.SPEAKER -> devices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
            EarpieceRoute.DEFAULT -> null
        }
        runCatching { player.setPreferredDevice(target) }
    }
}
