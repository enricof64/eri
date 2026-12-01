// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.shared.history.AgentWrite
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The fixture's agents and Studio (SPEC 635) keep their state in memory, so the shared screens can be driven on a simulator. */
class FixtureStudioTest {
    private fun fx() = FixtureStudio(FixturePanelBackend.FIXTURE_AGENTS)

    @Test fun createUpdateDuplicateHideAndDelete() = runTest {
        val fx = fx()
        val made = fx.agents.create(AgentWrite(name = "Tutor", instructions = "Teach."))
        assertTrue(fx.agents.list().any { it.id == made.id && it.name == "Tutor" })
        val changed = fx.agents.update(made.id, AgentWrite(name = "Tutor 2"))
        assertEquals("Tutor 2", changed.name)
        val copy = fx.agents.duplicate(made.id, "Copy of Tutor 2")
        assertEquals("Copy of Tutor 2", copy.name)
        assertTrue(fx.agents.setHidden(copy.id, true).hidden)
        fx.agents.delete(made.id)
        assertFalse(fx.agents.list().any { it.id == made.id })
    }

    @Test fun versionsAreKeptAndRestorable() = runTest {
        val fx = fx()
        val a = fx.agents.create(AgentWrite(name = "One", instructions = "first"))
        fx.agents.update(a.id, AgentWrite(name = "One", instructions = "second"))
        val v = fx.studio.versions(a.id)
        assertEquals(2, v.size)
        val back = fx.studio.restoreVersion(a.id, v.last().n)
        assertEquals("first", back.instructions)
    }

    @Test fun exportThenImportMakesAnotherAgent() = runTest {
        val fx = fx()
        val json = fx.studio.export("a-chef")
        val imported = fx.studio.importPreset(json)
        assertEquals("Chef", imported.name)
        assertTrue(imported.id != "a-chef")
    }

    @Test fun theCatalogueTurnsTheRosterAndTheInboxOn() = runTest {
        val c = fx().agents.catalogue()
        assertTrue(c.autonomy.roster && c.autonomy.proposalsInbox)
        assertEquals(2, fx().agents.roster().size)
    }
}
