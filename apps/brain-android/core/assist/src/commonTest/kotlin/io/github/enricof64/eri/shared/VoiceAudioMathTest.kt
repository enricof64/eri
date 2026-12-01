// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.AppleAudioNotifications
import io.github.enricof64.eri.shared.assist.voice.AudioSystemEvent
import io.github.enricof64.eri.shared.assist.voice.FrameChunker
import io.github.enricof64.eri.shared.assist.voice.OutputLevelTimeline
import io.github.enricof64.eri.shared.assist.voice.PlaybackReserve
import io.github.enricof64.eri.shared.assist.voice.VoiceChatState
import io.github.enricof64.eri.shared.assist.voice.VoiceOrbMode
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.assist.voice.orb
import io.github.enricof64.eri.shared.assist.voice.pcm16ToFloat
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class VoiceAudioMathTest {
    @Test fun pcm16ToFloatIsSignedLittleEndian() {
        val f = pcm16ToFloat(byteArrayOf(0x00, 0x40, 0x00, 0xC0.toByte(), 0xFF.toByte(), 0x7F))
        assertEquals(0.5f, f[0]); assertEquals(-0.5f, f[1]); assertTrue(f[2] < 1f && f[2] > 0.999f)
        assertEquals(0, pcm16ToFloat(ByteArray(1)).size)
    }

    @Test fun chunkerCutsExactFramesAcrossBlocks() {
        val c = FrameChunker(512)
        val frames = mutableListOf<ShortArray>()
        var next = 0
        // blocks of 341 (a 48 kHz tap of 1024 frames resampled to 16 kHz): never aligned with 512
        repeat(10) {
            c.push(ShortArray(341) { (next++).toShort() }) { frames += it }
        }
        assertEquals(6, frames.size)                       // 3410 / 512
        assertEquals(3410 - 6 * 512, c.buffered)
        assertTrue(frames.all { it.size == 512 })
        // the stream is continuous: sample i is i
        frames.forEachIndexed { k, fr -> for (i in fr.indices) assertEquals((k * 512 + i).toShort(), fr[i]) }
    }

    @Test fun chunkerFramesAreIndependentCopies() {
        val c = FrameChunker(4)
        val out = mutableListOf<ShortArray>()
        c.push(shortArrayOf(1, 2, 3, 4, 5, 6, 7, 8)) { out += it }
        assertEquals(listOf<Short>(1, 2, 3, 4), out[0].toList())
        assertEquals(listOf<Short>(5, 6, 7, 8), out[1].toList())
    }

    @Test fun chunkerHonoursCountAndReset() {
        val c = FrameChunker(4)
        val out = mutableListOf<ShortArray>()
        c.push(shortArrayOf(1, 2, 3, 99, 99), 3) { out += it }
        assertEquals(3, c.buffered); assertTrue(out.isEmpty())
        c.reset()
        assertEquals(0, c.buffered)
    }

    @Test fun levelFollowsTheFramesPlayed() {
        val t = OutputLevelTimeline()
        val loud = ShortArray(960) { if (it % 2 == 0) 12000 else -12000 }   // 40 ms at 24 kHz
        val quiet = ShortArray(960)
        t.add(loud, 24_000); t.add(quiet, 24_000); t.add(loud, 24_000)
        assertEquals(2880, t.queuedFrames.toInt())
        assertTrue(t.level(100) > 0.5f)          // inside the first window
        assertEquals(0f, t.level(1200))          // the silent window
        assertTrue(t.level(2000) > 0.5f)         // the last one
        assertEquals(0f, t.level(2880))          // all played
        t.clear()
        assertEquals(0, t.queuedFrames.toInt())
    }

    @Test fun reserveWaitsThenPlaysThenRebuffers() {
        val r = PlaybackReserve { 24_000 }
        val ms = 24L
        assertFalse(r.shouldStart(0, ending = true))                 // nothing to play
        assertFalse(r.shouldStart(400 * ms, ending = false))         // 400 ms < 450
        assertTrue(r.shouldStart(450 * ms, ending = false))
        assertTrue(r.shouldStart(50 * ms, ending = true))            // the end of the answer plays what there is
        assertFalse(r.shouldPause(10, ending = false))
        assertTrue(r.shouldPause(0, ending = false)); assertTrue(r.rebuffering)
        assertEquals(1, r.underruns)
        assertFalse(r.shouldStart(299 * ms, ending = false))          // after a gap: 300 ms
        assertTrue(r.shouldStart(300 * ms, ending = false))
        r.onStarted(); assertFalse(r.rebuffering)
        assertFalse(r.shouldPause(0, ending = true))                  // the end is not a gap
    }

    @Test fun phasesMapToTheOrbLikeTheAndroidPill() {
        assertEquals(VoiceOrbMode.LISTENING, VoicePhase.HEARING.orb())
        assertEquals(VoiceOrbMode.LISTENING, VoicePhase.LISTENING.orb())
        assertEquals(VoiceOrbMode.THINKING, VoicePhase.CONNECTING.orb())
        assertEquals(VoiceOrbMode.THINKING, VoicePhase.CONFIRMING.orb())
        assertEquals(VoiceOrbMode.SPEAKING, VoicePhase.SPEAKING.orb())
        assertEquals(VoiceOrbMode.ERROR, VoicePhase.ERROR.orb())
        assertEquals(VoiceOrbMode.IDLE, VoicePhase.IDLE.orb())
        VoicePhase.entries.forEach { it.orb() }                       // total: a new phase breaks the build
    }

    @Test fun anInterruptionHoldsTheOrbIdle() {
        val s = VoiceChatState(voice = VoiceState(phase = VoicePhase.SPEAKING, inputLevel = 0.4f))
        assertEquals(VoiceOrbMode.SPEAKING, s.orb)
        assertEquals(0.4f, s.inputLevel)
        assertEquals(VoiceOrbMode.IDLE, s.copy(interrupted = true).orb)
    }

    @Test fun appleNotificationsMapToSystemEvents() {
        assertEquals(AudioSystemEvent.Interrupted, AppleAudioNotifications.interruption(1, 0))
        assertEquals(AudioSystemEvent.Resumed(true), AppleAudioNotifications.interruption(2, 1))
        assertEquals(AudioSystemEvent.Resumed(false), AppleAudioNotifications.interruption(2, 0))
        assertNull(AppleAudioNotifications.interruption(9, 0))
        assertEquals(AudioSystemEvent.RouteLost, AppleAudioNotifications.routeChange(2))   // headphones unplugged
        assertNull(AppleAudioNotifications.routeChange(1))                                  // a new device
        assertNull(AppleAudioNotifications.routeChange(3))                                  // category change
    }
}
