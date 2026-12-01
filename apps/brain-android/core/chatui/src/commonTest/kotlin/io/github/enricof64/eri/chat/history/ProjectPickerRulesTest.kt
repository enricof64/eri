// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.history

import io.github.enricof64.eri.shared.history.HistoryProject
import kotlinx.datetime.TimeZone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class ProjectPickerRulesTest {
    private val ps = listOf(
        HistoryProject(id = "a", name = "Android"),
        HistoryProject(id = "o", name = "Open WebUI", description = "Chat UI"),
        HistoryProject(id = "s", name = "Scan"),
    )
    private val months = listOf("gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic")

    @Test fun searchMatchesNameOrDescriptionIgnoringCase() {
        assertEquals(listOf("a"), ProjectPickerRules.filter(ps, " ANDR ").map { it.id })
        assertEquals(listOf("o"), ProjectPickerRules.filter(ps, "chat ui").map { it.id })
        assertEquals(3, ProjectPickerRules.filter(ps, "  ").size)
    }

    @Test fun theDateIsDayMonthYearInTheLocalesMonths() {
        assertEquals("2 nov 2026", ProjectPickerRules.dateLabel(1_793_620_800.0, months, TimeZone.UTC))
        assertNull(ProjectPickerRules.dateLabel(null, months))
        assertNull(ProjectPickerRules.dateLabel(0.0, months))
        assertNull(ProjectPickerRules.dateLabel(1_793_620_800.0, listOf("x"), TimeZone.UTC))
    }
}
