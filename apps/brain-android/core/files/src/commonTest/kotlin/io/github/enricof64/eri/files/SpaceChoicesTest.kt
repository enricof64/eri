// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The space chooser's logic (invented spaces). */
class SpaceChoicesTest {
    private fun sp(name: String, kind: String, scope: String, role: String = "owner") = Space(name = name, kind = kind, scope = scope, writable = role != "read", role = role)
    private val spaces = listOf(
        sp("personal-nova", "personal", "nova"), sp("family-docs", "shared", "family"),
        sp("house_costs", "shared", "luna"), sp("garage", "shared", "luna", "read"), sp("notes", "personal", "nova"),
    )

    @Test fun slugsBecomeReadableNames() {
        assertEquals("Nova", SpaceChoices.readableName("personal-nova"))
        assertEquals("House costs", SpaceChoices.readableName("house_costs"))
        assertEquals("X", SpaceChoices.readableName("x"))
    }

    @Test fun groupsAndIconsFollowTheKind() {
        assertEquals(SpaceGroup.MINE, SpaceChoices.groupOf(spaces[0]))
        assertEquals(SpaceGroup.FAMILY, SpaceChoices.groupOf(spaces[1]))
        assertEquals(SpaceGroup.PROJECTS, SpaceChoices.groupOf(spaces[2]))
        assertEquals(SpaceIcon.FAMILY, SpaceChoices.iconOf(spaces[1]))
        assertEquals(SpaceIcon.WORK, SpaceChoices.iconOf(sp("clients", "work", "luna")))
    }

    @Test fun toSortComesFirstThenLastUsedThenGroupsAndLastIsNotRepeated() {
        val c = SpaceChoices.build(spaces, last = "house_costs", inbox = true)
        assertTrue(c[0].isInbox); assertEquals(SpaceNote.INBOX, c[0].note)
        assertEquals("House costs", c[1].title); assertEquals(SpaceNote.LAST_USED, c[1].note)
        assertEquals(1, c.count { it.title == "House costs" })
        assertEquals(listOf(SpaceGroup.SUGGESTED, SpaceGroup.SUGGESTED, SpaceGroup.MINE, SpaceGroup.MINE, SpaceGroup.FAMILY, SpaceGroup.PROJECTS), c.map { it.group })
        assertEquals(SpaceNote.READ_ONLY, c.last().note)
    }

    @Test fun withoutTheInboxNothingIsSuggestedExceptTheLastUsed() {
        val c = SpaceChoices.build(spaces, last = null, inbox = false)
        assertTrue(c.none { it.isInbox || it.group == SpaceGroup.SUGGESTED })
        assertEquals(spaces.size, c.size)
    }

    @Test fun searchMatchesNameOrSlugAndDropsTheSuggestions() {
        val c = SpaceChoices.build(spaces, last = "notes", inbox = true, query = "HOUSE")
        assertEquals(listOf("House costs"), c.map { it.title })
        assertEquals(listOf("Garage"), SpaceChoices.build(spaces, null, true, "gar").map { it.title })
    }

    @Test fun theDefaultIsToSortForQuickAddsElseLastUsed() {
        val c = SpaceChoices.build(spaces, last = "notes", inbox = true)
        assertEquals(SpaceChoice.INBOX_KEY, SpaceChoices.defaultKey(c, quick = true, last = "notes"))
        assertEquals("notes", SpaceChoices.defaultKey(c, quick = false, last = "notes"))
        assertNull(SpaceChoices.defaultKey(SpaceChoices.build(spaces, null, false), quick = true, last = null))
    }
}
