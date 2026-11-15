@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.shared.profile

import kotlinx.cinterop.CPointer
import kotlinx.cinterop.alloc
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.value
import platform.CoreFoundation.CFDictionaryRef
import platform.CoreFoundation.CFTypeRefVar
import platform.CoreFoundation.kCFBooleanTrue
import platform.Foundation.CFBridgingRelease
import platform.Foundation.CFBridgingRetain
import platform.Foundation.NSData
import platform.Foundation.NSString
import platform.Foundation.NSUTF8StringEncoding
import platform.Foundation.NSUserDefaults
import platform.Foundation.create
import platform.Foundation.dataUsingEncoding
import platform.Security.SecItemAdd
import platform.Security.SecItemCopyMatching
import platform.Security.SecItemDelete
import platform.Security.errSecSuccess
import platform.Security.kSecAttrAccessGroup
import platform.Security.kSecAttrAccessible
import platform.Security.kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
import platform.Security.kSecAttrAccount
import platform.Security.kSecAttrService
import platform.Security.kSecClass
import platform.Security.kSecClassGenericPassword
import platform.Security.kSecMatchLimit
import platform.Security.kSecMatchLimitOne
import platform.Security.kSecReturnData
import platform.Security.kSecValueData

/**
 * Plain key/value metadata in `NSUserDefaults`. With an App Group id the four ERI apps share it
 * (needs the paid developer program); without, it is the app's own suite.
 */
class UserDefaultsKeyValueStorage(appGroup: String? = null) : KeyValueStorage {
    private val defaults = appGroup?.let { NSUserDefaults(suiteName = it) } ?: NSUserDefaults.standardUserDefaults
    override fun getString(key: String): String? = defaults.stringForKey(key)
    override fun putString(key: String, value: String?) {
        if (value == null) defaults.removeObjectForKey(key) else defaults.setObject(value, forKey = key)
    }
}

/**
 * Secrets in the iOS Keychain (generic password items). `accessGroup` (a Keychain access group of
 * the same team) lets ERI Brain, Chat, Note and Task share one login: needs the paid program, so
 * it stays null until then and each app keeps its own items.
 */
class KeychainSecretStorage(
    private val service: String = "io.github.enricof64.eri",
    private val accessGroup: String? = null,
) : SecretStorage {

    private fun query(key: String, extra: Map<Any?, Any?> = emptyMap()): CFDictionaryRef? {
        val base = mutableMapOf<Any?, Any?>(
            kSecClass to kSecClassGenericPassword,
            kSecAttrService to service,
            kSecAttrAccount to key,
        )
        accessGroup?.let { base[kSecAttrAccessGroup] = it }
        base.putAll(extra)
        @Suppress("UNCHECKED_CAST")
        return CFBridgingRetain(base as Map<Any?, *>) as CFDictionaryRef?
    }

    override fun get(key: String): String? = memScoped {
        val q = query(key, mapOf(kSecReturnData to kCFBooleanTrue, kSecMatchLimit to kSecMatchLimitOne))
        val out = alloc<CFTypeRefVar>()
        val rc = SecItemCopyMatching(q, out.ptr)
        CFBridgingRelease(q)
        if (rc != errSecSuccess) return null
        val data = CFBridgingRelease(out.value) as? NSData ?: return null
        NSString.create(data = data, encoding = NSUTF8StringEncoding)?.toString()
    }

    override fun put(key: String, value: String) {
        remove(key)
        @Suppress("CAST_NEVER_SUCCEEDS")
        val data = (value as NSString).dataUsingEncoding(NSUTF8StringEncoding) ?: return
        val q = query(key, mapOf(kSecValueData to data, kSecAttrAccessible to kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly))
        SecItemAdd(q, null)
        CFBridgingRelease(q)
    }

    override fun remove(key: String) {
        val q = query(key)
        SecItemDelete(q)
        CFBridgingRelease(q)
    }
}
