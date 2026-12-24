// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.auto

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.chat.data.ApiHistorySource
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.ProfileDefaults
import io.github.enricof64.eri.shared.profile.SessionWatch
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import java.util.Locale
import java.util.UUID

/**
 * Hand-written dependencies, as in the other apps: just what a car call needs.
 * This app's OWN profile and token (its own Keystore key): it never reads another ERI app's.
 */
class AutoContainer(private val context: Context) {
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    /** Sees every authenticated response: a 401 to the active token shows up on the phone's screen. */
    val session = SessionWatch(profiles) { System.currentTimeMillis() }
    val http = brainHttpClient(observer = session::observe)
    val repository = BrainRepository(profiles, http)
    val accounts = AccountManager(profiles, repository::verify, session, revokeToken = { server, token -> repository.authApi().logout(server, token) }) { server, code -> repository.redeemPairing(server, code).token }
    /** New conversation of the history: the car call is saved there, so ERI Chat shows it afterwards. */
    val history = ApiHistorySource(repository)

    /** Work that outlives a screen (an approval decided in the car). */
    val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    /** Approvals API of the active profile (or of [profileId]); null = nobody is signed in. */
    suspend fun sections(profileId: String?): SectionsApi? {
        val st = profiles.state.value
        val p = st.profiles.firstOrNull { it.id == profileId } ?: if (profileId == null) st.active else null
        p ?: return null
        val token = profiles.token(p.id) ?: return null
        return SectionsApi(p.serverUrl, token, http)
    }

    /** Stable per-install id for `hello.device_id`. */
    val deviceId: String = PrefsKeyValueStorage(context).let { kv ->
        kv.getString(KEY_DEVICE_ID) ?: UUID.randomUUID().toString().also { kv.putString(KEY_DEVICE_ID, it) }
    }

    private companion object {
        const val KEY_DEVICE_ID = "auto.device_id"
    }
}

class AutoApplication : Application() {
    lateinit var container: AutoContainer
        private set

    override fun onCreate() {
        super.onCreate()
        // approval sentences follow the app language (the shared model has no resources)
        ApprovalLogic.languageProvider = { Locale.getDefault().language }
        // Before anything reads the profiles: this deployment's default server (build setting).
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = AutoContainer(this)
    }
}

val Context.autoContainer: AutoContainer get() = (applicationContext as AutoApplication).container
