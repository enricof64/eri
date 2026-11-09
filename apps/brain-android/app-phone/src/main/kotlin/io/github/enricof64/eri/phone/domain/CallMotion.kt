package io.github.enricof64.eri.phone.domain

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

/**
 * p2.8 (SPEC §189.30): the motion rules of the call screens, pure so they are unit-tested.
 * The screens only render them, and with «Rimuovi animazioni» on (animator scale 0) they use
 * none of the moving parts: the orb stands still and the swipe still works, without springs.
 */
object RingPulse {
    /** One ring cycle: «drin-drin», then a pause — the rhythm of a ringing phone. */
    const val CYCLE_MS = 2_000L
    private const val BEAT_MS = 400L
    private const val SECOND_AT_MS = 520L

    /** 0..1: how much the incoming-call orb swells at [ms] since the ringing started. */
    fun at(ms: Long): Float {
        val t = ((ms % CYCLE_MS) + CYCLE_MS) % CYCLE_MS
        val local = when {
            t < BEAT_MS -> t
            t in SECOND_AT_MS until SECOND_AT_MS + BEAT_MS -> t - SECOND_AT_MS
            else -> return 0f
        }
        return sin(PI * local / BEAT_MS).toFloat().coerceIn(0f, 1f)
    }
}

/** Swipe to answer: the thumb travels -1 (decline) .. +1 (answer) of its track. */
object SwipeAnswer {
    const val THRESHOLD = 0.6f

    enum class Outcome { NONE, ANSWER, DECLINE }

    fun outcome(fraction: Float): Outcome = when {
        fraction >= THRESHOLD -> Outcome.ANSWER
        fraction <= -THRESHOLD -> Outcome.DECLINE
        else -> Outcome.NONE
    }

    /** The thumb just crossed a threshold, either way: one haptic tick (never a buzz per pixel). */
    fun crossed(before: Float, after: Float): Boolean = outcome(before) != outcome(after)

    /** Drag in px → fraction of a track of [halfWidthPx] each side, clamped. */
    fun fraction(offsetPx: Float, halfWidthPx: Float): Float =
        if (halfWidthPx <= 0f) 0f else (offsetPx / halfWidthPx).coerceIn(-1f, 1f)

    /** How far toward the colour of the action the track tints (0 at rest, 1 at the threshold). */
    fun tint(fraction: Float): Float = (abs(fraction) / THRESHOLD).coerceIn(0f, 1f)
}

/**
 * Where a call was started on screen, so the call screen grows out of it: the orb out of the
 * keypad's call button, the header avatar out of the contact's avatar. The places are recorded
 * as the screens lay out ([record], window pixels, keyed «keypad» or the contact's name),
 * [arm]ed when the call is placed, and [take]n once by the call screen within [TTL_MS]
 * (the call screen is another activity, started by Telecom: no shared composition).
 */
object CallOrigin {
    const val KEYPAD = "keypad"
    const val TTL_MS = 8_000L
    private const val MAX = 64

    enum class Kind { BUTTON, AVATAR }

    data class Mark(val kind: Kind, val centerX: Float, val centerY: Float, val sizePx: Float, val atMillis: Long = 0)

    private val seen = object : LinkedHashMap<String, Mark>(16, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Mark>?) = size > MAX
    }
    @Volatile private var armed: Mark? = null

    @Synchronized fun record(key: String, kind: Kind, centerX: Float, centerY: Float, sizePx: Float) {
        if (key.isBlank() || sizePx <= 0f) return
        seen[key] = Mark(kind, centerX, centerY, sizePx)
    }

    /** The call to [key] was just placed: its last place on screen becomes the entry. */
    @Synchronized fun arm(key: String?, now: Long) {
        armed = key?.let { seen[it] }?.copy(atMillis = now)
    }

    /** The armed entry, once; a stale one (a call that never reached the screen) is dropped. */
    @Synchronized fun take(now: Long): Mark? {
        val m = armed ?: return null
        armed = null
        return m.takeIf { now - it.atMillis in 0..TTL_MS }
    }

    /** The scale the moving element starts at: the origin's size over the target's. */
    fun startScale(m: Mark?, targetPx: Float): Float =
        if (m == null || targetPx <= 0f) 1f else (m.sizePx / targetPx).coerceIn(0.1f, 1f)

    @Synchronized internal fun clear() { seen.clear(); armed = null }
}
