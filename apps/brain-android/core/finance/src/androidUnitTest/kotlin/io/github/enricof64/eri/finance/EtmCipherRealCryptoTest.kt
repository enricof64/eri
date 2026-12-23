// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertNull

/** The iOS envelope ([EtmCipher]) run with the JVM's real AES-CBC and HMAC-SHA-256: the same algorithms CommonCrypto provides on the phone. */
class EtmCipherRealCryptoTest {
    private object Jvm : BlockPrimitives {
        private val rng = SecureRandom()
        override fun random(size: Int) = ByteArray(size).also(rng::nextBytes)
        override fun aesCbc(encrypt: Boolean, key: ByteArray, iv: ByteArray, data: ByteArray): ByteArray? = try {
            Cipher.getInstance("AES/CBC/PKCS5Padding").run {
                init(if (encrypt) Cipher.ENCRYPT_MODE else Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), IvParameterSpec(iv)); doFinal(data)
            }
        } catch (e: Exception) { null }
        override fun hmacSha256(key: ByteArray, data: ByteArray): ByteArray = Mac.getInstance("HmacSHA256").run { init(SecretKeySpec(key, "HmacSHA256")); doFinal(data) }
    }

    private val c = EtmCipher(Jvm.random(64), Jvm)
    private val aad = "p|k".encodeToByteArray()

    @Test fun roundTripVariousSizes() {
        for (n in listOf(0, 1, 15, 16, 17, 1000, 100_000)) {
            val plain = Jvm.random(n)
            assertContentEquals(plain, c.open(c.seal(plain, aad), aad), "size $n")
        }
    }

    @Test fun tamperIsRefused() {
        val box = c.seal("{\"balance\":42}".encodeToByteArray(), aad)
        for (i in box.indices) assertNull(c.open(box.copyOf().also { it[i] = (it[i].toInt() xor 0x80).toByte() }, aad), "byte $i")
        assertNull(c.open(box, "q".encodeToByteArray()))
    }
}
