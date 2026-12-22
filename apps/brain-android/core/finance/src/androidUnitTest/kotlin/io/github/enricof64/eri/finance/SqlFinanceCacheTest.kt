// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.store.openAndroidSqlDb
import kotlinx.coroutines.test.runTest
import org.junit.runner.RunWith
import org.junit.Test
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The SQLite cache of the Finance app on the real framework SQLite (Robolectric): round trip, replace, owner isolation, restart. */
// sdk 34 like :core:store: the CI runs JDK 17 and Robolectric's sdk 36 needs 21
@Config(sdk = [34])
@RunWith(RobolectricTestRunner::class)
class SqlFinanceCacheTest {
    private fun open(name: String) = SqlFinanceCache(
        openAndroidSqlDb(RuntimeEnvironment.getApplication(), name, FinanceSchema),
    )

    @Test
    fun roundTripReplaceAndRemove() {
        val c = open("t1.db")
        assertNull(c.get("a|status?"))
        c.put("a|status?", CachedPayload("{\"x\":1}", 10))
        c.put("a|status?", CachedPayload("{\"x\":2}", 20))
        assertEquals(CachedPayload("{\"x\":2}", 20), c.get("a|status?"))
        c.remove("a|status?")
        assertNull(c.get("a|status?"))
        c.close()
    }

    @Test
    fun survivesReopeningTheFile() {
        open("t2.db").also { it.put("a|k", CachedPayload("j", 5)); it.close() }
        val again = open("t2.db")
        assertEquals(5L, again.get("a|k")?.savedAtMs)
        again.close()
    }

    @Test
    fun forgetOwnerKeepsTheOthersAndIsLiteral() {
        val c = open("t3.db")
        c.put("p_1|accounts?", CachedPayload("1", 1))
        c.put("pX1|accounts?", CachedPayload("2", 1))
        c.put("p_10|accounts?", CachedPayload("3", 1))
        c.forgetOwner("p_1")
        assertNull(c.get("p_1|accounts?"))
        assertNotNull(c.get("pX1|accounts?"), "underscore is not a wildcard")
        assertNotNull(c.get("p_10|accounts?"), "prefix of another owner is not matched")
        c.clear()
        assertNull(c.get("pX1|accounts?"))
        c.close()
    }

    @Test
    fun theRepositoryWorksOverIt() = runTest {
        val c = open("t4.db")
        val up = FinanceRepository(FinanceDemoSource(), "demo", c) { 1_000L }
        assertTrue(up.accounts() is FinanceLoad.Ready)
        val down = FinanceRepository(object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String =
                throw FinanceException(FinanceFailure.UNREACHABLE, "network", "x")
        }, "demo", c) { 1_000L + 3 * FinanceDates.DAY_MS }
        val r = down.accounts()
        assertTrue(r is FinanceLoad.Ready && r.offline?.daysOld == 3)
        c.close()
    }
}
