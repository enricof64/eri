// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.data

import android.content.Context
import androidx.core.content.edit
import io.github.enricof64.eri.shared.profile.SecretStorage

/**
 * The owner's own number keys (last nine digits, see `PhoneNumbers.matchKey`), from the caller index's `is_self` entries. They are
 * the owner's own numbers, so they live in the encrypted secret storage like the cached cards, not in plain preferences.
 * Kept so the lists leave the owner out even before the first sync of a cold start, offline.
 */
class SelfKeysStore(private val secrets: SecretStorage) {
    fun get(): Set<String> = secrets.get(SLOT)?.split(',')?.filter { it.isNotBlank() }?.toSet().orEmpty()

    fun set(keys: Set<String>) {
        if (keys.isEmpty()) secrets.remove(SLOT) else secrets.put(SLOT, keys.joinToString(","))
    }

    private companion object {
        const val SLOT = "phone.self_keys.v1"
    }
}

/**
 * The «never record» list (number keys of the contacts the server flags as excluded), kept encrypted like the owner's keys so
 * the auto-record rule can read it offline, before a recording starts.
 */
class NeverRecordStore(private val secrets: SecretStorage) {
    fun get(): Set<String> = secrets.get(SLOT)?.split(',')?.filter { it.isNotBlank() }?.toSet().orEmpty()

    fun set(keys: Set<String>) {
        if (keys.isEmpty()) secrets.remove(SLOT) else secrets.put(SLOT, keys.joinToString(","))
    }

    private companion object {
        const val SLOT = "phone.never_record_keys.v1"
    }
}

/** «Show the nickname first»: a per-phone display choice (the nickname is the main name, the real name below; off: the other way). */
class NickPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("person_card", Context.MODE_PRIVATE)

    var nicknameFirst: Boolean
        get() = prefs.getBoolean("nickname_first", true)
        set(v) = prefs.edit { putBoolean("nickname_first", v) }
}
