// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.ui.components.OrbMode
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.sin

enum class CallPhase { DIALING, INCOMING, ACTIVE, HOLD, ENDED }

/** The two voices of the in-call animation, 0..1: [you] (the microphone side) and [them]. */
data class TalkLevels(val you: Float, val them: Float)

/**
 * The in-call waveforms (SPEC §189.3) are a STYLISED animation, said so on
 * screen: Android gives no app the audio of a cellular call — not the uplink
 * (an AudioRecord during a call records silence for a normal app, the
 * VOICE_CALL source needs CAPTURE_AUDIO_OUTPUT, signature|privileged), not the
 * downlink (it does not go through the app mixer a Visualizer could see), and
 * not even as the default dialer. What IS real and drives it: the call phase
 * (ringing, active, hold, ended) and «mute».
 *
 * Within an active call two speakers take turns: segments of 1.4–4.4 s, each
 * held by one side with syllable-like bursts and short pauses, the other side
 * only back-channelling («mh», «sì») at a low level. Deterministic for a seed,
 * so it is unit-tested and a preview always looks the same.
 */
class TalkMotion(private val seed: Int = 7) {
    private fun hash(i: Int): Float {
        var x = i * 374761393 + seed * 668265263
        x = (x xor (x ushr 13)) * 1274126177
        x = x xor (x ushr 16)
        return (x and 0xFFFFFF) / 16777216f
    }

    /** The turn that holds time [t] (seconds from the start of the active phase): its index, start and length. */
    internal fun segment(t: Float): Triple<Int, Float, Float> {
        var i = 0
        var start = 0f
        while (true) {
            val len = 1.4f + 3f * hash(i)
            if (t < start + len || i > 100_000) return Triple(i, start, len)
            start += len; i++
        }
    }

    /** Who holds turn [i]: alternating, with a rare «same speaker goes on». */
    internal fun remoteSpeaks(i: Int): Boolean {
        var who = true // the other side usually answers first
        for (k in 1..i) if (hash(k + 50_000) > 0.18f) who = !who
        return who
    }

    /** A speech-like envelope: bursts of ~4–6 Hz with gaps, fading in and out at the ends of the turn. */
    private fun voice(t: Float, local: Float, len: Float, salt: Int): Float {
        val edge = (minOf(local, len - local) / 0.25f).coerceIn(0f, 1f)
        val syll = abs(sin(2f * PI.toFloat() * (4.2f + hash(salt) * 1.6f) * t))
        val phrase = 0.55f + 0.45f * sin(2f * PI.toFloat() * 0.7f * t + hash(salt + 1) * 6f)
        val gap = if (sin(2f * PI.toFloat() * 1.1f * t + salt) > 0.82f) 0.15f else 1f
        return (syll * phrase * gap * edge).coerceIn(0f, 1f)
    }

    fun levels(phase: CallPhase, t: Float, muted: Boolean): TalkLevels = when (phase) {
        CallPhase.ENDED, CallPhase.HOLD -> TalkLevels(0f, 0f)
        // the Italian/European ringback: 425 Hz, 1 s on, 4 s off — a soft pulse on their side
        CallPhase.DIALING -> TalkLevels(0f, if (t % 5f < 1f) 0.35f + 0.1f * sin(PI.toFloat() * (t % 5f)) else 0.04f)
        // ringing: both still, a heartbeat on their side
        CallPhase.INCOMING -> TalkLevels(0f, 0.25f * max(0f, sin(2f * PI.toFloat() * 1.2f * t)))
        CallPhase.ACTIVE -> {
            val (i, start, len) = segment(t)
            val local = t - start
            val main = voice(t, local, len, i)
            // §189.32: the listener's «mh», «sì» stay visible (was 0.12, half the turns flat)
            val back = 0.08f + 0.18f * voice(t * 0.6f, local, len, i + 999)
            val remote = remoteSpeaks(i)
            val you = if (remote) back else main
            val them = if (remote) main else back
            TalkLevels(if (muted) 0f else you, them)
        }
    }
}

/**
 * The bars of a live waveform (as the iPhone's), newest on the right: one
 * sample every [stepSeconds], [size] bars. Pure, allocation-free after start.
 */
class LevelHistory(val size: Int = 48, private val stepSeconds: Float = 0.06f) {
    private val bars = FloatArray(size)
    private var head = 0
    private var acc = 0f
    private var peak = 0f

    /** Feeds [dt] seconds at [level]; returns true when a new bar was added. */
    fun advance(dt: Float, level: Float): Boolean {
        peak = max(peak, level.coerceIn(0f, 1f))
        acc += dt
        if (acc < stepSeconds) return false
        acc -= stepSeconds
        if (acc > stepSeconds) acc = 0f // after a long pause, do not replay
        bars[head] = peak
        head = (head + 1) % size
        peak = 0f
        return true
    }

    /** Bar [i], 0 = oldest. */
    operator fun get(i: Int): Float = bars[(head + i) % size]
}

/**
 * §189.34: the call's live voice meter, Dynamic-Island style — [n] bars **fixed in place**,
 * only their height follows the level. [LevelHistory] scrolled newest-right, which read as a
 * lateral motion (reported as motion sickness); this one never shifts a bar's position.
 * Each bar eases toward the current level with its own small phase offset, so they rise and
 * fall together but not in perfect lockstep — organic without ever translating sideways.
 */
class LevelBars(val n: Int = 5, seed: Int = 0) {
    private val heights = FloatArray(n)
    private val phase = FloatArray(n) { i -> ((i * 37 + seed * 101) % 100) / 100f }

    /** Feeds [dt] seconds at [level] (0..1) and the shared clock [t] (seconds); quick to rise, slower to fall. */
    fun advance(dt: Float, level: Float, t: Float) {
        val lv = level.coerceIn(0f, 1f)
        for (i in 0 until n) {
            val wobble = 0.55f + 0.45f * sin(2f * PI.toFloat() * (0.9f + 0.15f * i) * t + phase[i] * 2f * PI.toFloat())
            val target = (lv * wobble).coerceIn(0f, 1f)
            val rate = if (target > heights[i]) 18f else 6f
            heights[i] += (target - heights[i]) * (1f - kotlin.math.exp(-rate * dt))
        }
    }

    /** Bar [i]'s current height, 0..1. Its position never depends on time or history. */
    operator fun get(i: Int): Float = heights[i]
}

/** The orb follows the voice that is speaking: theirs = SPEAKING (lilac), yours = LISTENING (amber). */
object InCallOrb {
    fun remoteDominant(l: TalkLevels, wasRemote: Boolean): Boolean = when {
        l.them > l.you + 0.15f -> true
        l.you > l.them + 0.15f -> false
        else -> wasRemote
    }
}

/**
 * DESIGN.md §3 "In chiamata": the ERI orb's mode during a call — `thinking` while
 * ringing/connecting, `idle` on hold or muted, otherwise `speaking`/`listening` with
 * [InCallOrb.remoteDominant] — but only when [metering] ("Orb con le voci vere") is on;
 * off (the default), the spec's own fallback applies: thinking while ringing, idle otherwise.
 */
fun inCallOrbMode(phase: CallPhase, muted: Boolean, metering: Boolean, remoteDominant: Boolean): OrbMode = when {
    phase == CallPhase.DIALING || phase == CallPhase.INCOMING -> OrbMode.THINKING
    phase == CallPhase.HOLD || muted -> OrbMode.IDLE
    phase == CallPhase.ACTIVE && metering -> if (remoteDominant) OrbMode.SPEAKING else OrbMode.LISTENING
    else -> OrbMode.IDLE
}
