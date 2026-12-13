// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class FinanceRepositoryTest {
    /** A source that serves the demo until told to fail with a given failure; counts the reads. */
    private class Scripted : FinanceSource {
        var failure: FinanceFailure? = null
        var body: String? = null
        val reads = mutableListOf<String>()
        private val demo = FinanceDemoSource()
        override suspend fun fetch(path: String, query: Map<String, String>): String {
            reads += path + query.entries.sortedBy { it.key }.joinToString(",", "?") { it.key + "=" + it.value }
            failure?.let { throw FinanceException(it, "code.$it", "failed") }
            return body ?: demo.fetch(path, query)
        }
    }

    private var now = 1_000_000_000_000L
    private val source = Scripted()
    private val cache = MemoryFinanceCache()
    private fun repo(owner: String = "alice") = FinanceRepository(source, owner, cache) { now }

    @Test fun aFreshAnswerIsNotOffline() = runTest {
        val r = repo().goals()
        assertIs<FinanceLoad.Ready<Goals>>(r)
        assertNull(r.offline)
    }

    @Test fun unreachableServesTheLastGoodPayloadWithItsAge() = runTest {
        val repo = repo()
        repo.goals()
        source.failure = FinanceFailure.UNREACHABLE
        now += 3 * FinanceDates.DAY_MS + 5_000
        val r = repo.goals()
        assertIs<FinanceLoad.Ready<Goals>>(r)
        val off = assertNotNull(r.offline)
        assertEquals(3, off.daysOld)
        assertEquals(2, r.data.goals.size)
    }

    @Test fun timeoutAndServerErrorAlsoServeTheCache() = runTest {
        val repo = repo()
        repo.accounts()
        for (f in listOf(FinanceFailure.TIMEOUT, FinanceFailure.SERVER)) {
            source.failure = f
            assertIs<FinanceLoad.Ready<Accounts>>(repo.accounts())
        }
    }

    @Test fun unreachableWithNothingCachedIsUnavailable() = runTest {
        source.failure = FinanceFailure.UNREACHABLE
        val r = repo().goals()
        assertIs<FinanceLoad.Unavailable>(r)
        assertEquals(FinanceReason.UNREACHABLE, r.reason)
    }

    @Test fun theSwitchOffShowsNotActiveAndDropsTheCachedPayload() = runTest {
        val repo = repo()
        repo.goals()
        source.failure = FinanceFailure.DISABLED
        val r = repo.goals()
        assertIs<FinanceLoad.Unavailable>(r)
        assertEquals(FinanceReason.DISABLED, r.reason)
        source.failure = FinanceFailure.UNREACHABLE
        assertIs<FinanceLoad.Unavailable>(repo.goals())      // the stale payload is gone: it would hide the reason
    }

    @Test fun notLinkedAndAuthAreNeverServedFromTheCache() = runTest {
        val repo = repo()
        repo.attention()
        for ((f, why) in listOf(FinanceFailure.NOT_LINKED to FinanceReason.NOT_LINKED, FinanceFailure.AUTH to FinanceReason.AUTH,
            FinanceFailure.NO_BANK_ACCOUNTS to FinanceReason.NO_BANK_ACCOUNTS)) {
            source.failure = null
            repo.attention()
            source.failure = f
            val r = repo.attention()
            assertIs<FinanceLoad.Unavailable>(r)
            assertEquals(why, r.reason)
        }
    }

    @Test fun aPayloadIsNeverReadForAnotherOwner() = runTest {
        repo("alice").goals()
        source.failure = FinanceFailure.UNREACHABLE
        assertIs<FinanceLoad.Unavailable>(repo("bob").goals())
        assertIs<FinanceLoad.Ready<Goals>>(repo("alice").goals())
    }

    @Test fun aNotAContractAnswerIsDecodeAndIsNotCached() = runTest {
        source.body = """{"unexpected": true}"""
        val repo = repo()
        val r = repo.goals()
        assertIs<FinanceLoad.Unavailable>(r)
        assertEquals(FinanceReason.DECODE, r.reason)
        source.body = null
        source.failure = FinanceFailure.UNREACHABLE
        assertIs<FinanceLoad.Unavailable>(repo.goals())
    }

    @Test fun theCacheKeyDoesNotDependOnTheOrderOfTheQuery() = runTest {
        val repo = repo()
        repo.load("accounts/a-pea/bank", mapOf("q" to "a", "direction" to "in"), BankAccount.serializer())
        source.failure = FinanceFailure.UNREACHABLE
        val r = repo.load("accounts/a-pea/bank", mapOf("direction" to "in", "q" to "a"), BankAccount.serializer())
        assertIs<FinanceLoad.Ready<BankAccount>>(r)
    }

    @Test fun forgetAllEmptiesTheCache() = runTest {
        val repo = repo()
        repo.goals()
        repo.forgetAll()
        source.failure = FinanceFailure.UNREACHABLE
        assertIs<FinanceLoad.Unavailable>(repo.goals())
    }

    @Test fun theQueryOfTheTypedReadsIsWhatTheServerExpects() = runTest {
        val repo = repo()
        repo.bank("acc-alice", BankFilter(q = "x", direction = "out", from = "2026-12-01", to = "2026-12-31"))
        repo.sankey(DateRange("2026-12-01", "2026-12-31"), top = 5)
        repo.budget("2026-12")
        val joined = source.reads.joinToString(" ")
        assertTrue("accounts/acc-alice/bank?al=2026-12-31,category=,dal=2026-12-01,direction=out,q=x" in joined, joined)
        assertTrue("sankey?al=2026-12-31,dal=2026-12-01,top=5" in joined, joined)
        assertTrue("budget?month=2026-12" in joined, joined)
    }
}
