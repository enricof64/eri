// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The household view in the shared core (SPEC §917, §923): models, rules of what a row says, the one write, the privacy shape. */
class FinanceHouseholdTest {
    private val repo = FinanceDemoSource.repository { 0L }

    private fun <T> ready(r: FinanceLoad<T>): T {
        assertIs<FinanceLoad.Ready<T>>(r)
        return r.data
    }

    private fun member(shared: Boolean = true, waiting: Boolean = false, net: Double? = 10.0, stale: Int? = 0) =
        HouseholdMember(person = "Alice", shared = shared, waiting = waiting, total = net, net = net, financial = net, asOf = "2026-12-10", staleDays = stale)

    // ── privacy: the models have no field for what must never cross ─────────

    @Test fun theModelsHaveNoFieldForAnotherAdultsAccountsMovementsCategoriesOrMerchants() {
        val banned = setOf("accounts", "account", "movements", "transactions", "days", "items", "category", "categories", "merchant", "payee", "counterparty", "note", "description")
        for (d in listOf(Household.serializer().descriptor, HouseholdMember.serializer().descriptor, HouseholdJoint.serializer().descriptor)) {
            val names = (0 until d.elementsCount).map { d.getElementName(it) }
            assertTrue(names.none { it in banned }, "${d.serialName} has ${names.filter { it in banned }}")
        }
        // a member is exactly this and nothing more
        assertEquals(
            listOf("person", "is_me", "shared", "waiting", "total", "net", "financial", "as_of", "stale_days"),
            HouseholdMember.serializer().descriptor.let { d -> (0 until d.elementsCount).map { d.getElementName(it) } },
        )
    }

    @Test fun aResponseThatSneaksAccountsOrMerchantsInIsStillParsedWithoutThem() {
        val json = FinanceDemoHousehold.SHARING.replaceFirst(
            "\"person\": \"Bob\"", "\"merchant\": \"Corner Shop\", \"accounts\": [{\"name\": \"Secret savings\"}], \"person\": \"Bob\"",
        )
        val h = BrainJson.decodeFromString(Household.serializer(), json)
        assertEquals("Bob", h.members[1].person)
        assertFalse(h.toString().contains("Corner Shop") || h.toString().contains("Secret savings"))
    }

    // ── what the demo says, through the repository ──────────────────────────

    @Test fun demoHouseholdParsesWithJointAccountNotCounted() = runTest {
        val h = ready(repo.household())
        assertEquals("home", h.householdId)
        assertTrue(h.mySharing)
        assertEquals(listOf(MemberKind.FIGURES, MemberKind.NOT_SHARED), h.members.map { it.kind() })
        assertEquals(listOf("total", "net", "financial"), h.headlineTotals().map { it.view })
        assertEquals(98000.0, h.total("net")!!.value)
        assertTrue(h.headlineTotals().all { it.basis.excludes.isNotEmpty() && it.basis.source.isNotBlank() && it.basis.asOf != null })
        val j = h.joint.single()
        assertFalse(j.counted)
        assertEquals("not_all_holders_shared", j.reason)
        assertEquals(listOf("Alice", "Bob"), j.holders)
        assertEquals("Alice", h.me()!!.person)
        assertNull(h.members[1].net)
    }

    // ── the rules ───────────────────────────────────────────────────────────

    @Test fun aMemberRowIsNotSharedWaitingOrFigures() {
        assertEquals(MemberKind.NOT_SHARED, member(shared = false, net = null).kind())
        assertEquals(MemberKind.NOT_SHARED, member(shared = false, net = 5.0).kind())   // a figure of somebody who stopped sharing is never drawn
        assertEquals(MemberKind.WAITING, member(waiting = true, net = null).kind())
        assertEquals(MemberKind.WAITING, member(waiting = false, net = null).kind())    // a missing figure is never a zero
        assertEquals(MemberKind.WAITING, member(waiting = true, net = 5.0).kind())
        assertEquals(MemberKind.FIGURES, member().kind())
        assertEquals(MemberKind.FIGURES, member(net = 0.0).kind())                      // a real zero is a figure
    }

