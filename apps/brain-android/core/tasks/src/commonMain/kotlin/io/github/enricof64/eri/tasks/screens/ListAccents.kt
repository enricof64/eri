// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd

/**
 * The dot colour of a list (colour is data, never UI): the same rules as the Android app's `ListAccents`. A name the
 * design knows wins (Family/Home = aqua, Work = lilac, Personal = amber, reminders neutral: Nextcloud gives every
 * calendar the same blue by default); otherwise the list's own colour (any hex a CalDAV client wrote) is folded onto the
 * design-system accents; a list with neither gets one from its name (stable on every phone).
 */
enum class ListAccent { AMBER, LILAC, AQUA, ROSE, NEUTRAL }

object ListAccents {
    fun of(hex: String?, name: String): ListAccent = known(name) ?: fromHex(hex) ?: hashed(name)

    /** Hue bins: red/pink → rose, orange/yellow/brown → amber, green/teal → aqua, blue/purple → lilac; greys → neutral. */
    fun fromHex(hex: String?): ListAccent? {
        val h = hex?.trim()?.removePrefix("#") ?: return null
        if (h.length != 6 && h.length != 8) return null
        val v = h.take(6).toLongOrNull(16) ?: return null
        val r = ((v shr 16) and 0xFF) / 255f
        val g = ((v shr 8) and 0xFF) / 255f
        val b = (v and 0xFF) / 255f
        val max = maxOf(r, g, b)
        val min = minOf(r, g, b)
        val d = max - min
        if (max == 0f || d / max < 0.18f) return ListAccent.NEUTRAL
        var hue = when (max) {
            r -> 60f * (((g - b) / d) % 6f)
            g -> 60f * (((b - r) / d) + 2f)
            else -> 60f * (((r - g) / d) + 4f)
        }
        if (hue < 0) hue += 360f
        return when {
            hue < 18f || hue >= 320f -> ListAccent.ROSE
            hue < 70f -> ListAccent.AMBER
            hue < 195f -> ListAccent.AQUA
            else -> ListAccent.LILAC
        }
    }

    private val CYCLE = listOf(ListAccent.AMBER, ListAccent.LILAC, ListAccent.AQUA)

    /** The design's mapping by name; null = a name it does not know. */
    fun known(name: String): ListAccent? {
        val f = NaturalQuickAdd.fold(name)
        return when {
            Regex("famigl|family|casa|home").containsMatchIn(f) -> ListAccent.AQUA
            Regex("lavoro|work|task|progett|project").containsMatchIn(f) -> ListAccent.LILAC
            Regex("personal|private|privat").containsMatchIn(f) -> ListAccent.AMBER
            Regex("promemoria|reminder").containsMatchIn(f) -> ListAccent.NEUTRAL
            else -> null
        }
    }

    fun hashed(name: String): ListAccent {
        val h = NaturalQuickAdd.fold(name).hashCode()
        return CYCLE[((h % CYCLE.size) + CYCLE.size) % CYCLE.size]
    }
}
