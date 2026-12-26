// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import javax.crypto.spec.SecretKeySpec
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertNull

/** AES-256-GCM box: round trip, a fresh IV each time, AAD binding, tamper detection (plain JVM, no Android). */
class AesGcmPayloadCipherTest {
    private val c = AesGcmPayloadCipher({ SecretKeySpec(ByteArray(32) { (it * 3).toByte() }, "AES") })
    private val aad = "p|status?".encodeToByteArray()

    @Test fun roundTripAndFreshIv() {
        val plain = "{\"net\":99}".encodeToByteArray()
        val a = c.encrypt(plain, aad); val b = c.encrypt(plain, aad)
        assertNotEquals(a.toList(), b.toList(), "same plaintext, different box")
        assertContentEquals(plain, c.decrypt(a, aad))
        assertFalse(a.decodeToString().contains("net"))
    }

    @Test fun tamperTruncationAndWrongAad() {
        val box = c.encrypt("hello world".encodeToByteArray(), aad)
        for (i in box.indices) assertNull(c.decrypt(box.copyOf().also { it[i] = (it[i].toInt() xor 1).toByte() }, aad), "byte $i")
        assertNull(c.decrypt(box.copyOf(box.size - 1), aad))
        assertNull(c.decrypt(ByteArray(5), aad))
        assertNull(c.decrypt(box, "x".encodeToByteArray()))
    }
}
