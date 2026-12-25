// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/**
 * The demo of the «Budget» tab: INVENTED figures, internally consistent (the tests hold `safe = L - R - E - S - G - D - C - P`, the month's
 * lines to its pool, `low <= expected <= high` and the lowest day to the series). It is a small state machine so the demo edits do something
 * the person can see (a role confirmed, a bill marked as paid, a pair confirmed): everything stays in memory, nothing leaves the process.
 * The demo ignores the query (one example of everything), like the rest of [FinanceDemoSource].
 */
class FinanceDemoCashflow {
    private var roles = CashflowRoles(
        asOf = AS_OF,
        roles = listOf(
            AccountRole("a-salary", "Salary account", "income", listOf("income"), "confirmed"),
            AccountRole("a-card", "Card account", "spending", listOf("spending"), "confirmed"),
            AccountRole("a-flat", "Rented flat", "side_activity", listOf("side_activity"), "confirmed"),
            AccountRole("a-save", "Savings", "savings", listOf("savings"), "confirmed"),
        ),
        suggestions = listOf(
            RoleSuggestion("a-home", "Home account", "shared_household", listOf("shared_household"), "high", listOf("two_holders", "regular_transfers_from_two_people")),
        ),
    )
    private var occurrences = Occurrences(
        asOf = AS_OF,
        occurrences = listOf(
            Occurrence("o-gym", "s-gym", "Gym", "2026-12-15", OccurrenceWindow("2026-12-14", "2026-12-16"), 35.0, 35.0, 35.0, "out", "late", daysLate = 7),
            Occurrence("o-phone", "s-phone", "Phone and internet", "2026-12-20", OccurrenceWindow("2026-12-19", "2026-12-21"), 62.0, 62.0, 62.0, "out", "manual_paid", manualPaidAmount = 62.0, manualPaidOn = "2026-12-20"),
            Occurrence("o-stream", "s-stream", "Streaming", "2026-12-24", OccurrenceWindow("2026-12-23", "2026-12-25"), 48.0, 48.0, 48.0, "out", "expected"),
            Occurrence("o-home", "s-home", "Home insurance", "2026-12-26", OccurrenceWindow("2026-12-25", "2026-12-27"), 31.0, 31.0, 34.0, "out", "suggested", tx = "tx-8841", delta = 2.5),
            Occurrence("o-power", "s-power", "Power and gas", "2026-12-28", OccurrenceWindow("2026-12-27", "2026-12-29"), 150.0, 138.0, 162.0, "out", "expected"),
            Occurrence("o-pay", "s-pay", "Salary", "2027-01-03", OccurrenceWindow("2027-01-02", "2027-01-04"), 2400.0, 2380.0, 2400.0, "in", "expected"),
        ),
    ).recount()
    private var queue = RecurringQueue(
        asOf = AS_OF,
        candidates = listOf(
            RecurringCandidate("c-ins", "", "", "Car insurance", "annual", "2027-10-12", RecurringRange(62700, 66000, 72600), 69300, 0, 66000 * 1, 8800, "active", "candidate", true, false, listOf("same_month_each_year")),
            RecurringCandidate("c-tax", "", "", "Car tax", "annual", "2027-02-03", RecurringRange(19000, 19000, 20900), 19000, 0, 19000, 9100, "active", "candidate", true, true, listOf("same_month_each_year")),
        ),
        irregular = listOf(
            RecurringCandidate("c-service", "", "", "Car service and tyres", "irregular", null, null, 0, 39600, 0, 5500, "maybe", "candidate", false, false, listOf("irregular_gaps")),
        ),
        regularity = List(18) { i ->
            RegularityProfile("r$i", when { i < 14 -> "regular"; i < 17 -> "drifting"; else -> "at_risk" }, lateN = if (i == 17) 2 else 0, states = if (i == 17) RegularityStates(late = 1) else null)
        },
    )
    private var transfers = CashflowTransfers(
        asOf = AS_OF,
        pairs = listOf(OwnPair("t-out-1", "t-in-1", "Salary account", "Savings", "2026-12-05", "2026-12-05", 300.0, 0, "pool_flow")),
        queue = listOf(PairQueueEntry(listOf("t-out-2"), listOf("t-in-2", "t-in-3"), 120.0, listOf(PairOption("t-out-2", "t-in-2", 1), PairOption("t-out-2", "t-in-3", 3)))),
        confirmed = listOf(ConfirmedPair("t-out-0", "t-in-0", "Card account", "Savings", "2026-11-12", "2026-11-12", 200.0)),
    )

