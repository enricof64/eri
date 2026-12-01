// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.AnimationMode
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ProgressList
import io.github.enricof64.eri.shared.model.ProgressLists
import io.github.enricof64.eri.shared.model.ProgressState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §312.5b: the web's vectors (mem0-dashboard/tests/progress.test.mjs). Fictional data. */
class ProgressListTest {
    private fun list(vararg specs: Triple<String, String, Double?>): ProgressList {
        val items = specs.mapIndexed { i, (id, st, pr) ->
            """{"id":"$id","label":"Item $i","status":"$st"${if (pr != null) ""","progress":$pr""" else ""}}"""
        }
        return ProgressLists.clean(BrainJson.parseToJsonElement("""{"type":"progress_list","title":"Books","items":[${items.joinToString(",")}]}"""))!!
    }
    private fun t(id: String, st: String, pr: Double? = null) = Triple(id, st, pr)

    @Test
    fun cleanListHasAClosedVocabularyUniqueIdsClampedProgressAndCaps() {
        assertNull(ProgressLists.clean(BrainJson.parseToJsonElement("""{"type":"x","items":[]}""")))
        assertNull(ProgressLists.clean(null))
        val l = ProgressLists.clean(BrainJson.parseToJsonElement("""{"type":"progress_list","items":[{"id":"a","status":"weird","progress":7},{"id":"a","status":"done"},
            {"id":"b","status":"downloading","progress":-1},{"id":"c","status":"done","progress":null},"junk"]}"""))!!
        assertEquals(listOf(Triple("a", "queued", 1.0), Triple("b", "downloading", 0.0), Triple("c", "done", null)), l.items.map { Triple(it.id, it.status, it.progress) })
        val many = (0 until 300).joinToString(",") { """{"id":$it}""" }
        assertEquals(200, ProgressLists.clean(BrainJson.parseToJsonElement("""{"type":"progress_list","items":[$many]}"""))!!.items.size)
    }

    @Test
    fun foundCountsAsInProgressInTheContractsOrderZerosHidden() {
        val l = list(t("1", "done"), t("2", "done"), t("3", "searching"), t("4", "found"), t("5", "not_found"), t("6", "failed"), t("7", "queued"), t("8", "skipped"), t("9", "needs_action"))
        assertEquals(listOf("done" to 2, "progress" to 2, "queued" to 1, "not_found" to 1, "needs_action" to 1, "failed" to 1, "skipped" to 1), ProgressLists.counters(l.items))
        assertEquals(listOf("done" to 1), ProgressLists.counters(list(t("1", "done")).items))
    }

    @Test
    fun attentionFirstCollapseAfterEightFooter() {
        val l = list(t("a", "done"), t("b", "not_found"), t("c", "done"), t("d", "failed"), t("e", "needs_action"), t("f", "done"), t("g", "done"), t("h", "done"), t("i", "done"), t("j", "done"))
        assertEquals(listOf("d", "e", "b"), ProgressLists.ordered(l.items).take(3).map { it.id })
        assertEquals(8, ProgressLists.visible(l.items, false).size)
        assertEquals(10, ProgressLists.visible(l.items, true).size)
        assertEquals(8, ProgressLists.visible(l.items.take(8), false).size)
        assertEquals(listOf("d", "e", "b"), ProgressLists.visible(l.items, false).take(3).map { it.id }) // attention rows are always inside the first 8
        assertEquals(io.github.enricof64.eri.shared.model.ProgressFooter(7, 10, 3, true), ProgressLists.footer(l.items))
        assertEquals(false, ProgressLists.finished(list(t("a", "done"), t("b", "searching")).items))
    }

    @Test
    fun settledAnimationPlaysOnceFirstRenderIsStatic() {
        val a = list(t("1", "searching"), t("2", "queued")).items
        assertEquals(0, ProgressLists.changed(null, a).size)
        assertEquals(0, ProgressLists.changed(emptyMap(), a).size)
        val b = list(t("1", "done"), t("2", "queued")).items
        assertEquals(setOf("1"), ProgressLists.changed(ProgressLists.snapshot(a), b))
        assertEquals(0, ProgressLists.changed(ProgressLists.snapshot(b), b).size)
    }

    @Test
    fun reducedMotionAlwaysWinsUnknownPreferenceIsPlayful() {
        assertEquals(AnimationMode.OFF, AnimationMode.effective("calm", true))
        assertEquals(AnimationMode.OFF, AnimationMode.effective("playful", true))
        assertEquals(AnimationMode.CALM, AnimationMode.effective("calm", false))
        assertEquals(AnimationMode.OFF, AnimationMode.effective("off", false))
        assertEquals(AnimationMode.PLAYFUL, AnimationMode.effective("nonsense", false))
        assertEquals(AnimationMode.PLAYFUL, AnimationMode.effective(null, false))
    }

    @Test
    fun stateTextAndLiveKeyChangeWithCountersNotWithTicks() {
        assertEquals(ProgressState.Percent(46), ProgressLists.stateOf(list(t("1", "downloading", 0.456)).items[0]))
        assertEquals(ProgressState.Word("downloading"), ProgressLists.stateOf(list(t("1", "downloading")).items[0]))
        val a = list(t("1", "downloading", 0.1)).items
        val b = list(t("1", "downloading", 0.6)).items
        assertEquals(ProgressLists.liveKey(a), ProgressLists.liveKey(b))
        assertNotEquals(ProgressLists.liveKey(a), ProgressLists.liveKey(list(t("1", "done")).items))
        assertTrue(ProgressLists.liveKey(emptyList()).isEmpty())
    }
}
