// SPDX-License-Identifier: MPL-2.0
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class, kotlin.io.encoding.ExperimentalEncodingApi::class)

package io.github.enricof64.eri.core.sync.offline

import io.github.enricof64.eri.shared.profile.KeychainSecretStorage
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.alloc
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.usePinned
import kotlinx.cinterop.value
import platform.CoreCrypto.CCCrypt
import platform.CoreCrypto.CCHmac
import platform.CoreCrypto.CC_SHA256_DIGEST_LENGTH
import platform.CoreCrypto.kCCAlgorithmAES
import platform.CoreCrypto.kCCDecrypt
import platform.CoreCrypto.kCCEncrypt
import platform.CoreCrypto.kCCHmacAlgSHA256
import platform.CoreCrypto.kCCOptionPKCS7Padding
import platform.CoreCrypto.kCCSuccess
import platform.Security.SecRandomCopyBytes
import platform.Security.kSecAttrAccessibleWhenUnlockedThisDeviceOnly
import platform.Security.kSecRandomDefault
import kotlin.io.encoding.Base64

/** The [BlockPrimitives] of iOS: CommonCrypto (AES, HMAC) and `SecRandomCopyBytes`, all public API. */
internal object CommonCryptoPrimitives : BlockPrimitives {
    override fun random(size: Int): ByteArray {
        val out = ByteArray(size)
        if (size > 0) out.usePinned { check(SecRandomCopyBytes(kSecRandomDefault, size.toULong(), it.addressOf(0)) == 0) { "no randomness" } }
        return out
    }

    override fun aesCbc(encrypt: Boolean, key: ByteArray, iv: ByteArray, data: ByteArray): ByteArray? {
        val out = ByteArray(data.size + 16) // padding adds at most one block
        var moved = 0uL
        val rc = memScoped {
            val m = alloc<kotlinx.cinterop.ULongVar>()
            val r = key.usePinned { k -> iv.usePinned { v -> data.usePinned { d -> out.usePinned { o ->
                CCCrypt(
                    if (encrypt) kCCEncrypt else kCCDecrypt, kCCAlgorithmAES, kCCOptionPKCS7Padding,
                    if (key.isEmpty()) null else k.addressOf(0), key.size.toULong(), v.addressOf(0),
                    if (data.isEmpty()) null else d.addressOf(0), data.size.toULong(), o.addressOf(0), out.size.toULong(), m.ptr,
                )
            } } } }
            moved = m.value
            r
        }
        return if (rc == kCCSuccess) out.copyOf(moved.toInt()) else null
    }

    override fun hmacSha256(key: ByteArray, data: ByteArray): ByteArray {
        val out = ByteArray(CC_SHA256_DIGEST_LENGTH)
        key.usePinned { k -> data.usePinned { d -> out.usePinned { o ->
            CCHmac(kCCHmacAlgSHA256, k.addressOf(0), key.size.toULong(), if (data.isEmpty()) null else d.addressOf(0), data.size.toULong(), o.addressOf(0))
        } } }
        return out
    }
}

/**
 * The cache cipher of one profile on iOS: encrypt-then-MAC ([EtmCipher]) with a random 64-byte key kept in the Keychain as
 * `kSecAttrAccessibleWhenUnlockedThisDeviceOnly` (never in a backup, never migrated to another device, unreadable while locked).
 * The key is created on first use and deleted on sign-out ([destroyKey]). A key that cannot be read makes every box unreadable
 * (a cache miss), it never throws into a screen.
 */
fun keychainPayloadCipher(profile: String): PayloadCipher = KeychainPayloadCipher("eri.offline.pack.$profile")

private class KeychainPayloadCipher(private val account: String) : PayloadCipher {
    private val store = KeychainSecretStorage(service = "io.github.enricof64.eri.offline.pack", accessible = kSecAttrAccessibleWhenUnlockedThisDeviceOnly)
    private val lock = platform.Foundation.NSRecursiveLock()

    private inline fun <T> locked(block: () -> T): T { lock.lock(); try { return block() } finally { lock.unlock() } }

    /** The stored key, created when absent. Null when the Keychain refuses (device locked): the caller treats it as unreadable. */
    private fun key(create: Boolean): EtmCipher? = locked {
        val existing = store.get(account)?.let { runCatching { Base64.decode(it) }.getOrNull() }?.takeIf { it.size == EtmCipher.KEY_BYTES }
        val bytes = existing ?: if (create) CommonCryptoPrimitives.random(EtmCipher.KEY_BYTES).also {
            store.put(account, Base64.encode(it))
            // read back: if the Keychain refused the write, a key that was never stored must not seal anything
            if (store.get(account) == null) return@locked null
        } else return@locked null
        EtmCipher(bytes, CommonCryptoPrimitives)
    }

    override fun encrypt(plain: ByteArray, aad: ByteArray): ByteArray = (key(create = true) ?: error("cache key unavailable")).seal(plain, aad)

    override fun decrypt(box: ByteArray, aad: ByteArray): ByteArray? = try { key(create = false)?.open(box, aad) } catch (e: Exception) { null }

    override fun destroyKey() { locked { store.remove(account) } }
}