    /** CF8: the month's targets in cents by envelope id (the demo starts 5.00 above the pool so the banner can be tried); an edit changes this map. */
    private val targets = linkedMapOf<String, Long>().apply { ALLOC_ENVELOPES.forEach { put(it.id, it.target) } }

    /** The body of a `cashflow/<route>` read, or null for a route the demo does not know. */
    fun body(route: String): String? = when (route) {
        "status" -> """{"capability":"cashflow","parts":{"roles":true,"reserves":true,"forecast":true,"plan":true}}"""
        "spendable" -> enc(Spendable.serializer(), spendable())
        "forecast" -> enc(Forecast.serializer(), forecast())
        "reserves" -> enc(Reserves.serializer(), reserves())
        "recurring" -> enc(RecurringQueue.serializer(), queue)
        "occurrences" -> enc(Occurrences.serializer(), occurrences)
        "roles" -> enc(CashflowRoles.serializer(), roles)
        "transfers" -> enc(CashflowTransfers.serializer(), transfers)
        "allocation" -> enc(MonthAllocation.serializer(), allocation())
        "report" -> enc(MonthReport.serializer(), report())
        else -> null
    }

    /** `plan/prepare` (nothing changes) and `plan/write` (the demo state changes). */
    fun plan(write: Boolean, operation: String, args: JsonObject): String {
        if (!write) {
            return buildJsonObject {
                put("operation", operation)
                put("args", args)
                put("rev", "demo-rev")
                put("preview", "Demo: $operation. Only the way your numbers read this changes; no movement and no balance is touched.")
            }.toString()
        }
        apply(operation, args)
        return """{"ok":true,"message":"done (demo)"}"""
    }

    private fun apply(operation: String, a: JsonObject) {
        fun s(k: String): String? = a[k]?.jsonPrimitive?.contentOrNull
        when (operation) {
            "role_set" -> {
                val acc = s("account") ?: return
                val set = (a["roles"] as? kotlinx.serialization.json.JsonArray)?.map { it.jsonPrimitive.content }.orEmpty().sortedBy { CASHFLOW_ROLES.indexOf(it) }
                val name = roles.roles.firstOrNull { it.account == acc }?.name ?: roles.suggestions.firstOrNull { it.account == acc }?.name.orEmpty()
                roles = roles.copy(
                    roles = roles.roles.filter { it.account != acc } + AccountRole(acc, name, set.firstOrNull().orEmpty(), set, "confirmed"),
                    suggestions = roles.suggestions.filter { it.account != acc },
                )
            }
            "role_clear" -> roles = roles.copy(roles = roles.roles.filter { it.account != s("account") })
            "occurrence_set" -> {
                val next = when (s("action")) {
                    "mark_paid" -> "manual_paid"
                    "skip" -> "skipped"
                    "confirm" -> "paid"
                    else -> "expected"
                }
                occurrences = occurrences.copy(occurrences = occurrences.occurrences.map {
                    if (it.sid == s("sid") && it.due == s("due")) it.copy(state = next, manualPaidAmount = if (next == "manual_paid") it.expected else null) else it
                }).recount()
            }
            "recurring_set" -> queue = when (s("action")) {
                "accept" -> queue.copy(candidates = queue.candidates.map { if (it.sid == s("sid")) it.copy(accepted = true) else it })
                "ignore" -> queue.copy(candidates = queue.candidates.filter { it.sid != s("sid") }, irregular = queue.irregular.filter { it.sid != s("sid") })
                else -> queue
            }
            "pair_confirm" -> {
                val o = s("out_tx").orEmpty()
                val i = s("in_tx").orEmpty()
                val entry = transfers.queue.firstOrNull { q -> q.options.any { it.out == o && it.inTx == i } } ?: return
                transfers = transfers.copy(
                    queue = transfers.queue - entry,
                    confirmed = transfers.confirmed + ConfirmedPair(o, i, "Card account", "Savings", AS_OF, AS_OF, entry.amount),
                )
            }
            "allocation_set" -> (a["targets"] as? kotlinx.serialization.json.JsonArray)?.forEach { t ->
                val o = t as? JsonObject ?: return@forEach
                val id = o["id"]?.jsonPrimitive?.contentOrNull ?: return@forEach
                val cents = o["target_cents"]?.jsonPrimitive?.contentOrNull?.toLongOrNull() ?: return@forEach
                if (id in targets && cents >= 0) targets[id] = cents
            }
            "allocation_reduce" -> allocation().reduceChoice()?.preview?.forEach { targets[it.id] = it.newCents }
            "pair_clear" -> transfers = transfers.copy(confirmed = transfers.confirmed.filter { !(it.outTx == s("out_tx") && it.inTx == s("in_tx")) })
        }
    }

