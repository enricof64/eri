// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import io.github.enricof64.eri.store.openAndroidSqlDb
import kotlinx.coroutines.test.runTest
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import javax.crypto.spec.SecretKeySpec
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The sealed SQLite store on the real framework SQLite: round trip, profile isolation, ciphertext at rest, wipe. */
@Config(sdk = [34])
@RunWith(RobolectricTestRunner::class)
class SqlOfflinePackStoreTest {
    private val destroyed = mutableListOf<String>()
    private fun cipher(profile: String) = AesGcmPayloadCipher(
        { SecretKeySpec(ByteArray(32) { (it + profile.length).toByte() }, "AES") },
        { destroyed += profile },
    )

    private fun open(name: String) = SqlOfflinePackStore(openAndroidSqlDb(RuntimeEnvironment.getApplication(), name, OfflinePackSchema), ::cipher)
    private fun stored(secret: String) = StoredPack(
        OfflinePack(1, "g", "c", "ada", memories = PackMemories(recent = listOf(PackMemory("1", secret)))), 10, 10,
    )

    @Test fun roundTripSurvivesReopening() = runTest {
        open("p1.db").save("a", stored("hello"))
        val again = open("p1.db").load("a")
        assertEquals("hello", again?.pack?.memories?.recent?.single()?.text)
    }

    @Test fun profilesAreIsolatedAndWipeRemovesOnlyOne() = runTest {
        val s = open("p2.db")
        s.save("a", stored("one"))
        s.save("bb", stored("two"))
        s.wipe("a")
        assertNull(s.load("a"))
        assertNotNull(s.load("bb"))
        assertEquals(listOf("a"), destroyed.takeLast(1), "the profile's key is destroyed with its data")
    }

    @Test fun theFileHoldsNoPlaintext() = runTest {
        open("p3.db").save("a", stored("very-secret-text"))
        val f = RuntimeEnvironment.getApplication().getDatabasePath("p3.db")
        val bytes = f.readBytes().decodeToString()
        assertTrue("very-secret-text" !in bytes, "memory text must not reach the disk in clear")
    }

    @Test fun aBoxMovedToAnotherProfileDoesNotOpen() = runTest {
        val db = openAndroidSqlDb(RuntimeEnvironment.getApplication(), "p4.db", OfflinePackSchema)
        val s = SqlOfflinePackStore(db, ::cipher)
        s.save("aa", stored("x"))
        db.execute("INSERT INTO pack (profile_id, box, saved_at) SELECT 'bb', box, saved_at FROM pack WHERE profile_id = 'aa'")
        assertNull(s.load("bb"))
    }
}
