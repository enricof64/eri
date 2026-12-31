// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.finance.FinanceCache
import io.github.enricof64.eri.finance.FinanceSchema
import io.github.enricof64.eri.finance.PayloadCipher
import io.github.enricof64.eri.finance.keystorePayloadCipher
import io.github.enricof64.eri.financeui.AppLockController
import io.github.enricof64.eri.finance.SqlFinanceCache
import io.github.enricof64.eri.security.KeystoreSecretStorage
import io.github.enricof64.eri.security.PrefsKeyValueStorage
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.SessionWatch
import io.github.enricof64.eri.store.openAndroidSqlDb
import java.io.File

class FinanceApplication : Application() {
    val container: FinanceContainer by lazy { FinanceContainer(this) }

    override fun onCreate() {
        super.onCreate()
        // the alert channels exist from the first start (visible in Android's settings); the registration is a no-op until the alerts are switched on
        runCatching { io.github.enricof64.eri.finance.app.push.FinanceNotifier.createChannels(this) }
        runCatching { io.github.enricof64.eri.finance.app.push.FinancePushManager.registerAll(this) }
    }
}

/** The container of the running app (the push service has no activity to ask). */
val Context.financeContainer: FinanceContainer get() = (applicationContext as FinanceApplication).container

/** Hand-written dependencies (no DI framework for a few objects), as in ERI Task. */
class FinanceContainer(
    private val context: Context,
    /** The cache cipher of one profile (slug). The Keystore in production; Robolectric has no AndroidKeyStore, so the tests pass their own. */
    private val cipherFactory: (String) -> PayloadCipher = ::keystorePayloadCipher,
) {
    /** This app's OWN profiles and tokens (its own Keystore key): other ERI apps' logins are never shared with it. */
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    private val watch = SessionWatch(profiles) { System.currentTimeMillis() }
    val http = brainHttpClient(observer = watch::observe)
    val repository = BrainRepository(profiles, http)

    /** Outlives screens: the push registration keeps running while no activity is on screen. */
    val scope = kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.Default)

    /** Stable per-install id of this phone for the push registration (`device_id`). */
    val deviceId: String = PrefsKeyValueStorage(context).let { kv ->
        kv.getString("push_device_id") ?: java.util.UUID.randomUUID().toString().also { kv.putString("push_device_id", it) }
    }

    /** The activity the biometric prompt attaches to. */
    val foreground = ForegroundActivity()

    /**
     * The app lock. It lives here (memory of the process), not in the activity: a rotation does not lock, and a new process always
     * starts locked. Nothing outside this object can unlock it; intents and deep links never reach it.
     */
    /** «Allow screenshots»: a local choice of this app on this phone (default allowed), applied to the window by the activity. */
    val screenshots = io.github.enricof64.eri.ui.privacy.ScreenshotPolicy(PrefsScreenshotSettings(context))

    /** «Hide amounts»: a local choice of this app on this phone, kept in private preferences. */
    val amounts = io.github.enricof64.eri.financeui.AmountsVisibility(PrefsAmountsStore(context))

    /** «Blank the app switcher while amounts are hidden»: a local option (off by default); the activity applies it with the eye's state. */
    val switcher = io.github.enricof64.eri.financeui.SwitcherPrivacy(PrefsSwitcherSettings(context))

    val lock = AppLockController(BiometricAuthenticator(context, foreground::get), PrefsLockSettings(context)) { System.currentTimeMillis() }

    /** `noBackupFilesDir`: the cache holds balances and must never be in a backup (the manifest turns backup off as well). */
    private val dir = File(context.noBackupFilesDir, "finance")
    private val caches = HashMap<String, SqlFinanceCache>()

    private fun slug(profileId: String) = profileId.replace(Regex("[^A-Za-z0-9_-]"), "_")
    private fun file(profileId: String) = File(dir, slug(profileId) + FinanceSchema.FILE_SUFFIX)

    /** The cache key of one profile: generated in, and never leaving, the Android Keystore. */
    private fun cipher(profileId: String): PayloadCipher = cipherFactory(slug(profileId))

    init {
        // v1 cache files held the figures in CLEAR: unlink them (the cache refills from the server; dropping their rows would leave the text in free pages)
        dir.listFiles()?.filter { it.isFile && !it.name.endsWith(FinanceSchema.FILE_SUFFIX) && !it.name.contains(FinanceSchema.FILE_SUFFIX + "-") }?.forEach { it.delete() }
    }

    /** One SQLite file per profile; its payloads are sealed with that profile's Keystore key. */
    fun cacheFor(profileId: String): FinanceCache = synchronized(caches) {
        caches.getOrPut(profileId) { SqlFinanceCache(openAndroidSqlDb(context, file(profileId).also { it.parentFile?.mkdirs() }.path, FinanceSchema), cipher(profileId)) }
    }

    /** Signing out: the profile's figures do not stay on the phone, and neither does the key that sealed them. */
    fun forget(profileId: String) {
        synchronized(caches) { caches.remove(profileId)?.close() }
        val f = file(profileId)
        listOf("", "-wal", "-shm", "-journal").forEach { File(f.path + it).delete() }
        cipher(profileId).destroyKey()
    }
}