    /** The Allocation of the current month over the demo targets, with the same proportional reduction as the server (the excess comes out of each envelope's room, largest remainder). */
    fun allocation(): MonthAllocation {
        val pool = spendable().month?.spendableMonthCents ?: 0L
        val rows = ALLOC_ENVELOPES.map { AllocationRow(it.id, it.name, targets.getValue(it.id), it.spent, targets.getValue(it.id) - it.spent, null) }
        val held = rows.sumOf { it.targetCents }
        val over = maxOf(0L, held - pool)
        val medianSum = ALLOC_ENVELOPES.sumOf { it.median }
        val scaled = medianSum > pool
        val suggested = ALLOC_ENVELOPES.map { if (scaled) it.median * pool / medianSum else it.median }
        val withSuggestion = rows.mapIndexed { i, r -> r.copy(suggestedCents = suggested[i]) }
        val room = rows.map { maxOf(0L, it.targetCents - it.spentCents) }
        val roomSum = room.sum()
        val cutTotal = minOf(over, roomSum)
        val cuts = LongArray(rows.size)
        if (over > 0 && roomSum > 0) {
            val exact = room.map { it * cutTotal }
            exact.forEachIndexed { i, x -> cuts[i] = x / roomSum }
            var left = cutTotal - cuts.sum()
            exact.indices.sortedWith(compareByDescending<Int> { exact[it] % roomSum }.thenBy { it }).forEach { i -> if (left > 0 && cuts[i] < room[i]) { cuts[i] += 1; left -= 1 } }
        }
        val preview = rows.mapIndexedNotNull { i, r -> if (cuts[i] > 0) ReducePreviewRow(r.id, r.targetCents, r.targetCents - cuts[i]) else null }
        val banner = if (over > 0) AllocationBanner(over, listOf(AllocationChoice("reduce_proportionally", "allocation_reduce", cutTotal >= over, over - cutTotal, preview), AllocationChoice("edit_by_hand", "allocation_set"))) else null
        return MonthAllocation(
            month = "2026-12", current = true, poolCents = pool, allocatedCents = held, flexible = withSuggestion, remainderCents = pool - held, unassignedCents = maxOf(0L, pool - held),
            overCents = over, banner = banner, suggestion = AllocationSuggestion(scaled, suggested.sum(), false), basis = "Demo: invented figures.",
        )
    }

    /** CF9: twelve invented months, the best one in May; the first month of the window is not covered entirely by the history, the last one is in progress. */
    fun report(): MonthReport {
        val months = REPORT_DEMO.mapIndexed { i, row ->
            val month = row.month
            val inc = row.inc
            val bills = row.bills
            val spend = row.spend
            val current = month == "2026-12"
            val split = REPORT_SPLIT.map { (id, name, pct) -> ReportPart(id, name, (bills + spend) * pct / 100 / 100 * 100) }
            ReportMonth(month, full = !current && i > 0, current = current, inCents = inc, billsCents = bills, spendingCents = spend, keptCents = inc - bills - spend,
                recurringShareBp = if (inc > 0) (bills * 10_000 / inc).toInt() else null, setAsideCents = if (current) 11_400 else null, byEnvelope = split)
        }
        val best = months.filter { it.full && it.hasMovements() }.fold(null as ReportMonth?) { b, m -> if (b == null || m.keptCents >= b.keptCents) m else b }
        val total = HashMap<String, Pair<String, Long>>()
        months.forEach { m -> m.byEnvelope.forEach { p -> total[p.id] = p.name to ((total[p.id]?.second ?: 0L) + p.cents) } }
        val sum = total.values.sumOf { it.second }
        val parts = total.entries.sortedWith(compareBy<Map.Entry<String, Pair<String, Long>>> { it.key != ReportSlice.UNCATEGORISED }.thenByDescending { it.value.second }.thenBy { it.key })
            .map { ReportSlice(it.key, it.value.first, it.value.second, if (sum > 0) (it.value.second * 10_000 / sum).toInt() else null) }
        return MonthReport(AS_OF, months, best?.let { ReportBest(it.month, it.keptCents) }, ReportDonut(sum, parts), "Demo: invented figures.")
    }

