// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.profile

// Profile storage interfaces: they live in :core:model (same package as before)
// because models use them too (InboxCache) and :core:model cannot depend on
// :core:network.

/** Chiave/valore in chiaro per i metadati (SharedPreferences su Android). */
interface KeyValueStorage {
    fun getString(key: String): String?
    fun putString(key: String, value: String?)
}

/** Segreti cifrati (Android Keystore su Android, Keychain su iOS domani). */
interface SecretStorage {
    fun get(key: String): String?
    fun put(key: String, value: String)
    fun remove(key: String)
}

/** Archivi in memoria: per i test e per le anteprime. */
class InMemoryKeyValueStorage : KeyValueStorage {
    private val map = mutableMapOf<String, String>()
    override fun getString(key: String) = map[key]
    override fun putString(key: String, value: String?) {
        if (value == null) map.remove(key) else map[key] = value
    }
}

class InMemorySecretStorage : SecretStorage {
    val map = mutableMapOf<String, String>()
    override fun get(key: String) = map[key]
    override fun put(key: String, value: String) { map[key] = value }
    override fun remove(key: String) { map.remove(key) }
}
