// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.archive.BuildConfig
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.archive.sync.ArchiveSignOut
import io.github.enricof64.eri.archive.sync.SyncWorker
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileDefaults

/** Hand-written dependencies, as in the other apps: this app's own profiles and tokens (its own Keystore key) and one HTTP client. */
class ArchiveContainer(private val context: Context) {
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    val http = brainHttpClient()
    val repository = BrainRepository(profiles, http)
    val roots = AndroidStorageRoots(context)
    /** The app's trash for local files (30 days), in private storage and outside every synced folder. */
    val trash = io.github.enricof64.eri.archive.trash.AppTrash(java.io.File(context.filesDir, "trash"))
    val sync = io.github.enricof64.eri.archive.sync.SyncStore(io.github.enricof64.eri.archive.sync.AndroidSyncPrefs(context))

    /** "Paste a token": a Files-only profile whose server IS the Files host and whose token is the `erif_` device token (checked by the screen first). */
    suspend fun addFilesTokenProfile(url: String, token: String) {
        val p = Profile(id = Profile.newId(), name = "ERI Files", serverUrl = url, filesUrl = url)
        profiles.save(p, token)
        profiles.setActive(p.id)
    }

    val accounts = AccountManager(profiles, repository::verify, revokeToken = { server, token -> repository.authApi().logout(server, token) })

    /**
     * Signs the profile out: the device token is revoked on the server (best effort), then the profile and its token go, and so do the
     * copies fetched from the server and the profile's sync pairing; its background pass is cancelled. Files in the sync folder stay.
     */
    suspend fun signOut(id: String) {
        accounts.logout(id) { p ->
            withContext(Dispatchers.IO) { ArchiveSignOut(context.cacheDir, sync) { SyncWorker.cancel(context) }.wipe(p.id) }
        }
    }
}

class ArchiveApplication : Application() {
    lateinit var container: ArchiveContainer
        private set

    override fun onCreate() {
        super.onCreate()
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = ArchiveContainer(this)
    }
}

val Context.archiveContainer: ArchiveContainer get() = (applicationContext as ArchiveApplication).container
