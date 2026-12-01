// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.shared.profile.SecretStorage

/**
 * The signed-in Matrix session: homeserver + account metadata in plain
 * [KeyValueStorage] (SharedPreferences on Android), the access token in
 * [SecretStorage] (Keystore-backed, like the Second Brain's profile tokens —
 * see `KeystoreSecretStorage`).
 *
 * The `since` sync token used to live here too (as plain resume state, not a secret), but moved
 * into `MessaggiDatabase`'s `meta` table alongside the room cache it actually resumes (see
 * `MatrixSyncEngine.start`'s doc): keeping it here, written on its own, risked exactly the
 * inconsistency a transaction is for — a `since` token committed to prefs with no matching room
 * state behind it yet (or the other way around) if the process died between the two writes.
 */
class MatrixSession(private val kv: KeyValueStorage, private val secrets: SecretStorage) {
    data class Account(val homeserverUrl: String, val userId: String, val deviceId: String)

    fun current(): Account? {
        val homeserver = kv.getString(KEY_HOMESERVER) ?: return null
        val userId = kv.getString(KEY_USER_ID) ?: return null
        val deviceId = kv.getString(KEY_DEVICE_ID) ?: return null
        if (secrets.get(KEY_TOKEN) == null) return null
        return Account(homeserver, userId, deviceId)
    }

    fun accessToken(): String? = secrets.get(KEY_TOKEN)

    fun save(homeserverUrl: String, login: LoginResponse) {
        kv.putString(KEY_HOMESERVER, homeserverUrl)
        kv.putString(KEY_USER_ID, login.userId)
        kv.putString(KEY_DEVICE_ID, login.deviceId)
        secrets.put(KEY_TOKEN, login.accessToken)
    }

    fun clear() {
        kv.putString(KEY_HOMESERVER, null)
        kv.putString(KEY_USER_ID, null)
        kv.putString(KEY_DEVICE_ID, null)
        secrets.remove(KEY_TOKEN)
    }

    private companion object {
        const val KEY_HOMESERVER = "matrix_homeserver_url"
        const val KEY_USER_ID = "matrix_user_id"
        const val KEY_DEVICE_ID = "matrix_device_id"
        const val KEY_TOKEN = "matrix_access_token"
    }
}
