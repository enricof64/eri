// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/**
 * Encrypts what the offline cache writes to disk (ERI Mail app, docs/dev/eri-mail-app.md, "Privacy"). Copied from :core:finance on purpose, so the Mail APK does not carry
 * Finance. The key is held by the
 * platform secure store (Android Keystore, iOS Keychain `ThisDeviceOnly`) and never reaches this layer, the logs or the database.
 *
 * [aad] is authenticated but not stored: the cache passes the row key, so a ciphertext copied onto another row does not decrypt.
 * Implementations are safe to call from several threads. Nothing here ever logs plaintext, ciphertext or key material.
 */
interface PayloadCipher {
    /** Returns the sealed box (format is the implementation's). Throws when the key cannot be used: the cache skips that write. */
    fun encrypt(plain: ByteArray, aad: ByteArray): ByteArray

    /** The plaintext, or null when the box is unreadable: tampered, wrong [aad], truncated, or the key is gone (a cache miss, not an error). */
    fun decrypt(box: ByteArray, aad: ByteArray): ByteArray?

    /** Deletes the key from the secure store (sign-out): every box sealed with it becomes unreadable for good. */
    fun destroyKey()
}

/** Where the primitives of [EtmCipher] come from: the platform's (CommonCrypto on iOS) or the JVM's (tests). */
interface BlockPrimitives {
    /** Cryptographically secure random bytes. */
    fun random(size: Int): ByteArray

    /** AES-256-CBC with PKCS#7 padding. Null when the input is invalid (bad padding, bad length). */
    fun aesCbc(encrypt: Boolean, key: ByteArray, iv: ByteArray, data: ByteArray): ByteArray?

    /** HMAC-SHA-256. */
    fun hmacSha256(key: ByteArray, data: ByteArray): ByteArray
}

/**
 * Authenticated encryption as AES-256-CBC then HMAC-SHA-256 over (version, iv, ciphertext, aad), the standard encrypt-then-MAC
 * construction, for platforms that have no public AES-GCM (CommonCrypto's GCM is private API and CryptoKit is Swift-only).
 * [key] is 64 random bytes: 32 for AES, 32 for the MAC (independent keys). Box = version(1) | iv(16) | ciphertext | tag(32).
 * The tag is verified, in constant time, BEFORE any decryption.
 */
class EtmCipher(key: ByteArray, private val p: BlockPrimitives) {
    private val encKey = key.copyOfRange(0, 32)
    private val macKey = key.copyOfRange(32, 64)

    init { require(key.size == KEY_BYTES) { "key must be $KEY_BYTES bytes" } }

    fun seal(plain: ByteArray, aad: ByteArray): ByteArray {
        val iv = p.random(IV)
        val ct = p.aesCbc(true, encKey, iv, plain) ?: error("encryption failed")
        val body = byteArrayOf(VERSION) + iv + ct
        return body + p.hmacSha256(macKey, mac(body, aad))
    }

    fun open(box: ByteArray, aad: ByteArray): ByteArray? {
        if (box.size < 1 + IV + 16 + TAG || box[0] != VERSION) return null
        val body = box.copyOfRange(0, box.size - TAG)
        val tag = box.copyOfRange(box.size - TAG, box.size)
        if (!constantTimeEquals(tag, p.hmacSha256(macKey, mac(body, aad)))) return null
        return p.aesCbc(false, encKey, body.copyOfRange(1, 1 + IV), body.copyOfRange(1 + IV, body.size))
    }

    // the length of aad is part of the MAC input, so (body, aad) cannot be re-split
    private fun mac(body: ByteArray, aad: ByteArray): ByteArray =
        body + aad + byteArrayOf((aad.size ushr 24).toByte(), (aad.size ushr 16).toByte(), (aad.size ushr 8).toByte(), aad.size.toByte())

    companion object {
        const val KEY_BYTES = 64
        private const val VERSION: Byte = 1
        private const val IV = 16
        private const val TAG = 32

        fun constantTimeEquals(a: ByteArray, b: ByteArray): Boolean {
            if (a.size != b.size) return false
            var d = 0
            for (i in a.indices) d = d or (a[i].toInt() xor b[i].toInt())
            return d == 0
        }
    }
}
