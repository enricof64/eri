// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The plan reads of the Plan tab (SPEC §943): subscriptions, «can I afford it?», rules. Read only. */
class FinancePlanTest {
    private val repo = FinanceDemoSource.repository { 0L }

    private fun <T> ready(r: FinanceLoad<T>): T { assertIs<FinanceLoad.Ready<T>>(r); return r.data }

    @Test fun theDemoSubscriptionsAreOrderedAndKeepTheirPriceMoves() = runTest {
        val s = ready(repo.subscriptions())
        assertEquals(3, s.items.size)
        assertEquals(listOf("2026-12-28", "2027-01-03", "2027-03-14"), s.calendar().map { it.nextDue })
        assertEquals("Gym Example", s.ranking().first().name)
        val moved = s.items.mapNotNull { it.priceMove()?.let { m -> it.name to m } }
        assertEquals(listOf("Streaming Plus" to (9.99 to 12.99)), moved)
        assertEquals(1, s.maybe.size)
        assertEquals(setOf("price_up", "renewal"), s.knownEvents().map { it.kind }.toSet())
    }

    @Test fun anUnknownEventKindIsLeftOutAndUnknownFieldsDoNotBreakTheRead() {
        val body = """{"items":[],"events":[{"kind":"from_the_future","sid":"x","basis":"b","extra":1},{"kind":"late","sid":"y","basis":"c"}],"surprise":{"a":1}}"""
        val s = BrainJson.decodeFromString(Subscriptions.serializer(), body)
        assertEquals(listOf("late"), s.knownEvents().map { it.kind })
        assertEquals(0.0, s.yearlyTotal, 0.0)
    }

    @Test fun aSharedPaymentShowsTheViewersPartAndKeepsTheWholeAmount() = runTest {
        val gym = ready(repo.subscriptions()).items.first { it.name == "Gym Example" }
        assertTrue(gym.isShared)
        assertEquals(14.5, gym.amount, 0.0); assertEquals(29.0, gym.totalAmount!!, 0.0); assertEquals(50.0, gym.sharePercent!!, 0.0)
        assertEquals(174.0, gym.yearly, 0.0); assertEquals(348.0, gym.totalYearly!!, 0.0)
        assertTrue(ready(repo.subscriptions()).items.filter { it.name != "Gym Example" }.none { it.isShared })
        assertFalse(SubscriptionItem(amount = 5.0, sharePercent = 100.0, totalAmount = 5.0).isShared)
        assertFalse(SubscriptionItem(amount = 5.0).isShared)                       // an older server sends none of the new fields
    }

    @Test fun theCalendarNeverListsADateBeforeTheDayOfTheAnswer() {
        val body = """{"as_of":"2026-12-29","items":[{"sid":"a","name":"Past","next_due":"2026-11-30"},{"sid":"b","name":"Today","next_due":"2026-12-29"},
            {"sid":"c","name":"Later","next_due":"2027-01-20","expected_on":"2026-12-20","overdue":true},{"sid":"d","name":"Stopped","next_due":null,"expected_on":"2026-11-30","overdue":true}]}"""
        val s = BrainJson.decodeFromString(Subscriptions.serializer(), body)
        assertEquals(listOf("Today", "Later"), s.calendar().map { it.name })
        assertTrue(s.items.first { it.name == "Later" }.overdue)
        assertEquals("2026-12-20", s.items.first { it.name == "Later" }.expectedOn)
        assertNull(s.items.first { it.name == "Stopped" }.nextDue)
    }

    @Test fun aPriceHistoryThatDidNotMoveHasNoPriceMove() {
        val flat = SubscriptionItem(priceHistory = BrainJson.parseToJsonElement("""[["2026-10-01",9.0],["2026-11-01",9.0]]""").let { (it as kotlinx.serialization.json.JsonArray).toList() })
        assertNull(flat.priceMove())
        assertNull(SubscriptionItem().priceMove())
    }

    @Test fun theDemoAnswerIsInCentsAndKeepsItsSteps() = runTest {
        val a = ready(repo.affordability("300", ""))
        assertEquals("tight", a.verdictKey())
        assertEquals(8000L, a.after)
        assertEquals("2026-12-31", a.horizon)
        assertEquals(listOf("L", "B", "R", "E", "V", "C", "safe", "X", "after"), a.shownSteps().map { it.term })
        // the steps add up: liquidity minus what is due is what is safe, minus the amount is what is left
        val by = a.steps.associate { it.term to it.cents }
        assertEquals(by.getValue("safe") + by.getValue("X"), by.getValue("after"))
    }

    @Test fun anUnknownVerdictReadsAsCannotSay() {
        assertEquals("unknown", Afford(verdict = "maybe-someday").verdictKey())
        assertEquals("unknown", Afford().verdictKey())
    }

    @Test fun theAmountIsCheckedLikeTheWebPageDoes() {
        assertEquals("300", parseAffordAmount("300"))
        assertEquals("12.5", parseAffordAmount(" 12,5 "))
        assertEquals("0.01", parseAffordAmount("0.01"))
        for (bad in listOf("", "0", "0,00", "-5", "1.234", "12a", "1234567890", "1e3", ".5")) assertNull(parseAffordAmount(bad), bad)
        assertEquals("", parseAffordDate(""))
        assertEquals("2026-12-31", parseAffordDate("2026-12-31"))
        for (bad in listOf("2026-13-01", "31/12/2026", "2026-1-1", "tomorrow")) assertNull(parseAffordDate(bad), bad)
    }

