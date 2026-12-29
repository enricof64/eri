// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** One row of `GET /v1/usage` (brain-assist SPEC §1007): a day, a model or an agent; the same shape holds the total. */
@Serializable
data class UsageRow(
    val key: String = "",
    val label: String = "",
    /** The assistant's answers. */
    val messages: Int = 0,
    @SerialName("local_in") val localIn: Long = 0,
    @SerialName("local_out") val localOut: Long = 0,
    @SerialName("local_cached") val localCached: Long = 0,
    /** Local answers WITH / WITHOUT stored token counts: «not measured» is never shown as zero. */
    val measured: Int = 0,
    val unmeasured: Int = 0,
    @SerialName("llm_seconds") val llmSeconds: Double = 0.0,
    @SerialName("paid_in") val paidIn: Long = 0,
    @SerialName("paid_out") val paidOut: Long = 0,
    @SerialName("paid_calls") val paidCalls: Int = 0,
    /** Currency to amount, exact. */
    @SerialName("paid_cost") val paidCost: Map<String, Double> = emptyMap(),
    /** Agent view only: the agent's counters, when it still exists. */
    @SerialName("month_tokens") val monthTokens: Long? = null,
)

@Serializable
data class UsageReport(
    val days: Int = 30,
    val group: String = "day",
    val scope: String = "me",
    @SerialName("can_system") val canSystem: Boolean = false,
    @SerialName("tz_offset_s") val tzOffsetS: Int = 0,
    @SerialName("generated_at") val generatedAt: Long = 0,
    val rows: List<UsageRow> = emptyList(),
    val total: UsageRow = UsageRow(),
)

/** The pure rules of the Usage screen (shared by Android and iOS). */
object UsageRules {
    val groups = listOf("day", "model", "agent")
    val periods = listOf(7, 30, 90)

    fun tokensOf(r: UsageRow): Long = r.localIn + r.localOut + r.paidIn + r.paidOut

    /** Any token count at all; when false the screen leads with the answers and says tokens were not saved. */
    fun hasTokens(r: UsageRow): Boolean = r.measured > 0 || r.paidIn + r.paidOut > 0

    /** Share of the local answers whose tokens were counted, 0..1 (1 when none is missing). */
    fun coverage(r: UsageRow): Double = if (r.measured + r.unmeasured == 0) 1.0 else r.measured.toDouble() / (r.measured + r.unmeasured)

    fun value(r: UsageRow, tokens: Boolean): Long = if (tokens) tokensOf(r) else r.messages.toLong()

    /** «950», «12.3k», «1.2M»: short, for tiles and bar labels. */
    fun compact(v: Long): String = when {
        v < 1_000 -> v.toString()
        v < 1_000_000 -> one(v / 1_000.0) + "k"
        else -> one(v / 1_000_000.0) + "M"
    }

    private fun one(x: Double): String {
        val t = (x * 10).toLong()
        return if (t % 10 == 0L) (t / 10).toString() else "${t / 10}.${t % 10}"
    }

    /** «1.20 USD · 0.50 EUR»; empty when nothing was spent. */
    fun costText(cost: Map<String, Double>): String =
        cost.entries.filter { it.value > 0 }.joinToString(" · ") { "${twoDecimals(it.value)} ${it.key}" }

    private fun twoDecimals(x: Double): String {
        val c = kotlin.math.round(x * 100).toLong()
        return "${c / 100}.${(c % 100).toString().padStart(2, '0')}"
    }

    /** Days since 1970-01-01 of a `YYYY-MM-DD` (civil calendar, no time zone), or null. */
    fun epochDay(ymd: String): Long? {
        val p = ymd.split("-")
        if (p.size != 3) return null
        val y0 = p[0].toIntOrNull() ?: return null
        val m = p[1].toIntOrNull() ?: return null
        val d = p[2].toIntOrNull() ?: return null
        val y = if (m <= 2) y0 - 1 else y0
        val era = (if (y >= 0) y else y - 399) / 400
        val yoe = y - era * 400
        val doy = (153 * (if (m > 2) m - 3 else m + 9) + 2) / 5 + d - 1
        val doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        return era * 146097L + doe - 719468
    }

    fun ymd(epochDay: Long): String {
        val z = epochDay + 719468
        val era = (if (z >= 0) z else z - 146096) / 146097
        val doe = z - era * 146097
        val yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365
        val doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        val mp = (5 * doy + 2) / 153
        val d = doy - (153 * mp + 2) / 5 + 1
        val m = if (mp < 10) mp + 3 else mp - 9
        val y = yoe + era * 400 + if (m <= 2) 1 else 0
        return "${y.toString().padStart(4, '0')}-${m.toString().padStart(2, '0')}-${d.toString().padStart(2, '0')}"
    }

    /** The day rows of the last `report.days` days, oldest first, empty days filled in (a gap is information). */
    fun fillDays(report: UsageReport): List<UsageRow> {
        val today = (report.generatedAt + report.tzOffsetS) / 86_400
        val by = report.rows.associateBy { it.key }
        return (report.days - 1 downTo 0).map { i -> ymd(today - i).let { k -> by[k] ?: UsageRow(key = k, label = k) } }
    }

    /** Rows of a model / agent list: the used ones, biggest first, with a bar width in percent of the biggest. */
    fun listRows(rows: List<UsageRow>, tokens: Boolean): List<Pair<UsageRow, Int>> {
        val used = rows.filter { value(it, tokens) > 0 || it.messages > 0 }.sortedByDescending { value(it, tokens) }
        val max = maxOf(1L, used.maxOfOrNull { value(it, tokens) } ?: 0L)
        return used.map { it to (value(it, tokens) * 100 / max).toInt() }
    }
}
