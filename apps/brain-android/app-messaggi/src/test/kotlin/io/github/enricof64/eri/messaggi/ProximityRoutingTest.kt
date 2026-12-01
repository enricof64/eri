// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import android.media.AudioDeviceInfo
import io.github.enricof64.eri.messaggi.data.EarpieceRoute
import io.github.enricof64.eri.messaggi.data.ProximityAction
import io.github.enricof64.eri.messaggi.data.ProximityGate
import io.github.enricof64.eri.messaggi.data.FADE_STEPS
import io.github.enricof64.eri.messaggi.data.fadeInSteps
import io.github.enricof64.eri.messaggi.data.playbackUsage
import io.github.enricof64.eri.messaggi.data.shouldSwitchRoute
import io.github.enricof64.eri.messaggi.data.hasExternalAudioRoute
import io.github.enricof64.eri.messaggi.data.isNearProximity
import io.github.enricof64.eri.messaggi.data.routeFor
import io.github.enricof64.eri.messaggi.data.shouldHoldScreenOffLock
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * [ProximityEarpieceRouter][io.github.enricof64.eri.messaggi.data.ProximityEarpieceRouter]
 * itself needs a real [android.hardware.SensorManager]/[android.media.AudioManager]/
 * [android.os.PowerManager] and isn't worth a Robolectric dependency just for this — so the
 * decisions it makes are pulled out as pure functions over plain ints/floats/enums (never a real
 * [AudioDeviceInfo] or [android.os.PowerManager.WakeLock], which can't be constructed
 * off-device) and tested directly here.
 */
class ProximityRoutingTest {

    // --- isNearProximity: AOSP's own "< 5cm, capped at the sensor's own max" rule ---

    @Test fun nearOnABinarySensorWhoseMaxIsTheNearValue() {
        assertTrue(isNearProximity(distanceCm = 0f, sensorMaximumRange = 5f))
    }

    @Test fun farAtExactlyTheSensorsMaximumRange() {
        assertFalse(isNearProximity(distanceCm = 5f, sensorMaximumRange = 5f))
    }

    @Test fun nearOnAWideRangeSensorBelowTheFiveCmCap() {
        assertTrue(isNearProximity(distanceCm = 3f, sensorMaximumRange = 8f))
    }

    @Test fun farOnAWideRangeSensorAboveTheFiveCmCap() {
        assertFalse(isNearProximity(distanceCm = 8f, sensorMaximumRange = 8f))
    }

    // --- hasExternalAudioRoute ---

    @Test fun noExternalRouteWithOnlyBuiltInDevices() {
        assertFalse(
            hasExternalAudioRoute(
                listOf(AudioDeviceInfo.TYPE_BUILTIN_EARPIECE, AudioDeviceInfo.TYPE_BUILTIN_SPEAKER),
            ),
        )
    }

    @Test fun wiredHeadsetCountsAsExternal() {
        assertTrue(
            hasExternalAudioRoute(
                listOf(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, AudioDeviceInfo.TYPE_WIRED_HEADSET),
            ),
        )
    }

    @Test fun bluetoothA2dpCountsAsExternal() {
        assertTrue(
            hasExternalAudioRoute(
                listOf(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, AudioDeviceInfo.TYPE_BLUETOOTH_A2DP),
            ),
        )
    }

    /** A paired car kit/hands-free device reports `TYPE_BLUETOOTH_SCO` as soon as it is
     * connected — long before (or without) any call/SCO audio actually using it. Counting it as
     * "external" would permanently disable the feature for anyone with a car paired, which is
     * worse than the rare case this is meant to protect (an active SCO call route). */
    @Test fun bluetoothScoAloneDoesNotCountAsExternal() {
        assertFalse(
            hasExternalAudioRoute(
                listOf(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, AudioDeviceInfo.TYPE_BLUETOOTH_SCO),
            ),
        )
    }

    // --- routeFor: the four combinations ---

    @Test fun nearAndNoExternalRouteGoesToEarpiece() {
        assertEquals(EarpieceRoute.EARPIECE, routeFor(near = true, externalRouteActive = false))
    }

    @Test fun farAndNoExternalRouteGoesToSpeaker() {
        assertEquals(EarpieceRoute.SPEAKER, routeFor(near = false, externalRouteActive = false))
    }

    @Test fun nearWithAnExternalRouteLeavesItAlone() {
        assertEquals(EarpieceRoute.DEFAULT, routeFor(near = true, externalRouteActive = true))
    }

    @Test fun farWithAnExternalRouteLeavesItAlone() {
        assertEquals(EarpieceRoute.DEFAULT, routeFor(near = false, externalRouteActive = true))
    }

    // --- shouldHoldScreenOffLock: gates on the ROUTE (mirrors InCallActivity's own
    // AudioRoute.EARPIECE gate), not on bare "near", so a hand over the sensor while an external
    // route is active never blanks the screen. ---

    @Test fun holdsTheLockWhenRoutedToEarpieceAndLevelSupported() {
        assertTrue(shouldHoldScreenOffLock(route = EarpieceRoute.EARPIECE, levelSupported = true))
    }

