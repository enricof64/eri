// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.TextContent
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.Json
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The «Budget» tab's data layer (docs/dev/eri-finance-cashflow.md): models over the demo and over server-shaped bodies, the allowlist, the edits and the controller. */
class FinanceCashflowTest {
    private val repo = FinanceDemoSource.repository { 0L }

    private fun <T> ready(r: FinanceLoad<T>): T { assertIs<FinanceLoad.Ready<T>>(r); return r.data }

    // ── the demo is consistent ──

    @Test fun theDemoSpendableAddsUpToItsTerms() = runTest {
        val s = ready(repo.spendable())
        val t = s.terms
        val u = s.untilPayday!!
        assertEquals(t.l!! - t.r - t.e - t.s - t.g - t.d - t.c - t.p, u.safeToSpendCents)
        assertEquals(69_000, u.safeToSpendCents)
        assertEquals(u.safeToSpendCents / s.period.daysLeft, u.dailyAllowanceCents)
        assertEquals(u.safeToSpendCents, u.dailyAllowanceCents!! * s.period.daysLeft + u.allowanceRemainderCents)
        // every term is the sum of the lines behind it
        assertEquals(t.r, s.lines.r.bills.sumOf { it.cents } + s.lines.r.household)
        assertEquals(t.s, s.lines.s.reserves.sumOf { it.cents } + s.lines.s.irregular)
        assertEquals(t.g, s.lines.g.sumOf { it.cents })
        assertEquals(t.d, s.lines.d.sumOf { it.cents })
        // the month is its own plan, built from its lines
        val m = s.month!!
        assertEquals(m.lines.pool(), m.spendableMonthCents)
        assertEquals(60_000, m.spendableMonthCents)
    }

    @Test fun theDemoForecastBandsAreOrderedAndTheLowestDayIsTheMinimum() = runTest {
        val f = ready(repo.forecast())
        val pool = f.personal!!
        assertEquals(61, pool.series.size)
        assertTrue(f.bands)
        assertTrue(pool.series.all { it.lowCents <= it.expectedCents && it.expectedCents <= it.highCents })
        val min = pool.series.minByOrNull { it.expectedCents }!!
        assertEquals(min.date, pool.lowestDay!!.date)
        assertEquals(min.expectedCents, pool.lowestDay!!.p50Cents)
        assertEquals("below_buffer", pool.warning.level)
        assertEquals(pool.lowestDay!!.date, pool.warning.date)
        // the calendar is the same items by week (Mondays), each week with the balance at its end
        assertTrue(f.calendar.isNotEmpty() && f.calendar.all { it.balanceAfterCents != null })
        assertEquals(setOf("income", "bill"), f.calendar.flatMap { it.items }.map { it.kind }.toSet())
    }

    @Test fun theDemoEnvelopesCarryTheSamePoolAsTheSpendable() = runTest {
        val pool = ready(repo.envelopes("2026-12")).spendable!!
        assertEquals(ready(repo.spendable()).month!!.spendableMonthCents, pool.spendableMonthCents)
        assertEquals(pool.spendableMonthCents - pool.allocatedFlexibleCents, pool.remainderCents)
        val flexible = ready(repo.envelopes("2026-12")).envelopes.filter { it.kind == "flexible" }.sumOf { it.target!! }
        assertEquals(flexible, pool.allocatedFlexibleCents / 100.0, 0.001)
    }

    @Test fun theDemoReservesRecurringAndOccurrencesParse() = runTest {
        val r = ready(repo.cashReserves())
        assertEquals(3, r.reserves.size)
        assertEquals(r.reserves.sumOf { it.setAsideThisPayday }, r.totals.setAsideThisPayday, 0.001)
        assertEquals(r.reserves.sumOf { it.earmarkedSoFar }, r.totals.earmarkedSoFar, 0.001)
        val q = ready(repo.recurringQueue())
        assertEquals(mapOf("regular" to 14, "drifting" to 3, "at_risk" to 1), q.regularityCounts())
        assertEquals(1, q.irregular.size)
        val o = ready(repo.occurrences())
        assertEquals(o.occurrences.size, o.counts.values.sum())
        assertEquals(1, o.counts["late"])
        assertTrue(o.occurrences.any { it.state == "suggested" && it.tx != null })
    }

    // ── bodies as the server sends them ──

    @Test fun aSpendableWithoutABalanceHasNoHeadlineNotAZero() {
        val body = """{"capability":"cashflow","unit":"cents","as_of":"2026-12-22","period":{"start":"2026-12-03","end":"2027-01-05","days_total":33,"days_elapsed":19,"days_left":14,"basis":"fallback"},
            "until_payday":null,"terms":{"L":null,"R":100,"E":0,"S":0,"G":0,"D":0,"C":0,"P":0},"lines":{"R":{"bills":[],"household":0,"household_basis":"none"},"S":{"reserves":[],"irregular":0},"G":[],"D":[],"P":[]},
            "set_aside_this_payday_cents":0,"notes":[],"stale":[],"missing":["no balance for the personal pool"],"estimate":true,"month":null}"""
        val s = BrainJson.decodeFromString(Spendable.serializer(), body)
        assertNull(s.untilPayday)
        assertNull(s.terms.l)
        assertNull(s.terms.safe())
        assertNull(s.month)
        assertEquals(listOf("no balance for the personal pool"), s.missing)
    }

