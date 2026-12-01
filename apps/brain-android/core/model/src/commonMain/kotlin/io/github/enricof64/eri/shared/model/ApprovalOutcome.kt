// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** One readable key/value row of an outcome (`display.fields`). */
data class DisplayField(val label: String, val value: String)

/** The server's readable outcome (SPEC §312.4): a sentence, a status, readable fields; [progress] = the raw `progress_list`. */
data class ApprovalDisplay(val summary: String, val status: String, val fields: List<DisplayField>, val progress: JsonObject? = null)

/**
 * An executed or failed approval as a compact row (SPEC §312.4). [status]: done | requested | failed | partial | denied |
 * expired | cancelled. Without a `display` (an older server) the row has the title and the summary only.
 */
data class OutcomeRow(
    val key: String, val status: String, val title: String, val summary: String,
    val fields: List<DisplayField>, val progress: JsonObject?, val tech: String,
    /** SPEC §420: what the server acted on against what the person approved; null = not sent (flag off, `skipped`, an older server). */
    val check: OutcomeCheck? = null,
)

/** SPEC §420 verdict of the outcome check: [verdict] is `match`, `unknown` or `mismatch`; [expected] and [found] are clipped to 120. */
data class OutcomeCheck(val verdict: String, val expected: String, val found: String) {
    val match: Boolean get() = verdict == "match"
    val mismatch: Boolean get() = verdict == "mismatch"

    companion object {
        private val VERDICTS = setOf("match", "unknown", "mismatch")

        /** A 1:1 port of the web's `cleanCheck`: anything else (`skipped`, a verdict this build does not know, junk) is null, never a guess. */
        fun of(raw: JsonElement?): OutcomeCheck? {
            val o = raw as? JsonObject ?: return null
            val v = (o["verdict"] as? JsonPrimitive)?.contentOrNull?.takeIf { it in VERDICTS } ?: return null
            fun s(k: String) = ((o[k] as? JsonPrimitive)?.contentOrNull ?: "").take(120)
            return OutcomeCheck(v, s("expected"), s("found"))
        }
    }
}

/** SPEC §312.4 / §312.6b: a 1:1 port of the web's `cleanDisplay`, `outcomeRow`, `sortOutcomeRows`, `outcomeCounts`. */
object ApprovalOutcomes {
    private val DISPLAY_STATUS = setOf("done", "requested", "failed", "partial")
    private val RANK = listOf("failed", "partial", "expired", "cancelled", "denied", "requested", "done")

    private fun str(e: JsonElement?): String? = (e as? JsonPrimitive)?.contentOrNull

    fun cleanDisplay(d: JsonElement?): ApprovalDisplay? {
        val o = d as? JsonObject ?: return null
        val fields = ((o["fields"] as? JsonArray) ?: JsonArray(emptyList())).take(12).mapNotNull { f ->
            val fo = f as? JsonObject ?: return@mapNotNull null
            val label = str(fo["label"])?.takeIf { it.isNotEmpty() } ?: return@mapNotNull null
            DisplayField(label.take(60), (str(fo["value"]) ?: "").take(400))
        }
        val status = str(o["status"])?.takeIf { it in DISPLAY_STATUS } ?: "done"
        val progress = if (str(o["type"]) == "progress_list" && o["items"] is JsonArray) o else null
        return ApprovalDisplay((str(o["summary"]) ?: "").take(300), status, fields, progress)
    }

    /** The outcome events of a history message: every one of a debounced batch (`approvals`), else the single `event`. */
    fun events(approvals: List<JsonObject>, event: JsonObject?): List<JsonObject> =
        if (approvals.isNotEmpty()) approvals else listOfNotNull(event)

    fun row(ev: JsonObject, key: String = ""): OutcomeRow {
        val st = str(ev["status"])
        val d = cleanDisplay(ev["display"])
        val status = when {
            st in setOf("denied", "expired", "cancelled") -> st!!
            st == "failed" -> "failed"
            d != null -> d.status
            else -> "done"
        }
        return OutcomeRow(
            key = key.ifEmpty { str(ev["approval_id"]).orEmpty() }, status = status,
            title = str(ev["title"]).orEmpty(), summary = d?.summary?.takeIf { it.isNotEmpty() } ?: str(ev["summary"]).orEmpty(),
            fields = d?.fields.orEmpty(), progress = d?.progress, tech = ApprovalSummary.details(str(ev["result"])).orEmpty(),
            check = OutcomeCheck.of(ev["outcome_check"]),
        )
    }

    /** Failures and things to look at first; ties keep their order. */
    fun sort(rows: List<OutcomeRow>): List<OutcomeRow> =
        rows.withIndex().sortedWith(compareBy({ RANK.indexOf(it.value.status).let { r -> if (r < 0) RANK.size else r } }, { it.index })).map { it.value }

    /** `status -> n` in the order shown («12 done, 2 failed, 1 expired»). */
    fun counts(rows: List<OutcomeRow>): List<Pair<String, Int>> {
        val c = rows.groupingBy { it.status }.eachCount()
        return RANK.filter { it in c }.map { it to c.getValue(it) }
    }

    /** The in-progress ids a row stands for once a `status` word is shown: failed/partial/expired/denied need a look. */
    fun needsLook(status: String): Boolean = status in setOf("failed", "partial", "expired", "cancelled", "denied")
}
