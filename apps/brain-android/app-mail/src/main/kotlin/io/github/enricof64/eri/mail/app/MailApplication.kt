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
import io.github.enricof64.eri.mail.app.push.MailNotifier
import io.github.enricof64.eri.mail.app.push.MailPushManager
import io.github.enricof64.eri.mail.app.sync.MailAlertPrefs
import io.github.enricof64.eri.mail.app.sync.MailSyncScheduler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import java.io.File
import java.util.UUID

class MailApplication : Application() {
    val container: MailContainer by lazy { MailContainer(this) }

    override fun onCreate() {
        super.onCreate()
        // the «New mail» channel exists from the first start (visible in Android's settings), and the connector wants a re-registration
        // at every start; the periodic check is queued (unique) while it is on and the app has been opened lately
        runCatching { MailNotifier.createChannels(this) }
        runCatching { MailPushManager.registerAll(this) }
        runCatching { if (MailAlertPrefs(this).syncOn) MailSyncScheduler.ensure(this) }
    }
}

/** The container of the running app (the push service and the worker have no activity to ask). */
val Context.mailContainer: MailContainer get() = (applicationContext as MailApplication).container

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

    /** Outlives screens: the push registration and the alerts' state keep running while no activity is on screen. */
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    /** Stable per-install id of this phone for the push registration (`device_id`). */
    val deviceId: String = PrefsKeyValueStorage(context).let { kv ->
        kv.getString(KEY_DEVICE_ID) ?: UUID.randomUUID().toString().also { kv.putString(KEY_DEVICE_ID, it) }
    }

    val alertPrefs = MailAlertPrefs(context)

    /** The activity the biometric prompt attaches to. */
    val foreground = ForegroundActivity()

    /** Settings > «New mail»: the push alert and the periodic check (the activity answers the permission prompt through [AndroidMailAlerts.onPermissionResult]). */
    val alerts = AndroidMailAlerts(context, scope, alertPrefs, foreground::get) { (foreground.get() as? MainActivity)?.askNotificationPermission() }

    /**
     * The app lock. It lives here (memory of the process), not in the activity: a rotation does not lock, and a new process always
     * starts locked. Nothing outside this object can unlock it; there is no intent or link that reaches it.
     */
    /** «Allow screenshots»: a local choice of this app on this phone (default allowed), applied to the window by the activity. */
    val screenshots = io.github.enricof64.eri.ui.privacy.ScreenshotPolicy(PrefsScreenshotSettings(context))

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

    /**
     * Signing out, FIRST: the server forgets this phone's push endpoint (it needs the token, which is still stored at this point) and the
     * periodic check goes. Bounded by the caller, so an unreachable server never holds the sign-out back.
     */
    suspend fun beforeSignOut(profileId: String) {
        val profile = profiles.state.value.profiles.firstOrNull { it.id == profileId } ?: return
        runCatching { MailPushManager.forgetProfile(context, profile) }
        MailSyncScheduler.cancel(context)
        alertPrefs.lastUnread = null
    }

    /** Signing out: the profile's mail does not stay on the phone, and neither does the key that sealed it. */
    fun forget(profileId: String) {
        synchronized(caches) { caches.remove(profileId)?.close() }
        val f = file(profileId)
        listOf("", "-wal", "-shm", "-journal").forEach { File(f.path + it).delete() }
        cipher(profileId).destroyKey()
        AndroidMailFiles.purge(context)
    }

    private companion object {
        const val KEY_DEVICE_ID = "mail_device_id"
    }
}