    @Test fun aForecastWithoutBandsIsOneLineAndTheLowestDayKeepsTheEnginesKeys() {
        val body = """{"capability":"cashflow","unit":"cents","as_of":"2026-12-22","engine":"python","bands":false,"estimate":true,"assumptions":{"paths":0},
            "pools":[{"id":"personal","kind":"personal","series":[{"date":"2026-12-22","low_cents":5000,"expected_cents":5000,"high_cents":5000},{"date":"2026-12-23","low_cents":4000,"expected_cents":4000,"high_cents":4000}],
            "lowest_day":{"date":"2026-12-23","p50_cents":4000,"p10_cents":4000},"lowest_day_period":null,"first_below_buffer":{"date":"2026-12-23","probability_bp":10000},"end":{"date":"2026-12-23","low_cents":4000,"expected_cents":4000,"high_cents":4000},
            "warning":{"level":"below_buffer","date":"2026-12-23","text":"your lowest day is below your buffer on 2026-12-23"}}],
            "calendar":[{"week_start":"2026-12-21","items":[{"date":"2026-12-23","label":"Rent","kind":"bill","pool":"personal","source":"occurrence","state":"expected","expected_cents":-1000,"low_cents":-1000,"high_cents":-1000,"probability_bp":10000}],"balance_after_cents":4000}],
            "earmarked_cents":0,"stale":[],"data_gaps":[],"notes":[]}"""
        val f = BrainJson.decodeFromString(Forecast.serializer(), body)
        assertEquals(false, f.bands)
        val p = f.personal!!
        assertEquals(4000, p.lowestDay!!.p50Cents)
        assertEquals(10000, p.firstBelowBuffer!!.probabilityBp)
        assertTrue(p.series.all { it.lowCents == it.expectedCents && it.expectedCents == it.highCents })
        assertEquals(-1000, f.calendar.single().items.single().expectedCents)
    }

    @Test fun reservesRecurringOccurrencesRolesAndTransfersParseAsTheServerSendsThem() {
        val res = BrainJson.decodeFromString(Reserves.serializer(), """{"capability":"cashflow","as_of":"2026-12-22","engine":"rust","estimate":true,
            "reserves":[{"sid":"abc123def456","label":"Car insurance","due":"2027-10-12","planned":660.0,"funded":0.0,"need":660.0,"set_aside_this_payday":55.0,"next_payday":"2027-01-05","earmarked_so_far":165.0,"per_month":55.0,"status":"on_track","catch_up":false,"runway_periods":9,"schedule":[{"payday":"2027-01-05","set_aside":55.0}]}],
            "buckets":[{"sid":"x","label":"Service","annualised":396.0,"per_month":33.0,"reserved":33.0,"reason":"within_cap"}],
            "totals":{"set_aside_this_payday":55.0,"earmarked_so_far":165.0,"irregular_per_month":33.0,"irregular_uncapped_per_month":33.0,"irregular_cap":120.0,"discretionary_monthly":800.0,"over_cap":false},"paydays":["2027-01-05"],"basis":"x"}""")
        assertEquals("on_track", res.reserves.single().status)
        assertEquals(120.0, res.totals.irregularCap)
        val occ = BrainJson.decodeFromString(Occurrences.serializer(), """{"capability":"cashflow","as_of":"2026-12-22","engine":"rust","auto":false,
            "occurrences":[{"occ":"o1","sid":"s1","label":"Streaming","due":"2026-12-24","window":{"from":"2026-12-23","to":"2026-12-25"},"expected":48.0,"low":48.0,"high":48.0,"direction":"out","state":"suggested","tx":"tx1","score":0.9,"delta":0.0,"days_late":0,"confirmed":false,"extra_txs":[]}],
            "counts":{"suggested":1},"basis":"x"}""")
        assertEquals("tx1", occ.occurrences.single().tx)
        val rec = BrainJson.decodeFromString(RecurringQueue.serializer(), """{"capability":"cashflow","as_of":"2026-12-22","engine":"rust",
            "candidates":[{"sid":"c1","cadence":"annual","n":3,"next_due":"2027-10-12","season":{"month":10,"day":12},"drift_bp":300,"range":{"low_cents":1,"expected_cents":2,"high_cents":3},"planned_cents":2,"confidence_bp":8800,"tier":"active","state":"candidate","accept_ready":true,"reasons":["a"],"occurrences":[],"accepted":false,"regularity":{"sid":"c1","class":"regular"}}],
            "irregular":[],"regularity":[{"sid":"c1","class":"drifting","late_n":0,"missing_n":0,"states":{"late":1,"missing":0}}],"basis":"x"}""")
        assertEquals(true, rec.candidates.single().acceptReady)
        assertEquals("drifting", rec.regularity.single().kind)
        val roles = BrainJson.decodeFromString(CashflowRoles.serializer(), """{"capability":"cashflow","as_of":"2026-12-22","engine":"rust",
            "roles":[{"account":"a1","name":"Main","role":"income","roles":["income","spending"],"origin":"person","resolved":{"roles":["income","spending"],"pools":["personal"],"liquidity":"spendable"}}],
            "suggestions":[{"account":"a2","name":"Home","role":"shared_household","roles":["shared_household"],"confidence":"high","reasons":["two_holders"]}],"unassigned":["a3"],"note":"x"}""")
        assertEquals(listOf("income", "spending"), roles.roles.single().roles)
        assertEquals(listOf("a3"), roles.unassigned)
        val tr = BrainJson.decodeFromString(CashflowTransfers.serializer(), """{"capability":"cashflow","as_of":"2026-12-22",
            "pairs":[{"out":"o","in":"i","out_account":"a1","in_account":"a2","amount_cents":30000,"out_day":"2026-12-05","in_day":"2026-12-05","days":0,"class":"pool_flow","kind":"internal","state":"auto","reasons":[],"out_name":"A","in_name":"B","amount":300.0}],
            "queue":[{"outs":["o2"],"ins":["i2","i3"],"amount_cents":12000,"options":[{"out":"o2","in":"i2","days":1},{"out":"o2","in":"i3","days":3}],"truncated":false,"amount":120.0}],
            "neutral":["o","i"],"window_days":3,"engine":"rust","confirmed":[{"out_tx":"a","in_tx":"b","kind":"internal","status":"confirmed","amount":200.0,"out_name":"A","in_name":"B","out_day":"2026-11-12","in_day":"2026-11-12"}]}""")
        assertEquals("pool_flow", tr.pairs.single().kind)
        assertEquals("i3", tr.queue.single().options[1].inTx)
        assertEquals("a", tr.confirmed.single().outTx)
    }

