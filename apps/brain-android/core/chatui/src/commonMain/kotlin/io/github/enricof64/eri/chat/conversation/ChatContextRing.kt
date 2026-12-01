// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.history.ChatContext
import io.github.enricof64.eri.ui.components.ContextLevel
import io.github.enricof64.eri.ui.components.ContextRingMath
import kotlin.math.roundToInt

/** Colour band of the context ring: green, amber, red (the shared ring's bands). */
typealias ChatContextLevel = ContextLevel

/** Why «Condensa ora» did not condense (SPEC §34.2 error codes). */
enum class CondenseError { NOTHING_TO_CONDENSE, BUSY, READ_ONLY, FAILED }

/**
 * The pure logic of ERI Chat's context ring (SPEC §34.4): colour band, arc,
 * numbers in the user's locale («12,4k»), error codes. Unit-tested without
 * Android. The bands are the shared ring's ([ContextRingMath], same rules as
 * the web): green < 50 %, amber, red from where the server condenses
 * ([ChatContext.condenseAt], 75 % when it sends nonsense).
 */
object ChatContextRing {
    /** Amber from here (percent). */
    const val MID_FROM = ContextRingMath.MID_FROM

    /** Where red starts, in percent: the server's threshold (default 75 %). */
    fun highFrom(condenseAt: Double): Double =
        (condenseAt.takeIf { it > 0 && it <= 1 } ?: ChatContext.DEFAULT_CONDENSE_AT) * 100

    /** Red from the server's own threshold (default 75 %). */
    fun level(percent: Double?, condenseAt: Double = ChatContext.DEFAULT_CONDENSE_AT): ChatContextLevel =
        ContextRingMath.level(percent, highFrom(condenseAt))

    fun level(ctx: ChatContext): ChatContextLevel = level(ctx.pct, ctx.condenseAt)

    /** The arc to draw, 0..1. */
    fun fraction(percent: Double?): Float = ContextRingMath.fraction(percent)

    /** 38.6 → «39», 0.3 → «<1» (something is used), null → «?». */
    fun percentText(percent: Double?): String = when {
        percent == null -> "?"
        percent > 0 && percent < 1 -> "<1"
        else -> percent.roundToInt().coerceIn(0, 100).toString()
    }

    /** 0.75 → 75. */
    fun thresholdPercent(condenseAt: Double): Int = (condenseAt * 100).roundToInt()

    /**
     * Token counts the way people say them, with the decimal separator of the language ([decimalComma]): 950 → «950»,
     * 12 400 → «12,4k» (it) / «12.4k» (en), 32 768 → «32k» (a window in
     * binary thousands), 200 000 → «200k», 1 200 000 → «1,2M».
     */
    fun tokens(n: Long, decimalComma: Boolean): String {
        fun one(v: Double): String {
            // one decimal at most, none when it is .0 (12.0 -> «12»), the separator of the language
            val tenths = (v * 10).roundToInt()
            val whole = tenths / 10
            val frac = tenths % 10
            val grouped = if (whole >= 1_000) whole.toString().let { it.dropLast(3) + (if (decimalComma) "." else ",") + it.takeLast(3) } else whole.toString()
            return if (frac == 0) grouped else grouped + (if (decimalComma) "," else ".") + frac
        }
        return when {
            n < 1_000 -> n.coerceAtLeast(0).toString()
            n % 1_024 == 0L && n < 1_048_576 -> "${n / 1_024}k"
            n < 1_000_000 -> one(n / 1_000.0) + "k"
            else -> one(n / 1_000_000.0) + "M"
        }
    }

    /** A server error code of «Condensa ora»; null = not one of ours (use the generic text). */
    fun errorOf(code: String?): CondenseError? = when (code) {
        "context.nothing_to_condense" -> CondenseError.NOTHING_TO_CONDENSE
        "context.busy" -> CondenseError.BUSY
        "history.read_only" -> CondenseError.READ_ONLY
        "context.condense_failed" -> CondenseError.FAILED
        else -> null
    }

    private fun round1(v: Double): Double = (v * 10).roundToInt() / 10.0
}
