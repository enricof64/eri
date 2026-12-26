// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * AES-256-GCM with a [SecretKey] from [keyProvider]. Box = iv(12) | ciphertext | tag(16). The row key goes in as associated data.
 * The key itself comes from [KeystorePayloadCipher] in production (it never leaves the Keystore) or is in memory in the tests.
 */
class AesGcmPayloadCipher(private val keyProvider: () -> SecretKey, private val onDestroy: () -> Unit = {}) : PayloadCipher {
    override fun encrypt(plain: ByteArray, aad: ByteArray): ByteArray {
        val c = Cipher.getInstance(TRANSFORMATION)
        c.init(Cipher.ENCRYPT_MODE, keyProvider()) // a fresh random IV per call, chosen by the provider
        c.updateAAD(aad)
        return c.iv + c.doFinal(plain)
    }

    override fun decrypt(box: ByteArray, aad: ByteArray): ByteArray? = try {
        if (box.size < IV + TAG) null else {
            val c = Cipher.getInstance(TRANSFORMATION)
            c.init(Cipher.DECRYPT_MODE, keyProvider(), GCMParameterSpec(TAG * 8, box, 0, IV))
            c.updateAAD(aad)
            c.doFinal(box, IV, box.size - IV)
        }
    } catch (e: Exception) {
        null // tampered, wrong row, key invalidated or gone: never say which, never log the exception message
    }

    override fun destroyKey() = onDestroy()

    private companion object {
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV = 12
        const val TAG = 16
    }
}

/**
 * The cache key of one profile, generated INSIDE the Android Keystore (hardware-backed where the phone has it): it is non-exportable,
 * so the 256-bit key is never in app memory or on disk, which is stronger than wrapping a random database key with a Keystore key.
 * Deleted on sign-out ([destroyKey]). If the system invalidates it, the cache reads as empty and refills (it is a cache).
 */
fun keystorePayloadCipher(alias: String): PayloadCipher {
    val fullAlias = "eri_offline_pack_$alias"
    fun store() = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
    fun key(): SecretKey = synchronized(KeystorePayloadCipherLock) {
        (store().getEntry(fullAlias, null) as? KeyStore.SecretKeyEntry)?.secretKey ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE).run {
            init(
                KeyGenParameterSpec.Builder(fullAlias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256)
                    .build(),
            )
            generateKey()
        }
    }
    return AesGcmPayloadCipher(::key) { synchronized(KeystorePayloadCipherLock) { runCatching { store().deleteEntry(fullAlias) } } }
}

private const val ANDROID_KEYSTORE = "AndroidKeyStore"
private object KeystorePayloadCipherLock
