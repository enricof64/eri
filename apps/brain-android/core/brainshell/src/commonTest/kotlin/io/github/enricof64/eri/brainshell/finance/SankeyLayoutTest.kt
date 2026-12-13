// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import io.github.enricof64.eri.finance.FinanceDemoSource
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.SankeyLink
import io.github.enricof64.eri.finance.SankeyNode
import kotlinx.coroutines.test.runTest
import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class SankeyLayoutTest {
    private val nodes = listOf(
        SankeyNode("in:salary", "Salary", "income"), SankeyNode("hub", "", "hub"),
        SankeyNode("out:rent", "Rent", "expense"), SankeyNode("out:food", "Food", "expense"),
        SankeyNode("invested", "", "invested"), SankeyNode("savings", "", "savings"), SankeyNode("unused", "Unused", "expense"),
    )
    private val links = listOf(
        SankeyLink("in:salary", "hub", 3000.0), SankeyLink("hub", "out:rent", 1000.0), SankeyLink("hub", "out:food", 500.0),
        SankeyLink("hub", "invested", 500.0), SankeyLink("hub", "savings", 1000.0),
    )

    @Test fun threeColumnsWhenThereIsAPoolAndNodesWithoutLinksAreLeftOut() {
        val r = SankeyLayout.compute(nodes, links, height = 300f, gap = 10f)
        assertEquals(3, r.columns)
        assertEquals(6, r.nodes.size)
        assertEquals(0, r.nodes.first { it.id == "in:salary" }.column)
        assertEquals(1, r.nodes.first { it.id == "hub" }.column)
        assertEquals(2, r.nodes.first { it.id == "out:rent" }.column)
        assertTrue(r.nodes.none { it.id == "unused" })
    }

    @Test fun bandsAreProportionalAndTheNodesFitTheHeight() {
        val r = SankeyLayout.compute(nodes, links, height = 300f, gap = 10f)
        val rent = r.bands.first { it.target == "out:rent" }
        val food = r.bands.first { it.target == "out:food" }
        assertEquals(2f, rent.thickness / food.thickness, 1e-3f)
        for (n in r.nodes) assertTrue(n.y >= -1e-3f && n.y + n.h <= 300f + 1e-3f, "node ${n.id} inside the chart")
        val hub = r.nodes.first { it.id == "hub" }
        val inBand = r.bands.first { it.source == "in:salary" }
        assertEquals(hub.h, inBand.thickness, 1e-3f)
    }

    @Test fun twoColumnsWithoutAPool() {
        val r = SankeyLayout.compute(
            listOf(SankeyNode("a", "A", "income"), SankeyNode("b", "B", "expense")), listOf(SankeyLink("a", "b", 10.0)), 100f,
        )
        assertEquals(2, r.columns)
        assertEquals(listOf(0, 1), r.nodes.map { it.column })
    }

    @Test fun nothingToDrawIsAnEmptyLayout() {
        assertTrue(SankeyLayout.compute(emptyList(), emptyList(), 100f).nodes.isEmpty())
        assertTrue(SankeyLayout.compute(nodes, listOf(SankeyLink("hub", "hub", 5.0), SankeyLink("x", "hub", 5.0)), 100f).nodes.isEmpty())
        assertTrue(SankeyLayout.compute(nodes, links, 0f).nodes.isEmpty())
    }

    @Test fun theDemoSankeyLaysOut() = runTest {
        val repo = FinanceDemoSource.repository { 0L }
        val s = (repo.sankey() as FinanceLoad.Ready).data
        val r = SankeyLayout.compute(s.nodes, s.links, 280f, 8f)
        assertTrue(r.nodes.isNotEmpty() && r.bands.isNotEmpty())
        assertTrue(r.bands.all { abs(it.thickness) > 0f })
    }
}
