@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.shared.profile

import kotlinx.cinterop.alloc
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.value
import platform.CoreFoundation.CFDictionaryAddValue
import platform.CoreFoundation.CFDictionaryCreateMutable
import platform.CoreFoundation.CFMutableDictionaryRef
import platform.CoreFoundation.CFRelease
import platform.CoreFoundation.CFTypeRef
import platform.CoreFoundation.kCFTypeDictionaryKeyCallBacks
import platform.CoreFoundation.kCFTypeDictionaryValueCallBacks
import platform.Foundation.NSLog
import kotlinx.cinterop.CPointer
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
import platform.Security.errSecItemNotFound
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

    /**
     * A real CFMutableDictionary: a Kotlin Map of CF constants (kSecClass...) is NOT bridged to
     * valid CF keys, so SecItem* answered errSecParam and the token was never stored.
     */
    private fun <T> withQuery(
        key: String,
        extra: List<Pair<CPointer<*>?, CPointer<*>?>> = emptyList(),
        block: (CFMutableDictionaryRef?) -> T,
    ): T {
        val d = CFDictionaryCreateMutable(null, 0, kCFTypeDictionaryKeyCallBacks.ptr, kCFTypeDictionaryValueCallBacks.ptr)
        val owned = mutableListOf<CFTypeRef?>()
        fun str(v: String): CFTypeRef? = CFBridgingRetain(v).also { owned += it }
        try {
            CFDictionaryAddValue(d, kSecClass, kSecClassGenericPassword)
            CFDictionaryAddValue(d, kSecAttrService, str(service))
            CFDictionaryAddValue(d, kSecAttrAccount, str(key))
            accessGroup?.let { CFDictionaryAddValue(d, kSecAttrAccessGroup, str(it)) }
            for ((k, v) in extra) CFDictionaryAddValue(d, k, v)
            return block(d)
        } finally {
            owned.forEach { CFRelease(it) }
            CFRelease(d)
        }
    }

    override fun get(key: String): String? = memScoped {
        val out = alloc<CFTypeRefVar>()
        val rc = withQuery(key, listOf(kSecReturnData to kCFBooleanTrue, kSecMatchLimit to kSecMatchLimitOne)) {
            SecItemCopyMatching(it, out.ptr)
        }
        if (rc != errSecSuccess) {
            if (rc != errSecItemNotFound) NSLog("KeychainSecretStorage.get failed: OSStatus ${rc}")
            return null
        }
        val data = CFBridgingRelease(out.value) as? NSData ?: return null
        NSString.create(data = data, encoding = NSUTF8StringEncoding)?.toString()
    }

    override fun put(key: String, value: String) {
        remove(key)
        @Suppress("CAST_NEVER_SUCCEEDS")
        val data = (value as NSString).dataUsingEncoding(NSUTF8StringEncoding) ?: return
        val dataRef = CFBridgingRetain(data)
        try {
            val rc = withQuery(key, listOf(
                kSecValueData to dataRef,
                kSecAttrAccessible to kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
            )) { SecItemAdd(it, null) }
            if (rc != errSecSuccess) NSLog("KeychainSecretStorage.put failed: OSStatus ${rc}")
        } finally {
            CFRelease(dataRef)
        }
    }

    override fun remove(key: String) {
        withQuery(key) { SecItemDelete(it) }
    }
}