    // ── what leaves the phone ──

    @Test fun theCashflowReadsAreAllowedAndNothingElseOfTheLayerIs() {
        for (p in listOf("status", "period", "roles", "transfers", "recurring", "occurrences", "reserves", "spendable", "forecast", "allocation", "report", "tax")) assertTrue(FinanceApi.allowed("cashflow/$p"), p)
        for (bad in listOf("cashflow/write", "cashflow/../x", "cashflow/spendable/x", "cashflow/roles/a1", "cashflow/tax/candidates", "cashflow/tax/write", "cashflow/")) assertTrue(!FinanceApi.allowed(bad), bad)
        assertTrue(FinanceApi.allowed("cashflow"))
    }

    private val seen = mutableListOf<HttpRequestData>()
    private val jsonHeaders = headersOf(HttpHeaders.ContentType, "application/json")

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = """{"ok":true,"message":"done"}""") =
        FinanceApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(body, status, jsonHeaders) }))

    private fun bodyOf(r: HttpRequestData): JsonObject = Json.parseToJsonElement((r.body as TextContent).text).jsonObject

    @Test fun anEditIsPostedAsExactlyOperationAndArgsWithTheCashflowAllowlist() = runTest {
        api().planCall(false, "role_set", CashflowEdit.RoleSet("a1", listOf("spending")).toArgs())
        api().planCall(true, "occurrence_set", CashflowEdit.OccurrenceSet("s1", "2026-12-24", "skip").toArgs())
        assertEquals(listOf("/v1/finance/view/plan/prepare", "/v1/finance/view/plan/write"), seen.map { it.url.encodedPath })
        assertTrue(seen.all { it.method == HttpMethod.Post && it.headers[HttpHeaders.Authorization] == "Bearer sbmcp_t" })
        for (r in seen) assertEquals(setOf("operation", "args"), bodyOf(r).keys)
        assertEquals("role_set", bodyOf(seen[0])["operation"]!!.jsonPrimitive.content)
        seen.clear()
        for (bad in listOf("limit_set", "category_set", "role_wipe", "")) assertFailsWith<FinanceException> { api().planCall(true, bad, JsonObject(emptyMap())) }
        assertTrue(seen.isEmpty())
    }

    @Test fun everyEditSendsExactlyTheKeysTheServersValidatorAccepts() {
        fun keys(e: CashflowEdit) = e.toArgs().keys
        assertEquals(setOf("account", "roles"), keys(CashflowEdit.RoleSet("a", listOf("income", "spending"))))
        assertEquals(setOf("account"), keys(CashflowEdit.RoleClear("a")))
        assertEquals(setOf("out_tx", "in_tx"), keys(CashflowEdit.PairConfirm("o", "i")))
        assertEquals(setOf("out_tx", "in_tx"), keys(CashflowEdit.PairClear("o", "i")))
        assertEquals(setOf("sid", "due", "action"), keys(CashflowEdit.OccurrenceSet("s", "2026-12-24", "skip", tx = "ignored", amountCents = 5)))
        assertEquals(setOf("sid", "due", "action", "tx"), keys(CashflowEdit.OccurrenceSet("s", "2026-12-24", "confirm", tx = "t", amountCents = 5)))
        assertEquals(setOf("sid", "due", "action", "amount_cents", "paid_on"), keys(CashflowEdit.OccurrenceSet("s", "2026-12-24", "mark_paid", amountCents = 4800, paidOn = "2026-12-24")))
        assertEquals(setOf("sid", "action"), keys(CashflowEdit.RecurringSet("s", "accept", label = "x", amountCents = 1)))
        assertEquals(setOf("sid", "action", "label", "amount_cents", "month", "day"), keys(CashflowEdit.RecurringSet("s", "edit", "x", 100, 10, 12)))
        assertEquals(setOf("sid", "action"), keys(CashflowEdit.ReserveSet("s", "set")))
        assertEquals(setOf("sid", "account", "amount_cents"), keys(CashflowEdit.EarmarkSet("s", "a", 0)))
        assertEquals(setOf("goal", "amount_cents", "kind"), keys(CashflowEdit.GoalContributionSet("g", 14_000)))
        assertEquals(setOf("goal", "amount_cents", "kind", "recurring_sid"), keys(CashflowEdit.GoalContributionSet("g", 14_000, "per_payday", "s")))
        assertEquals(setOf("action", "id"), keys(CashflowEdit.DebtTermsSet(action = "close", id = "7")))
        assertEquals(setOf("action", "label", "kind", "apr_bp", "min_payment_cents"), keys(CashflowEdit.DebtTermsSet(label = "Loan", kind = "loan", aprBp = 450, minPaymentCents = 10_000)))
        assertEquals(setOf("action", "id", "label", "kind", "apr_bp", "min_payment_cents", "due_day", "balance_cents", "recurring_sid"),
            keys(CashflowEdit.DebtTermsSet("set", "7", "Loan", "loan", 450, 10_000, 28, 500_000, "s")))
        // the operation names are the ones of the proxy's allowlist
        assertTrue(listOf(CashflowEdit.RoleSet("a", listOf("income")), CashflowEdit.PairConfirm("o", "i"), CashflowEdit.EarmarkSet("s", "a", 1)).all { it.operation in FinanceApi.CASHFLOW_OPS })
    }

    @Test fun centsGoOutAsIntegersNeverAsDecimals() {
        val args = CashflowEdit.EarmarkSet("s", "a", 16_500).toArgs()
        val p = args["amount_cents"] as JsonPrimitive
        assertEquals("16500", p.content)
        assertTrue(!p.isString)
    }

    // ── the repository maps what the proxy answers ──

    @Test fun aWriteAnswerIsNeverAnAuthErrorAndAStaleOneAsksToPrepareAgain() = runTest {
        val edit = CashflowEdit.OccurrenceSet("s", "2026-12-24", "skip")
        fun repoFor(status: HttpStatusCode, body: String) = FinanceRepository(api(status, body), "o", nowMs = { 0L })
        val prepared = PlanPrepared("occurrence_set", edit.toArgs(), JsonPrimitive("r1"), "p")
        assertEquals(EditResult.Failed(EditFailure.Stale), repoFor(HttpStatusCode.Conflict, """{"error":{"code":"finance.stale","message":"m"}}""").writeEdit(edit, prepared))
        // what the proxy really sends today: a stale write is a 502 with the service's words, a person who approves from the chat is a 409 finance.no_bank_accounts
        assertEquals(EditResult.Failed(EditFailure.Stale), repoFor(HttpStatusCode.BadGateway, """{"error":{"code":"finance.provider_error","message":"the data changed since the request: rev"}}""").writeEdit(edit, prepared))
        assertEquals(EditResult.Failed(EditFailure.NeedsCard), repoFor(HttpStatusCode.Conflict, """{"error":{"code":"finance.no_bank_accounts","message":"no bank account is enabled for you on this server"}}""").writeEdit(edit, prepared))
        assertEquals(EditResult.Failed(EditFailure.NeedsCard), repoFor(HttpStatusCode.Forbidden, """{"error":{"code":"finance.forbidden","message":"m"}}""").writeEdit(edit, prepared))
        assertEquals(EditResult.Failed(EditFailure.Off), repoFor(HttpStatusCode.Forbidden, """{"error":{"code":"finance.personal_only","message":"m"}}""").writeEdit(edit, prepared))
        assertEquals(EditResult.Failed(EditFailure.Off), repoFor(HttpStatusCode.NotFound, """{"error":{"code":"finance.writes_disabled","message":"m"}}""").writeEdit(edit, prepared))
        assertIs<EditResult.Failed>(repoFor(HttpStatusCode.TooManyRequests, """{"error":{"code":"finance.too_many","message":"m"}}""").writeEdit(edit, prepared))
        val bad = repoFor(HttpStatusCode.UnprocessableEntity, """{"error":{"code":"finance.invalid","message":"only mark_paid takes an amount or a date"}}""").prepareEdit(edit)
        assertEquals(EditResult.Failed(EditFailure.Invalid("only mark_paid takes an amount or a date")), bad)
        assertIs<EditResult.Ok<PlanDone>>(repoFor(HttpStatusCode.OK, """{"ok":true,"message":"done"}""").writeEdit(edit, prepared))
    }

    @Test fun theWriteCarriesTheRevisionOfItsPrepareAndTheClientsOwnArguments() = runTest {
        val r = FinanceRepository(api(), "o", nowMs = { 0L })
        val edit = CashflowEdit.ReserveSet("s", "set")
        r.writeEdit(edit, PlanPrepared("reserve_set", edit.toArgs(), JsonPrimitive("abc123"), "p"))
        val args = bodyOf(seen.last())["args"]!!.jsonObject
        assertEquals(setOf("sid", "action", "rev"), args.keys)
        assertEquals("abc123", args["rev"]!!.jsonPrimitive.content)
    }

    @Test fun aNewDebtIsWrittenWithItsOwnArgumentsNotTheCleanedOnesOfThePrepare() = runTest {
        // the server's prepare answers a new debt with "id": "" and balance_cents null, which its own validator refuses on the way back; and a numeric revision
        val edit = CashflowEdit.DebtTermsSet(label = "Car loan", kind = "loan", minPaymentCents = 10_000)
        val cleaned = Json.parseToJsonElement("""{"action":"set","id":"","label":"Car loan","kind":"loan","apr_bp":0,"min_payment_cents":10000,"due_day":null,"balance_cents":null,"recurring_sid":""}""").jsonObject
        val prepared = BrainJson.decodeFromString(PlanPrepared.serializer(), """{"operation":"debt_terms_set","args":$cleaned,"rev":12,"preview":"p"}""")
        FinanceRepository(api(), "o", nowMs = { 0L }).writeEdit(edit, prepared)
        val args = bodyOf(seen.last())["args"]!!.jsonObject
        assertEquals(setOf("action", "label", "kind", "apr_bp", "min_payment_cents", "rev"), args.keys)
        val rev = args["rev"] as JsonPrimitive
        assertEquals("12", rev.content)
        assertTrue(!rev.isString)
        assertEquals("10000", (args["min_payment_cents"] as JsonPrimitive).content)
    }

    @Test fun aDetectedCostIsNamedByItsDisplayNameAndNeverBlankByAccident() {
        val body = """{"capability":"cashflow","as_of":"2026-12-22","candidates":[{"sid":"c1","key":"acme insurance","display":"Acme Insurance","cadence":"annual","next_due":"2027-10-12","planned_cents":69300,"yearly_cents":69300,"confidence_bp":8800,"tier":"active","state":"candidate","accept_ready":true,"reasons":[]}],
            "irregular":[{"sid":"c2","key":"garage","cadence":"irregular","annualised_cents":39600}],"regularity":[]}"""
        val q = BrainJson.decodeFromString(RecurringQueue.serializer(), body)
        assertEquals("Acme Insurance", q.candidates.single().title)
        assertEquals(69_300, q.candidates.single().yearlyCents)
        assertEquals("garage", q.irregular.single().title)
        assertEquals("", RecurringCandidate(sid = "x").title)
    }

    @Test fun theCashTabIsBudgetOnlyWithTheLayerOnOrInTheDemoAndNeverInTheFamilyScope() {
        fun st(vararg caps: String) = FinanceStatus(enabled = true, capabilities = caps.associateWith { true })
        assertEquals(CashTabMode.FLOWS, cashTabMode(null, FinanceSection.HOME))
        assertEquals(CashTabMode.FLOWS, cashTabMode(st("bank_feed"), FinanceSection.HOME))
        assertEquals(CashTabMode.BUDGET, cashTabMode(st("bank_feed", "cashflow"), FinanceSection.HOME))
        assertEquals(CashTabMode.BUDGET, cashTabMode(null, FinanceSection.HOME, demo = true))
        assertEquals(CashTabMode.FLOWS, cashTabMode(st("cashflow"), FinanceSection.FAMILY))
        assertEquals(CashTabMode.FLOWS, cashTabMode(st("cashflow"), FinanceSection.FAMILY, demo = true))
    }

    // ── the controller ──

    @Test fun theControllerReadsOnlyThePartsThatAreOn() = runTest {
        val src = object : FinanceSource {
            val asked = mutableListOf<String>()
            override suspend fun fetch(path: String, query: Map<String, String>): String {
                asked += path
                if (path == "cashflow/status") return """{"capability":"cashflow","parts":{"plan":true,"forecast":false,"reserves":false,"roles":true}}"""
                return FinanceDemoSource().fetch(path, query)
            }
        }
        val c = CashflowController(FinanceRepository(src, "o", nowMs = { 0L }), this)
        c.start(); advanceUntilIdle()
        val s = c.state.value
        assertIs<FinanceLoad.Ready<Spendable>>(s.spendable)
        assertIs<FinanceLoad.Ready<CashflowRoles>>(s.roles)
        assertTrue(s.forecast.isHidden() && s.reserves.isHidden() && s.recurring.isHidden() && s.occurrences.isHidden())
        assertTrue("cashflow/forecast" !in src.asked && "cashflow/reserves" !in src.asked)
        c.stop()
    }

    @Test fun aMissingStatusHidesEverythingSoTheTabFallsBackToFlussi() = runTest {
        val src = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String =
                throw FinanceException(FinanceFailure.NOT_FOUND, "finance.not_found", "x")
        }
        val c = CashflowController(FinanceRepository(src, "o", nowMs = { 0L }), this)
        c.start(); advanceUntilIdle()
        val s = c.state.value
        assertTrue(s.status.isHidden() && s.spendable.isHidden() && s.forecast.isHidden() && s.roles.isHidden())
        c.stop()
    }

    @Test fun anEditIsPreparedThenConfirmedThenEverythingIsReadAgain() = runTest {
        val c = CashflowController(repo, this)
        c.start(); advanceUntilIdle()
        assertEquals(1, ready(c.state.value.roles).suggestions.size)
        c.propose(CashflowEdit.RoleSet("a-home", listOf("shared_household"))); advanceUntilIdle()
        val pending = c.state.value.pending!!
        assertTrue(pending.prepared.preview.isNotBlank())
        // nothing changed yet: a prepare writes nothing
        assertEquals(1, ready(c.state.value.roles).suggestions.size)
        c.confirm(); advanceUntilIdle()
        assertNull(c.state.value.pending)
        assertEquals(1, c.state.value.saved)
        val roles = ready(c.state.value.roles)
        assertTrue(roles.suggestions.isEmpty())
        assertEquals(listOf("shared_household"), roles.roles.single { it.account == "a-home" }.roles)
        c.stop()
    }

    @Test fun anEditRefreshesInPlaceWithoutBlankingTheScreen() = runTest {
        val seenStates = mutableListOf<CashflowUi>()
        val c = CashflowController(repo, this)
        c.start(); advanceUntilIdle()
        c.propose(CashflowEdit.OccurrenceSet("s-stream", "2026-12-24", "skip")); advanceUntilIdle()
        c.confirm()
        // right after the write the old figures are still there: no spinner, no lost scroll position
        advanceUntilIdle()
        seenStates += c.state.value
        assertIs<FinanceLoad.Ready<Occurrences>>(seenStates.single().occurrences)
        assertEquals("skipped", ready(c.state.value.occurrences).occurrences.single { it.sid == "s-stream" }.state)
        c.stop()
    }

    @Test fun cancellingAPendingEditChangesNothing() = runTest {
        val c = CashflowController(repo, this)
        c.start(); advanceUntilIdle()
        c.propose(CashflowEdit.OccurrenceSet("s-stream", "2026-12-24", "mark_paid")); advanceUntilIdle()
        c.cancel()
        assertNull(c.state.value.pending)
        assertEquals("expected", ready(c.state.value.occurrences).occurrences.single { it.sid == "s-stream" }.state)
        c.stop()
    }

    @Test fun markingABillAsPaidShowsUpOnTheNextRead() = runTest {
        val c = CashflowController(repo, this)
        c.start(); advanceUntilIdle()
        c.propose(CashflowEdit.OccurrenceSet("s-stream", "2026-12-24", "mark_paid")); advanceUntilIdle()
        val before = c.state.value
        c.confirm(); advanceUntilIdle()
        val o = ready(c.state.value.occurrences)
        assertEquals("manual_paid", o.occurrences.single { it.sid == "s-stream" }.state)
        assertEquals(o.occurrences.size, o.counts.values.sum())
        c.stop()
    }

    @Test fun aStaleWritePreparesAgainAndAskedForConfirmationAgain() = runTest {
        var writes = 0
        val inner = FinanceDemoSource()
        val src = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>) = inner.fetch(path, query)
            override suspend fun planCall(write: Boolean, operation: String, args: JsonObject): String {
                if (write && writes++ == 0) throw FinanceException(FinanceFailure.SERVER, "finance.stale", "m", status = 409)
                return inner.planCall(write, operation, args)
            }
        }
        val c = CashflowController(FinanceRepository(src, "o", nowMs = { 0L }), this)
        c.start(); advanceUntilIdle()
        c.propose(CashflowEdit.RecurringSet("c-ins", "accept")); advanceUntilIdle()
        c.confirm(); advanceUntilIdle()
        assertEquals(EditFailure.Stale, c.state.value.failure)
        assertTrue(c.state.value.pending != null)
        assertEquals(0, c.state.value.saved)
        c.confirm(); advanceUntilIdle()
        assertEquals(1, c.state.value.saved)
        assertEquals(true, ready(c.state.value.recurring).candidates.single { it.sid == "c-ins" }.accepted)
        c.stop()
    }

    @Test fun theLayerAndWriteCapabilitiesComeFromTheStatus() {
        fun st(vararg caps: String) = FinanceStatus(enabled = true, capabilities = caps.associateWith { true })
        assertTrue(!st("bank_feed").cashflowLayerVisible())
        assertTrue(st("cashflow").cashflowLayerVisible())
        assertTrue(!st("cashflow").cashflowEditable())
        assertTrue(st("cashflow", "app_writes").cashflowEditable())
    }

    // ── CF8 and CF9: the Allocation and the monthly report ──

    @Test fun theAllocationEditsSendExactlyTheKeysTheServersValidatorAccepts() {
        val set = CashflowEdit.AllocationSet(listOf("food" to 17_050L, "eat" to 20_000L)).toArgs()
        assertEquals(setOf("targets"), set.keys)                       // no month: only the current month has a pool
        val rows = set["targets"] as kotlinx.serialization.json.JsonArray
        assertTrue(rows.all { (it as JsonObject).keys == setOf("id", "target_cents") })
        assertEquals("17050", ((rows[0] as JsonObject)["target_cents"] as JsonPrimitive).content)   // an integer, never 17050.0
        assertTrue(CashflowEdit.AllocationReduce.toArgs().isEmpty())
        assertTrue(listOf(CashflowEdit.AllocationSet(emptyList()), CashflowEdit.AllocationReduce).all { it.operation in FinanceApi.CASHFLOW_OPS })
    }

    @Test fun theDemoAllocationIsConsistentAndItsReductionNeverGoesBelowWhatIsSpent() = runTest {
        val a = ready(repo.monthAllocation())
        assertEquals(60_000L, a.poolCents)
        assertEquals(a.flexible.sumOf { it.targetCents }, a.allocatedCents)
        assertEquals(a.poolCents!! - a.allocatedCents, a.remainderCents)
        assertEquals(500L, a.overCents)
        val plan = a.reduceChoice()!!
        assertTrue(plan.fits)
        assertEquals(a.overCents, plan.preview.sumOf { it.targetCents - it.newCents })
        for (p in plan.preview) assertTrue(p.newCents >= a.flexible.single { it.id == p.id }.spentCents)
        assertTrue(a.editable() && a.hasSuggestion())
        assertTrue(a.flexible.sumOf { it.suggestedCents!! } <= a.poolCents!!)
    }

    @Test fun anAllocationBodyAsTheServerSendsItParsesAndTheEnglishBannerSentenceIsIgnored() {
        val body = """{"capability":"cashflow","unit":"cents","estimate":true,"month":"2026-12","current":true,"pool_cents":60000,"allocated_cents":60500,
            "flexible":[{"id":"a","name":"Food","target_cents":50000,"spent_cents":1000,"available_cents":49000,"suggested_cents":45000},{"id":"b","name":"Fun","target_cents":10500,"spent_cents":0,"available_cents":10500,"suggested_cents":9000}],
            "remainder_cents":-500,"unassigned_cents":0,"over_cents":500,"suggestion":{"scaled":true,"total_cents":54000,"applied":false},
            "banner":{"text":"your allocation is 5.00 above your spendable month","over_cents":500,"choices":[
              {"kind":"reduce_proportionally","operation":"allocation_reduce","fits":false,"unfit_cents":100,"preview":[{"id":"a","target_cents":50000,"new_cents":49800}]},
              {"kind":"edit_by_hand","operation":"allocation_set"}]},"basis":"x"}"""
        val a = BrainJson.decodeFromString(MonthAllocation.serializer(), body)
        assertEquals(500L, a.overCents)
        val plan = a.reduceChoice()!!
        assertTrue(!plan.fits && plan.unfitCents == 100L && plan.preview.single().newCents == 49_800L)
        // without a pool nothing is compared and nothing is offered
        val none = BrainJson.decodeFromString(MonthAllocation.serializer(), """{"month":"2026-11","current":false,"pool_cents":null,"allocated_cents":0,"flexible":[],"remainder_cents":null,"over_cents":0,"banner":null}""")
        assertNull(none.poolCents); assertNull(none.reduceChoice()); assertTrue(!none.editable() && !none.hasSuggestion())
        // a positive remainder is fine: no reduction is offered
        val slack = a.copy(poolCents = 90_000, overCents = 0, remainderCents = 29_500, unassignedCents = 29_500, banner = null)
        assertNull(slack.reduceChoice())
    }

    @Test fun theDemoReportHasABestMonthThatIsNeverAPartialOne() = runTest {
        val r = ready(repo.monthReport(12))
        assertEquals(12, r.months.size)
        assertEquals("2026-05", r.bestMonth!!.month)
        assertEquals(r.months.single { it.month == "2026-05" }.keptCents, r.bestMonth!!.keptCents)
        assertTrue(!r.months.first().full && r.months.last().current && !r.months.last().full)
        assertTrue(r.months.all { it.keptCents == it.inCents - it.billsCents - it.spendingCents })
        assertEquals(r.months.sumOf { m -> m.byEnvelope.sumOf { it.cents } }, r.donut.totalCents)
        assertTrue(r.donut.parts.first().uncategorised())
        assertEquals(11_400L, r.current()!!.setAsideCents)
        // the set-aside is a plan: it is not subtracted from what was kept
        assertEquals(r.current()!!.inCents - r.current()!!.billsCents - r.current()!!.spendingCents, r.current()!!.keptCents)
        // a month with no income has no share, not a zero
        val m = BrainJson.decodeFromString(ReportMonth.serializer(), """{"month":"2026-11","full":true,"in_cents":0,"bills_cents":0,"spending_cents":500,"kept_cents":-500,"recurring_share_bp":null,"by_envelope":[]}""")
        assertNull(m.recurringShareBp); assertTrue(m.hasMovements())
        assertNull(BrainJson.decodeFromString(MonthReport.serializer(), """{"months":[],"best_month":null}""").bestMonth)
    }

    @Test fun theControllerReadsTheAllocationOnlyWithTheEnvelopesAndEditsItInTwoSteps() = runTest {
        val off = CashflowController(repo, this)
        off.start(); advanceUntilIdle()
        assertTrue(off.state.value.allocation.isHidden())              // no envelopes: the screen keeps the read-only card
        assertIs<FinanceLoad.Ready<MonthReport>>(off.state.value.report)
        off.stop()
        val c = CashflowController(repo, this)
        c.start(envelopes = true); advanceUntilIdle()
        assertEquals(500L, ready(c.state.value.allocation).overCents)
        c.propose(CashflowEdit.AllocationReduce); advanceUntilIdle()
        assertEquals(500L, ready(c.state.value.allocation).overCents)       // a prepare writes nothing
        c.confirm(); advanceUntilIdle()
        val after = ready(c.state.value.allocation)
        assertEquals(0L, after.overCents)
        assertNull(after.reduceChoice())
        c.propose(CashflowEdit.AllocationSet(listOf("gift" to 1_000L))); advanceUntilIdle()
        c.confirm(); advanceUntilIdle()
        assertEquals(1_000L, ready(c.state.value.allocation).flexible.single { it.id == "gift" }.targetCents)
        c.stop()
    }

    @Test fun theReportWindowReadsOnlyTheReportAgain() = runTest {
        val src = object : FinanceSource {
            val asked = mutableListOf<Pair<String, Map<String, String>>>()
            override suspend fun fetch(path: String, query: Map<String, String>): String { asked += path to query; return FinanceDemoSource().fetch(path, query) }
        }
        val c = CashflowController(FinanceRepository(src, "o", nowMs = { 0L }), this)
        c.start(); advanceUntilIdle()
        src.asked.clear()
        c.setReportMonths(24); advanceUntilIdle()
        assertEquals(listOf("cashflow/report" to mapOf("months" to "24")), src.asked)
        assertEquals(24, c.state.value.reportMonths)
        c.stop()
    }

    @Test fun theReportWindowGoesOutAsTheMonthsQueryKey() = runTest {
        seen.clear()
        val a = FinanceApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond("""{"months":[]}""", HttpStatusCode.OK, jsonHeaders) }))
        FinanceRepository(a, "o", nowMs = { 0L }).monthReport(24)
        assertEquals("/v1/finance/view/cashflow/report", seen.single().url.encodedPath)
        assertEquals("24", seen.single().url.parameters["months"])
    }

    @Test fun theForecastIsReadOnlyWhenTheCashViewAsksForIt() = runTest {
        val src = object : FinanceSource {
            val asked = mutableListOf<String>()
            override suspend fun fetch(path: String, query: Map<String, String>): String { asked += path; return FinanceDemoSource().fetch(path, query) }
        }
        val c = CashflowController(FinanceRepository(src, "o", nowMs = { 0L }), this)
        c.start(); advanceUntilIdle()
        assertTrue(src.asked.none { it.startsWith("cashflow/forecast") }, "the month view never reads the forecast")
        assertIs<FinanceLoad.Loading>(c.state.value.forecast)
        c.wantForecast(); advanceUntilIdle()
        assertTrue(src.asked.any { it.startsWith("cashflow/forecast") })
        assertIs<FinanceLoad.Ready<Forecast>>(c.state.value.forecast)
        c.stop()
    }
}
