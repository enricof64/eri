// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.graphics.Color
import io.github.enricof64.eri.messaggi.R
import kotlin.math.pow
import io.github.enricof64.eri.messaggi.resources.*
import org.jetbrains.compose.resources.StringResource

/**
 * Colours of the OUTGOING chat bubbles (SPEC §411). Pure data + two small functions, so adding a
 * preset is one more entry in [ChatColorPresets.all] and nothing else; incoming bubbles always keep
 * the theme's neutral surface (`s1`/`t1`).
 *
 * A tone is a bubble background plus the text colour on it, per theme, as ARGB longs (not [Color]),
 * so the WCAG contrast test needs no Compose runtime. [ChatColorPresets.PASTEL] is the Orb palette
 * (aqua, amber and lilac of `BrainColors`, read-only here) kept only in cool/earthy, low-saturation
 * versions (no pinks, peaches or candy tones), plus dusty blue, slate, sage and steel; the room id picks the tone.
 */
data class BubbleTone(val bgLight: Long, val fgLight: Long, val bgDark: Long, val fgDark: Long) {
    fun bg(dark: Boolean) = Color(if (dark) bgDark else bgLight)
    fun fg(dark: Boolean) = Color(if (dark) fgDark else fgLight)
}

/**
 * The quietest solid colour between [bg] and [fg] that still reads at 4.5:1 on [bg] (WCAG AA, small text).
 * Replaces `fg` at 60 % alpha, which measured 3.1 to 4.2:1 on some presets. Opaque ARGB in and out.
 */
fun metaColor(bg: Long, fg: Long): Long {
    fun mix(w: Double): Long {
        fun ch(shift: Int): Long {
            val f = ((fg shr shift) and 0xFF).toDouble()
            val b = ((bg shr shift) and 0xFF).toDouble()
            return Math.round(f * w + b * (1 - w)).coerceIn(0, 255)
        }
        return 0xFF000000L or (ch(16) shl 16) or (ch(8) shl 8) or ch(0)
    }
    var w = 0.7
    while (w < 1.0) {
        val m = mix(w)
        if (contrastRatio(m, bg) >= 4.5) return m
        w += 0.02
    }
    return fg or 0xFF000000L
}

data class ChatColorPreset(
    val id: String,
    val nameRes: StringResource,
    /** Empty = «Minimal»: use the theme's own `t1` bubble with `bg` text (today's look). */
    val tones: List<BubbleTone>,
) {
    /** The tone of [roomId]: stable (same id, same tone, forever) and spread by a plain hash. */
    fun toneFor(roomId: String): BubbleTone? =
        if (tones.isEmpty()) null else tones[Math.floorMod(roomId.hashCode(), tones.size)]
}

object ChatColorPresets {
    private const val INK = 0xFF1B1C20L
    private const val PAPER = 0xFFEEEEF0L

    val PASTEL = ChatColorPreset(
        "pastel", Res.string.chat_colors_pastel,
        listOf(
            BubbleTone(0xFFCDE6E2, INK, 0xFF1E4A44, PAPER), // teal (Orb aqua)
            BubbleTone(0xFFCFE0EE, INK, 0xFF28425C, PAPER), // dusty blue
            BubbleTone(0xFFD2D9E8, INK, 0xFF33405E, PAPER), // slate blue
            BubbleTone(0xFFD6E4D4, INK, 0xFF2F4A33, PAPER), // sage
            BubbleTone(0xFFDDE3E8, INK, 0xFF36424C, PAPER), // steel grey-blue
            BubbleTone(0xFFE8E0CE, INK, 0xFF4D4430, PAPER), // sand (Orb amber, muted)
            BubbleTone(0xFFD9DCEF, INK, 0xFF363A66, PAPER), // muted indigo (Orb lilac, cooled)
        ),
    )
    val LEAF = ChatColorPreset("leaf", Res.string.chat_colors_leaf, listOf(BubbleTone(0xFFDCF8C6, 0xFF111B21, 0xFF005C4B, 0xFFE9EDEF)))
    // A bright blue (#0B84FE) gives only 3.9:1 with white text, below AA: a slightly deeper blue.
    val OCEAN = ChatColorPreset("ocean", Res.string.chat_colors_ocean, listOf(BubbleTone(0xFF0A66C2, 0xFFFFFFFF, 0xFF0A66C2, 0xFFFFFFFF)))
    val MINIMAL = ChatColorPreset("minimal", Res.string.chat_colors_minimal, emptyList())
    val SALVIA = ChatColorPreset("salvia", Res.string.chat_colors_salvia, listOf(BubbleTone(0xFFDCE8D8, INK, 0xFF2F4A33, PAPER)))

    /** Order = order in Settings. The first one is the default. */
    val all = listOf(PASTEL, LEAF, OCEAN, MINIMAL, SALVIA)
    val DEFAULT = PASTEL

    /** Ids stored by earlier versions, before the two presets got neutral names. */
    val LEGACY_IDS = mapOf("whatsapp" to "leaf", "imessage" to "ocean")

    fun byId(id: String?): ChatColorPreset {
        val current = LEGACY_IDS[id] ?: id
        return all.firstOrNull { it.id == current } ?: DEFAULT
    }
}

/** The preset in force, provided once by `MessaggiApp` from [io.github.enricof64.eri.messaggi.data.ChatColorPrefs]. */
val LocalChatColorPreset = compositionLocalOf { ChatColorPresets.DEFAULT }

/** WCAG 2.x contrast ratio of two opaque ARGB colours (1.0 to 21.0). */
fun contrastRatio(a: Long, b: Long): Double {
    val la = relativeLuminance(a)
    val lb = relativeLuminance(b)
    return (maxOf(la, lb) + 0.05) / (minOf(la, lb) + 0.05)
}

private fun relativeLuminance(argb: Long): Double {
    fun ch(shift: Int): Double {
        val v = ((argb shr shift) and 0xFF) / 255.0
        return if (v <= 0.03928) v / 12.92 else ((v + 0.055) / 1.055).pow(2.4)
    }
    return 0.2126 * ch(16) + 0.7152 * ch(8) + 0.0722 * ch(0)
}
