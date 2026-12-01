// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ForkGraph
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

// SPEC §87: the fork graph as the server lays it out. Fictional project «Acme Care».
class ForkGraphTest {
    private val json = """{"available":true,"project":"acme-care","default_branch":"main","lanes":2,"truncated":false,
        "can_clean":true,"future":1,
        "rows":[
          {"sha":"wip:wt-top","lane":1,"segs":[[1,1,1,2,1]],"parents":["bbbbbbbb"],"wip":true,"changes":2,"colour":1,"labels":[]},
          {"sha":"bbbbbbbb","short":"bbbbbbbb","lane":1,"segs":[[1,0,1,1,1],[1,1,0,2,0]],"parents":["aaaaaaaa"],
           "subject":"Top work","author":"bob","time":1760000000,"colour":1,
           "labels":[{"kind":"fork","name":"feat/top","fork":"wt-top","state":"active","colour":1,"stacked_on":"feat/base"}]},
          {"sha":"aaaaaaaa","short":"aaaaaaaa","lane":0,"segs":[[0,0,0,1,0]],"parents":[],"subject":"init","colour":0,
           "labels":[{"kind":"default","name":"main","colour":0}]}],
        "forks":[{"path":"wt-top","name":"wt-top","branch":"feat/top","state":"active","stacked_on":"feat/base","colour":1}]}"""

    @Test fun parsesRowsSegmentsAndForks() {
        val g = BrainJson.decodeFromString(ForkGraph.serializer(), json)
        assertEquals(3, g.rows.size)
        assertTrue(g.rows[0].wip)
        assertEquals(listOf(listOf(1, 1, 0, 2, 0)), g.rows[1].segs.filter { it[1] == 1 })
        assertEquals("feat/base", g.rows[1].labels.single().stackedOn)
        assertEquals("wt-top", g.forkOf(g.rows[1])!!.path)
        assertEquals("feat/base", g.forks.single().stackedOn)
        assertNull(g.forkOf(g.rows[2]))
        assertTrue(g.canClean)
    }
}
