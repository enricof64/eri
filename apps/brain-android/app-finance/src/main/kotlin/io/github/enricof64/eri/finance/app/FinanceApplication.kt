// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance.app

import android.app.Application
import android.content.Context
import io.github.enricof64.eri.finance.FinanceCache
import io.github.enricof64.eri.finance.FinanceSchema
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
}

/** Hand-written dependencies (no DI framework for a few objects), as in ERI Task. */
class FinanceContainer(private val context: Context) {
    /** This app's OWN profiles and tokens (its own Keystore key): other ERI apps' logins are never shared with it. */
    val profiles = PersistentProfileStore(PrefsKeyValueStorage(context), KeystoreSecretStorage(context))
    private val watch = SessionWatch(profiles) { System.currentTimeMillis() }
    val http = brainHttpClient(observer = watch::observe)
    val repository = BrainRepository(profiles, http)

    /** `noBackupFilesDir`: the cache holds balances and must never be in a backup (the manifest turns backup off as well). */
    private val dir = File(context.noBackupFilesDir, "finance")
    private val caches = HashMap<String, SqlFinanceCache>()

    private fun file(profileId: String) = File(dir, profileId.replace(Regex("[^A-Za-z0-9_-]"), "_") + ".db")

    /** One SQLite file per profile. */
    fun cacheFor(profileId: String): FinanceCache = synchronized(caches) {
        caches.getOrPut(profileId) { SqlFinanceCache(openAndroidSqlDb(context, file(profileId).also { it.parentFile?.mkdirs() }.path, FinanceSchema)) }
    }

    /** Signing out: the profile's figures do not stay on the phone. */
    fun forget(profileId: String) {
        synchronized(caches) { caches.remove(profileId)?.close() }
        val f = file(profileId)
        listOf("", "-wal", "-shm", "-journal").forEach { File(f.path + it).delete() }
    }
}