    @Test fun theStaleChipStartsAtSevenDays() {
        assertFalse(member(stale = null).isStale())
        assertFalse(member(stale = 6).isStale())
        assertTrue(member(stale = 7).isStale())
        assertTrue(member(stale = 40).isStale())
    }

    private fun household(vararg members: HouseholdMember, mine: Boolean = true, totals: List<TotalLine> = emptyList()) =
        Household(meta = FinanceMeta(), householdId = "h", mySharing = mine, members = members.toList(), totals = totals)

    @Test fun nobodySharingMeansNoTotalsEvenIfTheServerSentSome() {
        val totals = HOUSEHOLD_VIEWS.map { TotalLine(it, 1.0) }
        assertTrue(household(member(shared = false, net = null), totals = totals).headlineTotals().isEmpty())
        assertTrue(household(member(waiting = true, net = null), totals = totals).headlineTotals().isEmpty())
        assertEquals(HOUSEHOLD_VIEWS, household(member(), totals = totals.reversed()).headlineTotals().map { it.view })
    }

    @Test fun aMissingTotalIsLeftOutNotZero() {
        val h = household(member(), totals = listOf(TotalLine("net", 1.0)))
        assertEquals(listOf("net"), h.headlineTotals().map { it.view })
    }

    @Test fun myFiguresWaitingNeedsMyRowToWait() {
        assertTrue(household(member().copy(isMe = true, waiting = true)).myFiguresWaiting())
        assertFalse(household(member().copy(isMe = true)).myFiguresWaiting())
        assertFalse(household(member().copy(isMe = false, waiting = true)).myFiguresWaiting())
        assertFalse(household().myFiguresWaiting())
    }

    @Test fun theTabShowsOnlyWhenTheServerDeclaresIt() {
        fun status(caps: Map<String, Boolean>) = FinanceStatus(enabled = true, capabilities = caps)
        assertFalse(status(emptyMap()).householdVisible())
        assertFalse(status(mapOf("household" to false)).householdVisible())
        assertFalse(status(mapOf("net_worth" to true)).householdVisible())
        assertTrue(status(mapOf("household" to true)).householdVisible())
        assertFalse(FinanceStatus().householdVisible())
    }

    @Test fun demoStatusDoesNotDeclareTheHouseholdSoNothingAppearsByGuess() = runTest {
        assertFalse(ready(repo.status()).householdVisible())
    }

    // ── the one write ───────────────────────────────────────────────────────

