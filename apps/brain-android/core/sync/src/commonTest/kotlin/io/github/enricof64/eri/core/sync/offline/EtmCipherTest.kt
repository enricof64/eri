// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The encrypt-then-MAC envelope of the iOS cache, on test primitives (a deterministic XOR "AES" and a toy MAC): the framing, not the maths. */
class EtmCipherTest {
    /** NOT crypto: just enough to exercise framing, tag coverage and ordering. */
    private class Toy : BlockPrimitives {
        var n = 0
        override fun random(size: Int) = ByteArray(size) { (++n).toByte() }
        override fun aesCbc(encrypt: Boolean, key: ByteArray, iv: ByteArray, data: ByteArray): ByteArray? {
            if (encrypt) { val pad = 16 - data.size % 16; return ByteArray(data.size + pad) { i -> ((if (i < data.size) data[i].toInt() else pad) xor key[i % 32].toInt() xor iv[i % 16].toInt()).toByte() } }
            if (data.isEmpty() || data.size % 16 != 0) return null
            val plain = ByteArray(data.size) { i -> (data[i].toInt() xor key[i % 32].toInt() xor iv[i % 16].toInt()).toByte() }
            val pad = plain.last().toInt()
            return if (pad in 1..16) plain.copyOf(plain.size - pad) else null
        }
        override fun hmacSha256(key: ByteArray, data: ByteArray): ByteArray {
            val out = ByteArray(32); var acc = 17
            for (i in data.indices) { acc = (acc * 31 + data[i] + key[i % key.size]); out[i % 32] = (out[i % 32] + acc).toByte() }
            return out
        }
    }

    private val key = ByteArray(64) { it.toByte() }
    private fun cipher() = EtmCipher(key, Toy())
    private val aad = "owner|accounts?".encodeToByteArray()

    @Test fun roundTrip() {
        val plain = "{\"net\":123456}".encodeToByteArray()
        assertContentEquals(plain, cipher().open(cipher().seal(plain, aad), aad))
        assertContentEquals(ByteArray(0), cipher().open(cipher().seal(ByteArray(0), aad), aad))
    }

    @Test fun wrongAadIsRefused() = assertNull(cipher().open(cipher().seal("x".encodeToByteArray(), aad), "other|row".encodeToByteArray()))

    @Test fun anyFlippedByteIsRefused() {
        val box = cipher().seal("{\"net\":1}".encodeToByteArray(), aad)
        for (i in box.indices) {
            val bad = box.copyOf().also { it[i] = (it[i].toInt() xor 1).toByte() }
            assertNull(cipher().open(bad, aad), "byte $i")
        }
    }

    @Test fun truncatedAndEmptyAreRefused() {
        val box = cipher().seal("hello".encodeToByteArray(), aad)
        assertNull(cipher().open(box.copyOf(box.size - 1), aad))
        assertNull(cipher().open(ByteArray(0), aad))
        assertNull(cipher().open(ByteArray(10), aad))
    }

    @Test fun anotherKeyIsRefused() {
        val box = cipher().seal("hello".encodeToByteArray(), aad)
        assertNull(EtmCipher(ByteArray(64) { (it + 1).toByte() }, Toy()).open(box, aad))
    }

    @Test fun tagIsCheckedBeforeDecrypting() {
        // a primitive that fails the test if decryption is attempted on a forged box
        val guard = object : BlockPrimitives by Toy() {
            override fun aesCbc(encrypt: Boolean, key: ByteArray, iv: ByteArray, data: ByteArray): ByteArray? =
                if (encrypt) Toy().aesCbc(true, key, iv, data) else error("decrypted before verifying the tag")
        }
        val box = EtmCipher(key, Toy()).seal("hello".encodeToByteArray(), aad)
        val forged = box.copyOf().also { it[it.size - 1] = (it[it.size - 1].toInt() xor 1).toByte() }
        assertNull(EtmCipher(key, guard).open(forged, aad))
    }

    @Test fun constantTimeEquals() {
        assertTrue(EtmCipher.constantTimeEquals(byteArrayOf(1, 2), byteArrayOf(1, 2)))
        assertFalse(EtmCipher.constantTimeEquals(byteArrayOf(1, 2), byteArrayOf(1, 3)))
        assertFalse(EtmCipher.constantTimeEquals(byteArrayOf(1), byteArrayOf(1, 2)))
    }

    @Test fun sealedBoxHasNoPlaintext() {
        val marker = "SECRET-MARKER-9871"
        val box = cipher().seal(marker.encodeToByteArray(), aad)
        assertFalse(box.decodeToString().contains(marker))
        assertNotNull(box); assertEquals(1, box[0].toInt())
    }
}
