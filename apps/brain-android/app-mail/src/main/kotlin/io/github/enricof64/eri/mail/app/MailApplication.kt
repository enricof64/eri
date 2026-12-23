// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import android.app.Application
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import io.github.enricof64.eri.mail.MailCache
import io.github.enricof64.eri.mail.MailSchema
import io.github.enricof64.eri.mail.PayloadCipher
import io.github.enricof64.eri.mail.SqlMailCache
import io.github.enricof64.eri.mail.keystoreMailCipher
import io.github.enricof64.eri.mailui.AppLockController
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.store.openAndroidSqlDb
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import java.io.File

class MailApplication : Application() {
    val container: MailContainer by lazy { MailContainer(this) }
}

/** Hand-written dependencies (no DI framework for a few objects), as in ERI Finance and ERI Task. */
class MailContainer(
    private val context: Context,
    /** The cache cipher of one profile (slug). The Keystore in production; Robolectric has no AndroidKeyStore, so the tests pass their own. */
    private val cipherFactory: (String) -> PayloadCipher = ::keystoreMailCipher,
) {
    /** This app's OWN profiles and tokens (its own Keystore key): other ERI apps' logins are never shared with it. */
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    private val watch = SessionWatch(profiles) { System.currentTimeMillis() }
    val http = brainHttpClient(observer = watch::observe)
    val repository = BrainRepository(profiles, http)

    /** The activity the biometric prompt attaches to. */
    val foreground = ForegroundActivity()

    /**
     * The app lock. It lives here (memory of the process), not in the activity: a rotation does not lock, and a new process always
     * starts locked. Nothing outside this object can unlock it; there is no intent or link that reaches it.
     */
    val lock = AppLockController(BiometricAuthenticator(context, foreground::get), PrefsLockSettings(context)) { System.currentTimeMillis() }

    /** «Look at the server now»: the app came to the foreground or the network came back (the outbox goes out and the list refreshes). */
    private val _signal = MutableSharedFlow<Unit>(extraBufferCapacity = 1)
    val refreshSignal: SharedFlow<Unit> = _signal.asSharedFlow()
    fun kick() { _signal.tryEmit(Unit) }

    private val netCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) { kick() }
    }

    fun watchNetwork() {
        runCatching { (context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager).registerDefaultNetworkCallback(netCallback) }
    }

    fun unwatchNetwork() {
        runCatching { (context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager).unregisterNetworkCallback(netCallback) }
    }

    /** `noBackupFilesDir`: the cache holds mail text and must never be in a backup (the manifest turns backup off as well). */
    private val dir = File(context.noBackupFilesDir, "mail")
    private val caches = HashMap<String, SqlMailCache>()

    private fun slug(profileId: String) = profileId.replace(Regex("[^A-Za-z0-9_-]"), "_")
    private fun file(profileId: String) = File(dir, slug(profileId) + MailSchema.FILE_SUFFIX)

    /** The cache key of one profile: generated in, and never leaving, the Android Keystore. */
    private fun cipher(profileId: String): PayloadCipher = cipherFactory(slug(profileId))

    /** One SQLite file per profile; its mail is sealed with that profile's Keystore key. */
    fun cacheFor(profileId: String): MailCache = synchronized(caches) {
        caches.getOrPut(profileId) { SqlMailCache(openAndroidSqlDb(context, file(profileId).also { it.parentFile?.mkdirs() }.path, MailSchema), cipher(profileId)) }
    }

    /** Signing out: the profile's mail does not stay on the phone, and neither does the key that sealed it. */
    fun forget(profileId: String) {
        synchronized(caches) { caches.remove(profileId)?.close() }
        val f = file(profileId)
        listOf("", "-wal", "-shm", "-journal").forEach { File(f.path + it).delete() }
        cipher(profileId).destroyKey()
    }
}
