// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.ui.filterProjects
import io.github.enricof64.eri.shared.history.HistoryProject
import kotlin.test.Test
import kotlin.test.assertEquals

class ProjectFilterTest {
    private val list = listOf(
        HistoryProject("1", name = "Casa", description = "bollette"),
        HistoryProject("2", name = "Work", description = "Casa nuova"),
        HistoryProject("3", name = "Altro"),
    )

    @Test fun searchMatchesNameOrDescriptionIgnoringCase() {
        assertEquals(listOf("1", "2"), filterProjects(list, "  CASA ").map { it.id })
    }

    @Test fun blankSearchKeepsEverything() {
        assertEquals(3, filterProjects(list, "").size)
    }
}
