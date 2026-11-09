package io.github.enricof64.eri.messaggi.data

import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.shared.profile.SecretStorage

/**
 * The signed-in Matrix session: homeserver + account metadata in plain
 * [KeyValueStorage] (SharedPreferences on Android), the access token in
 * [SecretStorage] (Keystore-backed, like the Second Brain's profile tokens —
 * see `KeystoreSecretStorage`). The `since` sync token is treated the same
 * way as the other metadata: it is not a secret, just resume state.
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
        // A fresh login must start from a full sync: a `since` token left over from a previous
        // sign-in on this device would otherwise make the very first sync incremental against a
        // brand-new, empty in-memory accumulator — see MatrixSyncEngine.start().
        kv.putString(KEY_SINCE, null)
    }

    fun clear() {
        kv.putString(KEY_HOMESERVER, null)
        kv.putString(KEY_USER_ID, null)
        kv.putString(KEY_DEVICE_ID, null)
        kv.putString(KEY_SINCE, null)
        secrets.remove(KEY_TOKEN)
    }

    fun since(): String? = kv.getString(KEY_SINCE)
    fun saveSince(token: String) = kv.putString(KEY_SINCE, token)

    private companion object {
        const val KEY_HOMESERVER = "matrix_homeserver_url"
        const val KEY_USER_ID = "matrix_user_id"
        const val KEY_DEVICE_ID = "matrix_device_id"
        const val KEY_TOKEN = "matrix_access_token"
        const val KEY_SINCE = "matrix_since_token"
    }
}