    @Test fun theAffordControllerRefusesABadAmountWithoutAsking() = runTest {
        val asked = mutableListOf<String>()
        val src = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String { asked += "$path?$query"; return FinanceDemoBudgetJson.bodies.getValue("affordability") }
        }
        val c = AffordController(FinanceRepository(src, "o") { 0L }, this)
        c.setAmount("abc"); c.ask(); advanceUntilIdle()
        assertTrue(c.state.value.invalid)
        assertNull(c.state.value.answer)
        assertTrue(asked.isEmpty())
        c.setAmount("42,5"); c.setDate("2026-12-31"); c.ask(); advanceUntilIdle()
        assertFalse(c.state.value.invalid)
        assertEquals(listOf("affordability?{amount=42.5, date=2026-12-31}"), asked)
        assertIs<FinanceLoad.Ready<Afford>>(c.state.value.answer)
    }

    @Test fun anAnswerIsNeverCachedAndNeverServedFromACopy() = runTest {
        var up = true
        val puts = mutableListOf<String>()
        val cache = object : FinanceCache {
            private val m = HashMap<String, CachedPayload>()
            override fun get(key: String) = m[key]
            override fun put(key: String, payload: CachedPayload) { puts += key; m[key] = payload }
            override fun remove(key: String) { m.remove(key) }
            override fun clear() = m.clear()
        }
        val src = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String =
                if (up) FinanceDemoBudgetJson.bodies.getValue(path) else throw FinanceException(FinanceFailure.UNREACHABLE, "network", "down")
        }
        val r = FinanceRepository(src, "o", cache) { 0L }
        ready(r.affordability("10", ""))
        assertTrue(puts.isEmpty(), "a what-if leaves nothing on the phone: $puts")
        up = false
        assertIs<FinanceLoad.Unavailable>(r.affordability("10", ""))
        // the ordinary reads do keep a copy and serve it offline: the difference is on purpose
        up = true; ready(r.subscriptions()); up = false
        assertIs<FinanceLoad.Ready<Subscriptions>>(r.subscriptions())
        assertEquals(1, puts.size)
    }

    @Test fun theRulesDemoReadsAndTheConditionsAreWrittenOnOneLine() = runTest {
        val r = ready(repo.categoryRules())
        assertEquals(3, r.rules.size)
        assertEquals(7, r.uncategorised)
        assertEquals(listOf("merchant: corner market | text contains: supermarket", "merchant: city transit + amount 1–20", "text contains: cinema"), r.rules.map { conditionsText(it.conditions) })
        assertEquals(listOf(true, true, false), r.rules.map { it.enabled })
        assertEquals("ask", r.rules[1].mode)
    }

    @Test fun nestedGroupsGetBracketsAndGarbageIsEmpty() {
        val t = BrainJson.parseToJsonElement("""{"all":[{"direction":"out"},{"any":[{"day_of_month":5},{"day_of_month":[1,7]}]}]}""")
        assertEquals("direction: out + (day_of_month: 5 | day_of_month: 1–7)", conditionsText(t))
        assertEquals("", conditionsText(null))
        assertEquals("", conditionsText(BrainJson.parseToJsonElement("[1,2]")))
        assertEquals("amount ≥ 5", conditionsText(BrainJson.parseToJsonElement("""{"amount":{"min":5}}""")))
    }

    @Test fun thePlanTabAndItsPartsFollowTheServersCapabilities() {
        fun st(vararg caps: String) = FinanceStatus(enabled = true, capabilities = caps.associateWith { true })
        assertFalse(st().planVisible())
        assertFalse(st("bank_feed", "envelopes").planVisible())
        assertTrue(st("subscriptions").planVisible() && st("affordability").planVisible() && st("plan_rules").planVisible())
        assertEquals(listOf(FinanceTab.OVERVIEW), visibleTabs(st(), FinanceSection.HOME))
        assertEquals(listOf(FinanceTab.OVERVIEW, FinanceTab.PLAN), visibleTabs(st("subscriptions"), FinanceSection.HOME))
        assertEquals(listOf(FinanceTab.OVERVIEW, FinanceTab.CASHFLOW, FinanceTab.SPENDING, FinanceTab.PLAN, FinanceTab.BENI), visibleTabs(st("bank_feed", "plan_rules", "assets"), FinanceSection.HOME))
        // a family scope never gets it: one person's recurring payments and rules are not shared
        assertTrue(FinanceTab.PLAN !in visibleTabs(st("subscriptions", "affordability", "plan_rules"), FinanceSection.FAMILY, demo = true))
        assertTrue(FinanceTab.PLAN in visibleTabs(null, FinanceSection.HOME, demo = true))
    }

    @Test fun theSubscriptionsAndRulesControllersLoadOnceAndReload() = runTest {
        val subs = SubscriptionsController(repo, this)
        subs.start(); subs.start(); advanceUntilIdle()
        assertIs<FinanceLoad.Ready<Subscriptions>>(subs.state.value.subscriptions)
        subs.reload(); advanceUntilIdle()
        assertIs<FinanceLoad.Ready<Subscriptions>>(subs.state.value.subscriptions)
        val rules = RulesController(repo, this)
        rules.start(); advanceUntilIdle()
        assertIs<FinanceLoad.Ready<CategoryRules>>(rules.state.value.rules)
    }

    @Test fun aServerThatDoesNotHaveThePartIsHiddenNotBroken() = runTest {
        val src = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String = throw FinanceException(FinanceFailure.NOT_FOUND, "finance.not_found", "off")
        }
        val r = FinanceRepository(src, "o") { 0L }
        val u = r.subscriptions()
        assertIs<FinanceLoad.Unavailable>(u)
        assertEquals(FinanceReason.NOT_FOUND, u.reason)
    }
}
