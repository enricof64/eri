// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.files.BuildConfig
import io.github.enricof64.eri.files.FakeBackend
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.FilesRepository
import io.github.enricof64.eri.files.FilesSchema
import io.github.enricof64.eri.files.SqlUploadStore
import io.github.enricof64.eri.files.UploadManager
import io.github.enricof64.eri.files.GatedBackend
import io.github.enricof64.eri.files.LocalFileIndex
import io.github.enricof64.eri.files.NativeBackend
import io.github.enricof64.eri.files.SqlFilesCache
import io.github.enricof64.eri.files.SqlPinStore
import io.github.enricof64.eri.filesui.AndroidLocalFileHost
import io.github.enricof64.eri.filesui.FilesEnv
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileDefaults
import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openAndroidSqlDb

/** Hand-written dependencies, as in the other apps: this app's own profiles and tokens (its own Keystore key), one database, one HTTP client. */
class FilesContainer(private val context: Context) {
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    val http = brainHttpClient()
    val repository = BrainRepository(profiles, http)

    private val db: SqlDb by lazy { openAndroidSqlDb(context, "eri-files.db", FilesSchema) }

    /** The screens' environment for [profile]; null when its files server address cannot be worked out. */
    fun envFor(profile: Profile): FilesEnv? {
        val base = FilesEndpoint.resolve(profile) ?: return null
        val backend: FilesBackend = GatedBackend(NativeBackend(base, { profiles.token(profile.id).orEmpty() }, http))
        return build(backend, profile.id, demo = false)
    }

    /** Invented files for a first look: nothing is stored or sent. */
    fun demoEnv(): FilesEnv = build(GatedBackend(FakeBackend(capabilities = NativeBackend.WRITE_PATH)), "demo", demo = true)

    private fun build(backend: FilesBackend, owner: String, demo: Boolean): FilesEnv {
        val pins = SqlPinStore(db, owner)
        val now = { System.currentTimeMillis() }
        // a demo owner has its own cache key space, so demo answers never reach a real profile
        val host = AndroidLocalFileHost(context, LocalFileIndex(db, owner, pins), now)
        // uploads read real files of the phone: the demo shows the screens and sends nothing
        val uploads = if (demo) null else host.uploadSource().let { UploadManager(backend, SqlUploadStore(db, owner), it, now) }
        return FilesEnv(
            backend, FilesRepository(backend, owner, SqlFilesCache(db), backendId = if (demo) "demo" else "native", now = now),
            pins, host, now, demo, uploads,
        )
    }
}

class FilesApplication : Application() {
    lateinit var container: FilesContainer
        private set

    override fun onCreate() {
        super.onCreate()
        ProfileDefaults.serverUrl = BuildConfig.DEFAULT_SERVER_URL
        container = FilesContainer(this)
    }
}

val Context.filesContainer: FilesContainer get() = (applicationContext as FilesApplication).container
