package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.ApprovalOutcomes
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.DisplayField
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §312.4: the web's vectors (mem0-dashboard/tests/approvals.test.mjs). Fictional data. */
class ApprovalOutcomeTest {
    private fun ev(json: String) = BrainJson.parseToJsonElement(json) as JsonObject

    @Test
    fun requestedIsNotDoneFailuresFirstCountsInOrder() {
        val ok = ApprovalOutcomes.row(ev("""{"approval_id":"x","status":"executed","title":"Done: request","summary":"queued",
            "display":{"summary":"Search started on the indexers","status":"requested","fields":[{"label":"Title","value":"Harbor Lights"}]},
            "result":"{\"esito\":\"richiesto\"}"}"""))
        assertEquals("requested", ok.status)
        assertEquals("Search started on the indexers", ok.summary)
        assertEquals(listOf(DisplayField("Title", "Harbor Lights")), ok.fields)
        assertTrue("\"esito\": \"richiesto\"" in ok.tech)
        val old = ApprovalOutcomes.row(ev("""{"status":"executed","title":"T","summary":"S"}"""))
        assertEquals(listOf<Any>("done", "S", emptyList<DisplayField>()), listOf(old.status, old.summary, old.fields))
        val rows = listOf(old, ApprovalOutcomes.row(ev("""{"status":"expired"}""")), ApprovalOutcomes.row(ev("""{"status":"failed","summary":"no luck"}""")), ok)
        assertEquals(listOf("failed", "expired", "requested", "done"), ApprovalOutcomes.sort(rows).map { it.status })
        assertEquals(listOf("failed" to 1, "expired" to 1, "requested" to 1, "done" to 1), ApprovalOutcomes.counts(rows))
    }

    @Test
    fun cleanDisplayKeepsOnlyWhatIsSafe() {
        assertNull(ApprovalOutcomes.cleanDisplay(null))
        val d = ApprovalOutcomes.cleanDisplay(BrainJson.parseToJsonElement("""{"status":"weird","fields":[{"label":"a","value":1},{"value":"no label"}]}"""))!!
        assertEquals(1, d.fields.size)
        assertEquals("done", d.status)
        val many = ApprovalOutcomes.cleanDisplay(BrainJson.parseToJsonElement("""{"fields":[${(1..20).joinToString(",") { """{"label":"k$it","value":"v"}""" }}]}"""))!!
        assertEquals(12, many.fields.size)
    }

    @Test
    fun aBatchOutcomeUsesTheApprovalsOfTheEntryElseTheSingleEvent() {
        val a = ev("""{"status":"executed"}""")
        val b = ev("""{"status":"failed"}""")
        assertEquals(listOf(a, b), ApprovalOutcomes.events(listOf(a, b), a))
        assertEquals(listOf(a), ApprovalOutcomes.events(emptyList(), a))
        assertTrue(ApprovalOutcomes.events(emptyList(), null).isEmpty())
    }
}