    @Test fun neverHoldsTheLockWhenTheWakeLockLevelIsUnsupported() {
        assertFalse(shouldHoldScreenOffLock(route = EarpieceRoute.EARPIECE, levelSupported = false))
    }

    @Test fun doesNotHoldTheLockWhenRoutedToSpeaker() {
        assertFalse(shouldHoldScreenOffLock(route = EarpieceRoute.SPEAKER, levelSupported = true))
    }

    @Test fun doesNotHoldTheLockWhenAnExternalRouteLeftItAtDefault() {
        assertFalse(shouldHoldScreenOffLock(route = EarpieceRoute.DEFAULT, levelSupported = true))
    }

    // --- headphones, smooth switching (SPEC §196) ---

    @Test fun bluetoothEarbudsAndWiredHeadphonesAreExternalRoutes() {
        assertTrue(hasExternalAudioRoute(listOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP)))
        assertTrue(hasExternalAudioRoute(listOf(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, AudioDeviceInfo.TYPE_WIRED_HEADPHONES)))
        assertFalse(hasExternalAudioRoute(listOf(AudioDeviceInfo.TYPE_BUILTIN_SPEAKER, AudioDeviceInfo.TYPE_BUILTIN_EARPIECE)))
    }

    @Test fun withAnExternalRouteTheNoteIsPlainMedia() {
        assertEquals(android.media.AudioAttributes.USAGE_MEDIA, playbackUsage(externalRoute = true))
        assertEquals(android.media.AudioAttributes.USAGE_VOICE_COMMUNICATION, playbackUsage(externalRoute = false))
    }

    @Test fun aRouteIsOnlySwitchedWhenItActuallyChanges() {
        assertTrue(shouldSwitchRoute(null, EarpieceRoute.SPEAKER))
        assertTrue(shouldSwitchRoute(EarpieceRoute.SPEAKER, EarpieceRoute.EARPIECE))
        assertFalse(shouldSwitchRoute(EarpieceRoute.EARPIECE, EarpieceRoute.EARPIECE))
    }

    @Test fun theFadeInIsAscendingNeverSilentAndEndsAtFullVolume() {
        val steps = fadeInSteps()
        assertEquals(FADE_STEPS, steps.size)
        assertEquals(1.0f, steps.last())
        assertTrue(steps.first() > 0f)
        assertEquals(steps, steps.sorted())
        assertEquals(listOf(1.0f), fadeInSteps(0))        // never an empty or divide-by-zero fade
    }

    // --- ProximityGate: ear -> away pauses (WhatsApp), never on a stray first FAR ---

    @Test fun theFirstFarAfterRegistrationNeverPauses() {
        val g = ProximityGate()
        assertEquals(ProximityAction.Apply(EarpieceRoute.SPEAKER), g.onDebouncedProximity(near = false, externalRouteActive = false))
    }

    @Test fun nearGoesToTheEarpiece() {
        assertEquals(ProximityAction.Apply(EarpieceRoute.EARPIECE), ProximityGate().onDebouncedProximity(near = true, externalRouteActive = false))
    }

    @Test fun farAfterNearPausesOnceThenIsDisarmed() {
        val g = ProximityGate()
        g.onDebouncedProximity(near = true, externalRouteActive = false)
        assertEquals(ProximityAction.PauseAndRelease, g.onDebouncedProximity(near = false, externalRouteActive = false))
        assertEquals(ProximityAction.Apply(EarpieceRoute.SPEAKER), g.onDebouncedProximity(near = false, externalRouteActive = false))
    }

    @Test fun repeatedNearKeepsItArmed() {
        val g = ProximityGate()
        g.onDebouncedProximity(near = true, externalRouteActive = false)
        g.onDebouncedProximity(near = true, externalRouteActive = false)
        assertEquals(ProximityAction.PauseAndRelease, g.onDebouncedProximity(near = false, externalRouteActive = false))
    }

    @Test fun anExternalRouteIgnoresProximityAndNeverArms() {
        val g = ProximityGate()
        assertEquals(ProximityAction.Apply(EarpieceRoute.DEFAULT), g.onDebouncedProximity(near = true, externalRouteActive = true))
        assertEquals(ProximityAction.Apply(EarpieceRoute.DEFAULT), g.onDebouncedProximity(near = false, externalRouteActive = true))
    }

    @Test fun aHeadsetPluggedWhileNearDisarms() {
        val g = ProximityGate()
        g.onDebouncedProximity(near = true, externalRouteActive = false)
        g.onDebouncedProximity(near = true, externalRouteActive = true)
        assertEquals(ProximityAction.Apply(EarpieceRoute.SPEAKER), g.onDebouncedProximity(near = false, externalRouteActive = false))
    }

    @Test fun resetDisarms() {
        val g = ProximityGate()
        g.onDebouncedProximity(near = true, externalRouteActive = false)
        g.reset()
        assertEquals(ProximityAction.Apply(EarpieceRoute.SPEAKER), g.onDebouncedProximity(near = false, externalRouteActive = false))
    }
}
