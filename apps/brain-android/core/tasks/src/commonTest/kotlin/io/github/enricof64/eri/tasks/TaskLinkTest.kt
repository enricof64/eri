// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.push.TaskLink
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** Where a shared-list notification leads (SPEC §36.9), in `commonMain` since SPEC 517: it runs on the JVM and on iOS. */
class TaskLinkTest {
    @Test fun linksOfSharedListNotifications() {
        assertEquals(TaskLink("k1"), TaskLink.parse("brain://tasks/list/k1"))
        assertEquals(TaskLink("k1", "u-1"), TaskLink.parse("brain://tasks/list/k1/task/u-1"))
        // the server percent-encodes the uid (a Tasks.org / Apple uid may contain anything)
        assertEquals(TaskLink("k1", "a/b c+d"), TaskLink.parse("brain://tasks/list/k1/task/a%2Fb%20c%2Bd"))
        assertNull(TaskLink.parse("brain://tasks"))
        assertNull(TaskLink.parse("brain://chat/c1"))
        assertNull(TaskLink.parse("brain://tasks/list/"))
        assertNull(TaskLink.parse(null))
    }

    @Test fun aLinkResolvesByKeyAndUidOnThisPhone() {
        val mine = LocalList("L-bob", "Casa", shared = true, key = "k1")
        val other = LocalList("L2", "Lavoro", key = "k2")
        val tasks = listOf(
            LocalTask("loc-1", "L-bob", "u-1", TaskFields("Latte")),
            LocalTask("loc-2", "L2", "u-2", TaskFields("Report")),
            LocalTask("loc-3", "L-bob", "u-3", TaskFields("Vecchio"), deleted = true),
        )
        assertEquals("L-bob" to "loc-1", TaskLink("k1", "u-1").resolve(listOf(mine, other), tasks))
        assertEquals("L-bob" to null, TaskLink("k1").resolve(listOf(mine, other), tasks))
        assertEquals("L-bob" to null, TaskLink("k1", "u-3").resolve(listOf(mine, other), tasks))      // deleted
        assertEquals(null to null, TaskLink("zz", "u-9").resolve(listOf(mine, other), tasks))         // not synced yet
    }

    @Test fun brokenEscapesAndOddBytes() {
        // a broken uid is dropped (the list still opens); a broken list key is no link
        assertEquals(TaskLink("k1"), TaskLink.parse("brain://tasks/list/k1/task/a%2"))
        assertEquals(TaskLink("k1"), TaskLink.parse("brain://tasks/list/k1/task/a%zz"))
        assertNull(TaskLink.parse("brain://tasks/list/k%zz"))
        assertEquals(TaskLink("k1", "caff\u00e8"), TaskLink.parse("brain://tasks/list/k1/task/caff%C3%A8"))
        assertEquals(TaskLink("k\u00e8"), TaskLink.parse("brain://tasks/list/k\u00e8"))
    }

    @Test fun aCheckinLinkOpensItsCard() {
        assertEquals("ck_7", io.github.enricof64.eri.tasks.push.CheckinLink.parse("brain://checkin/ck_7"))
        assertEquals("ck_7", io.github.enricof64.eri.tasks.push.CheckinLink.parse("brain://checkin/ck_7?x=1"))
        assertNull(io.github.enricof64.eri.tasks.push.CheckinLink.parse("brain://checkin/"))
        assertNull(io.github.enricof64.eri.tasks.push.CheckinLink.parse("brain://checkin/../x"))
        assertNull(io.github.enricof64.eri.tasks.push.CheckinLink.parse("brain://tasks/list/k1"))
        assertNull(io.github.enricof64.eri.tasks.push.CheckinLink.parse(null))
    }
}