    @Test fun theSwitchShowsWhatTheServerAnsweredAndReplacesTheCachedCopy() = runTest {
        val off = ready(repo.setHouseholdSharing(false))
        assertFalse(off.mySharing)
        assertTrue(off.headlineTotals().isEmpty())
        assertEquals(MemberKind.NOT_SHARED, off.me()!!.kind())
        // the next read after a failure would show the cache: it must already be the new state
        val failing = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String = throw FinanceException(FinanceFailure.UNREACHABLE, "network", "x")
        }
        val shared = HashMap<String, CachedPayload>()
        val cache = object : FinanceCache {
            override fun get(key: String) = shared[key]
            override fun put(key: String, payload: CachedPayload) { shared[key] = payload }
            override fun remove(key: String) { shared.remove(key) }
            override fun clear() = shared.clear()
        }
        val withCache = FinanceRepository(FinanceDemoSource(), "alice", cache) { 0L }
        withCache.setHouseholdSharing(false)
        val offline = FinanceRepository(failing, "alice", cache) { 86_400_000L * 2 }.household()
        assertIs<FinanceLoad.Ready<Household>>(offline)
        assertFalse(offline.data.mySharing)
        assertEquals(2, offline.offline!!.daysOld)
    }

    @Test fun aWriteThatFailsChangesNothingAndNothingIsCached() = runTest {
        val refusing = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String = FinanceDemoSource().fetch(path, query)
            override suspend fun setHouseholdSharing(include: Boolean): String = throw FinanceException(FinanceFailure.UNREACHABLE, "network", "x")
        }
        val r = FinanceRepository(refusing, "alice") { 0L }
        val before = ready(r.household())
        val res = r.setHouseholdSharing(false)
        assertIs<FinanceLoad.Unavailable>(res)
        assertEquals(FinanceReason.UNREACHABLE, res.reason)
        assertEquals(before, ready(r.household()))
    }

    @Test fun aSourceThatCannotWriteRefuses() = runTest {
        val readOnly = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String = ""
        }
        val res = FinanceRepository(readOnly, "alice") { 0L }.setHouseholdSharing(true)
        assertIs<FinanceLoad.Unavailable>(res)
        assertEquals(FinanceReason.INVALID, res.reason)
    }

    // ── the controller ──────────────────────────────────────────────────────

    @Test fun controllerLoadsOnceAndTurnsSharingOffAndOn() = runTest {
        val c = HouseholdController(repo, this)
        c.start(); c.start()
        advanceUntilIdle()
        assertTrue(ready(c.state.value.household).mySharing)
        c.setSharing(true)                                       // already the state: nothing to write
        assertFalse(c.state.value.saving)
        c.setSharing(false)
        assertTrue(c.state.value.saving)
        advanceUntilIdle()
        assertFalse(c.state.value.saving)
        assertFalse(ready(c.state.value.household).mySharing)
        c.setSharing(true)
        advanceUntilIdle()
        assertTrue(ready(c.state.value.household).mySharing)
    }

    @Test fun aSecondPressWhileSavingIsIgnored() = runTest {
        var writes = 0
        val counting = object : FinanceSource {
            val demo = FinanceDemoSource()
            override suspend fun fetch(path: String, query: Map<String, String>) = demo.fetch(path, query)
            override suspend fun setHouseholdSharing(include: Boolean): String { writes++; return demo.setHouseholdSharing(include) }
        }
        val c = HouseholdController(FinanceRepository(counting, "alice") { 0L }, this)
        c.start(); advanceUntilIdle()
        c.setSharing(false); c.setSharing(false); c.setSharing(true)
        advanceUntilIdle()
        assertEquals(1, writes)
    }

    @Test fun aFailedWriteKeepsTheScreenAndSaysSo() = runTest {
        val refusing = object : FinanceSource {
            val demo = FinanceDemoSource()
            override suspend fun fetch(path: String, query: Map<String, String>) = demo.fetch(path, query)
            override suspend fun setHouseholdSharing(include: Boolean): String = throw FinanceException(FinanceFailure.SERVER, "finance.unavailable", "x")
        }
        val c = HouseholdController(FinanceRepository(refusing, "alice") { 0L }, this)
        c.start(); advanceUntilIdle()
        c.setSharing(false); advanceUntilIdle()
        assertTrue(c.state.value.saveFailed)
        assertFalse(c.state.value.saving)
        assertTrue(ready(c.state.value.household).mySharing)      // nothing changed: no optimistic flip
        c.setSharing(false); advanceUntilIdle()                   // a new try is allowed
    }

    @Test fun neverWritesFromAnOfflineCopyOrBeforeTheFirstAnswer() = runTest {
        var writes = 0
        var up = true
        val flaky = object : FinanceSource {
            val demo = FinanceDemoSource()
            override suspend fun fetch(path: String, query: Map<String, String>) =
                if (up) demo.fetch(path, query) else throw FinanceException(FinanceFailure.UNREACHABLE, "network", "x")
            override suspend fun setHouseholdSharing(include: Boolean): String { writes++; return demo.setHouseholdSharing(include) }
        }
        val c = HouseholdController(FinanceRepository(flaky, "alice") { 0L }, this)
        c.setSharing(false)                                      // nothing loaded yet
        up = true
        c.start(); advanceUntilIdle()
        up = false
        c.reload(); advanceUntilIdle()
        val s = c.state.value.household
        assertIs<FinanceLoad.Ready<Household>>(s)
        assertNotNull(s.offline)
        c.setSharing(false); advanceUntilIdle()
        assertEquals(0, writes)
    }
}
