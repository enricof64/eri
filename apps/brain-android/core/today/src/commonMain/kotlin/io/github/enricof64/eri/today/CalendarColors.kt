// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import androidx.compose.ui.graphics.Color
import io.github.enricof64.eri.ui.theme.BrainPalette

/**
 * Colour of a calendar (data mapping of DESIGN.md): Family = aqua, Work = lilac, Personal (and anything else) = amber.
 * Pure, unit-tested.
 */
object CalendarColors {
    enum class Kind { FAMILY, WORK, PERSONAL }

    fun kind(calendar: String?): Kind {
        val n = calendar.orEmpty().lowercase()
        return when {
            listOf("family", "famiglia", "famille", "casa").any { it in n } -> Kind.FAMILY // i18n-ok: calendar-name keywords
            listOf("work", "lavoro", "travail", "ufficio").any { it in n } -> Kind.WORK // i18n-ok: calendar-name keywords
            else -> Kind.PERSONAL
        }
    }

    fun color(calendar: String?, p: BrainPalette): Color = when (kind(calendar)) {
        Kind.FAMILY -> p.family
        Kind.WORK -> p.work
        Kind.PERSONAL -> p.personal
    }
}