    private fun Occurrences.recount() = copy(counts = occurrences.groupingBy { it.state }.eachCount())

    private fun <T> enc(s: KSerializer<T>, v: T): String = BrainJson.encodeToString(s, v)

    private class ReportRow(val month: String, val inc: Long, val bills: Long, val spend: Long)
    private class AllocEnvelope(val id: String, val name: String, val target: Long, val spent: Long, val median: Long)

    companion object {
        const val AS_OF = "2026-12-22"

        private val ALLOC_ENVELOPES = listOf(
            AllocEnvelope("food", "Groceries", 18_000, 7_400, 17_000), AllocEnvelope("eat", "Restaurants", 22_500, 4_800, 14_000), AllocEnvelope("move", "Transport", 4_000, 1_200, 4_200),
            AllocEnvelope("gift", "Gifts", 5_000, 0, 3_000), AllocEnvelope("fun", "Leisure", 6_000, 2_200, 5_000), AllocEnvelope("care", "Health", 3_000, 0, 1_500), AllocEnvelope("rest", "Other", 2_000, 900, 1_800),
        )

        /** month, money in, bills, other spending (cents): invented. */
        private val REPORT_DEMO = listOf(
            ReportRow("2026-01", 232_000, 118_000, 61_000), ReportRow("2026-02", 232_000, 119_000, 58_000), ReportRow("2026-03", 236_000, 119_000, 70_000), ReportRow("2026-04", 232_000, 120_000, 52_000),
            ReportRow("2026-05", 232_000, 120_000, 49_000), ReportRow("2026-06", 241_000, 121_000, 64_000), ReportRow("2026-07", 232_000, 121_000, 88_000), ReportRow("2026-08", 232_000, 122_000, 97_000),
            ReportRow("2026-09", 236_000, 122_000, 55_000), ReportRow("2026-10", 232_000, 124_000, 57_000), ReportRow("2026-11", 240_000, 126_000, 66_000), ReportRow("2026-12", 128_000, 66_000, 31_000),
        )
        private val REPORT_SPLIT = listOf(Triple(ReportSlice.UNCATEGORISED, "uncategorised", 10L), Triple("food", "Groceries", 34L), Triple("eat", "Restaurants", 20L), Triple("fun", "Leisure", 16L), Triple("rest", "Other", 12L), Triple("move", "Transport", 8L))

        /** Whole cents, one pay period of 33 days of which 19 are over: 1,640.00 of cash less 950.00 of commitments is 690.00, 49.28 a day. */
        fun spendable(): Spendable {
            val terms = SpendTerms(l = 164_000, r = 62_000, e = 0, s = 9_000, g = 14_000, d = 10_000, c = 0, p = 0)
            val safe = terms.safe() ?: 0
            val left = 14
            val allowance = safe / left
            return Spendable(
                asOf = AS_OF,
                period = SpendPeriod("2026-12-03", "2027-01-05", 33, 19, left, "schedule"),
                untilPayday = UntilPayday(safe, safe < 0, allowance, safe - allowance * left, 19 * 10_000 / 33, 2_800, SpendPace(2_900, 2_900L * left, safe - 2_900L * left)),
                terms = terms,
                lines = SpendLines(
                    r = SpendBillsLine(
                        bills = listOf(
                            SpendBill("o-rent", "Rent", "2026-12-31", "expected", 40_000, 40_000),
                            SpendBill("o-power", "Power and gas", "2026-12-28", "expected", 15_000, 15_000),
                            SpendBill("o-stream", "Streaming", "2026-12-24", "expected", 4_800, 4_800),
                        ),
                        household = 2_200,
                        householdBasis = "transfer",
                    ),
                    s = SpendReservesLine(
                        reserves = listOf(
                            SpendReserveLine("c-ins", "Car insurance", "2027-10-12", 4_000, 5_500),
                            SpendReserveLine("c-tax", "Car tax", "2027-02-03", 3_000, 0),
                        ),
                        irregular = 2_000,
                    ),
                    g = listOf(SpendGoal("g-holiday", "Summer holiday", 14_000, "per_month")),
                    d = listOf(SpendDebt("d-car", "Car loan", 10_000, "2026-12-28")),
                ),
                setAsideThisPaydayCents = 8_100,
                month = SpendMonth(
                    month = "2026-12",
                    spendableMonthCents = 60_000,
                    lines = SpendMonthLines(240_000, 0, 128_600, 13_000, 11_400, 14_000, 13_000),
                    actualVariableCents = 31_200,
                    paydays = 1,
                    whyItDiffers = "the month is an income-based plan; until payday is cash-based",
                ),
                notes = emptyList(),
            )
        }

        /** 60 days of the personal pool: a salary on day 12, bills on their dates and about 30.00 of daily spending; the band widens with the square root of the day. */
        fun forecast(): Forecast {
            val start = FinanceDates.epochDay(AS_OF) ?: 0L
            val flows = mapOf(2 to -4_800L, 4 to -25_000L, 9 to -40_000L, 12 to 240_000L, 25 to -4_800L, 27 to -15_000L, 40 to -40_000L, 43 to 240_000L)
            var bal = 164_000L
            val series = (0..60).map { day ->
                bal += flows[day] ?: 0L
                if (day > 0) bal -= 3_000L
                val spread = (900.0 * kotlin.math.sqrt(day.toDouble())).toLong()
                ForecastPoint(FinanceDates.isoOf(start + day), bal - spread, bal, bal + spread * 8 / 10)
            }
            val low = series.minByOrNull { it.expectedCents } ?: series.first()
            val buffer = 80_000L
            val level = if (low.expectedCents < 0) "below_zero" else if (low.expectedCents < buffer) "below_buffer" else if (low.lowCents < buffer) "may_dip" else "none"
            val firstBelow = series.firstOrNull { it.lowCents < buffer }
            val weekOf = { d: String -> val e = FinanceDates.epochDay(d) ?: 0L; FinanceDates.isoOf(e - ((e + 3).mod(7L))) }   // Monday of that week (1970-01-01 was a Thursday)
            val items = listOf(
                CalendarItem(FinanceDates.isoOf(start + 2), "Streaming", "bill", "personal", "expected", -4_800, -4_800, -4_800),
                CalendarItem(FinanceDates.isoOf(start + 4), "Power and gas", "bill", "personal", "expected", -15_000, -16_200, -13_800, 9_500),
                CalendarItem(FinanceDates.isoOf(start + 9), "Rent", "bill", "personal", "expected", -40_000, -40_000, -40_000),
                CalendarItem(FinanceDates.isoOf(start + 12), "Salary", "income", "personal", "expected", 240_000, 238_000, 240_000, 9_800),
            )
            val calendar = items.groupBy { weekOf(it.date) }.entries.sortedBy { it.key }.map { (week, rows) ->
                CalendarWeek(week, rows.sortedBy { it.date }, series.lastOrNull { it.date <= FinanceDates.isoOf((FinanceDates.epochDay(week) ?: 0L) + 6) }?.expectedCents)
            }
            return Forecast(
                asOf = AS_OF, engine = "demo", bands = true,
                pools = listOf(
                    ForecastPool(
                        "personal", "personal", series,
                        ForecastLowest(low.date, low.expectedCents, low.lowCents),
                        firstBelow?.let { ForecastBelowBuffer(it.date, 2_000) },
                        series.last(),
                        ForecastWarning(level, low.date, ""),
                    ),
                ),
                calendar = calendar, earmarkedCents = 16_500,
            )
        }

        fun reserves(): Reserves = Reserves(
            asOf = AS_OF,
            reserves = listOf(
                Reserve("c-ins", "Car insurance", "2027-10-12", 660.0, 0.0, 660.0, 55.0, "2027-01-05", 165.0, 55.0, "on_track", 9),
                Reserve("c-tax", "Car tax", "2027-02-03", 190.0, 190.0, 0.0, 0.0, "2027-01-05", 0.0, 0.0, "ahead", 1),
                Reserve("c-local", "Local property tax", "2027-12-10", 310.0, 0.0, 310.0, 26.0, "2027-01-05", 0.0, 26.0, "on_track", 11),
            ),
            buckets = listOf(ReserveBucket("c-service", "Car service and tyres", 396.0, 33.0, 33.0, "")),
            totals = ReserveTotals(81.0, 165.0, 33.0, 120.0, false),
            paydays = listOf("2027-01-05", "2027-02-05"),
        )
    }
}
