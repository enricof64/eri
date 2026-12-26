// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.store.openAndroidSqlDb
import kotlinx.coroutines.test.runTest
import javax.crypto.spec.SecretKeySpec
import org.junit.runner.RunWith
import org.junit.Test
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The SQLite cache of the Finance app on the real framework SQLite (Robolectric): round trip, replace, owner isolation, restart. */
// sdk 34 like :core:store: the CI runs JDK 17 and Robolectric's sdk 36 needs 21
@Config(sdk = [34])
@RunWith(RobolectricTestRunner::class)
class SqlFinanceCacheTest {
    private val cipher = AesGcmPayloadCipher({ SecretKeySpec(ByteArray(32) { it.toByte() }, "AES") })

    private fun open(name: String, c: PayloadCipher = cipher) = SqlFinanceCache(
        openAndroidSqlDb(RuntimeEnvironment.getApplication(), name, FinanceSchema), c,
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

    private fun file(name: String) = RuntimeEnvironment.getApplication().getDatabasePath(name)

    @Test
    fun theFileOnDiskHoldsNoPlaintext() {
        val marker = "MARKER-PLAINTEXT-4711"
        val c = open("t5.db")
        c.put("a|accounts?", CachedPayload("{\"name\":\"$marker\",\"balance\":1234567}", 7))
        c.put("a|accounts?", CachedPayload("{\"name\":\"$marker-2\"}", 8)) // a replaced row must not leave the old text in a free page either
        c.close()
        val f = file("t5.db")
        val bytes = listOf("", "-wal", "-journal", "-shm").map { java.io.File(f.path + it) }.filter { it.exists() }.flatMap { it.readBytes().toList() }.toByteArray()
        assertTrue(bytes.isNotEmpty())
        assertFalse(String(bytes, Charsets.ISO_8859_1).contains("MARKER-PLAINTEXT"), "the cache file must not contain the payload")
        assertFalse(String(bytes, Charsets.ISO_8859_1).contains("balance"), "nor its field names")
        // and it still reads back
        val again = open("t5.db")
        assertEquals("{\"name\":\"$marker-2\"}", again.get("a|accounts?")?.json)
        again.close()
    }

    @Test
    fun aRowCopiedOntoAnotherKeyDoesNotDecrypt() {
        val c = open("t6.db")
        c.put("a|one", CachedPayload("{\"x\":1}", 1))
        val db = openAndroidSqlDb(RuntimeEnvironment.getApplication(), "t6.db", FinanceSchema)
        db.execute("UPDATE payload SET key = 'a|two' WHERE key = 'a|one'")
        assertNull(c.get("a|two"), "the row key is authenticated data")
        c.close(); db.close()
    }

    @Test
    fun anotherKeyOrALostKeyReadsAsAMissAndDropsTheRow() {
        open("t7.db").also { it.put("a|k", CachedPayload("{\"x\":1}", 1)); it.close() }
        val other = AesGcmPayloadCipher({ SecretKeySpec(ByteArray(32) { (it + 9).toByte() }, "AES") })
        val c = open("t7.db", other)
        assertNull(c.get("a|k"))
        c.put("a|k", CachedPayload("{\"y\":2}", 2)) // and it refills with the new key
        assertEquals("{\"y\":2}", c.get("a|k")?.json)
        c.close()
    }

    @Test
    fun aV1PlaintextFileIsMigratedByDroppingItsRows() {
        val app = RuntimeEnvironment.getApplication()
        // a v1 file as the previous build wrote it: plaintext json
        val v1 = object : io.github.enricof64.eri.store.DbSchema {
            override val version = 1
            override fun create(db: io.github.enricof64.eri.store.SqlDb) {
                db.execute("CREATE TABLE payload (key TEXT PRIMARY KEY NOT NULL, json TEXT NOT NULL, saved_at INTEGER NOT NULL)")
                db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY NOT NULL, value TEXT)")
            }
            override fun upgrade(db: io.github.enricof64.eri.store.SqlDb, oldVersion: Int, newVersion: Int) = Unit
        }
        openAndroidSqlDb(app, "t8.db", v1).also { it.execute("INSERT INTO payload VALUES ('a|k', '{\"old\":1}', 1)"); it.close() }
        val c = open("t8.db")
        assertNull(c.get("a|k"), "a v1 row is not readable as v2: the cache refetches")
        c.put("a|k", CachedPayload("{\"new\":1}", 2)); assertEquals("{\"new\":1}", c.get("a|k")?.json)
        c.close()
    }
}
