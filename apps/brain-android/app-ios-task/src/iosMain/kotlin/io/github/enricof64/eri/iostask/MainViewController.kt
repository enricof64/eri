package io.github.enricof64.eri.iostask

import androidx.compose.ui.window.ComposeUIViewController
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.ServerReachability
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.KeychainSecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.UserDefaultsKeyValueStorage
import io.github.enricof64.eri.store.TasksSchema
import io.github.enricof64.eri.store.openIosSqlDb
import io.github.enricof64.eri.tasks.data.SqliteTaskStore
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.sync.ApiTasksRemote
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.tasks.sync.SyncEngine
import io.github.enricof64.eri.tasks.ui.TasksEnv
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import platform.Foundation.NSApplicationSupportDirectory
import platform.Foundation.NSFileManager
import platform.Foundation.NSNumber
import platform.Foundation.NSSearchPathForDirectoriesInDomains
import platform.Foundation.NSURL
import platform.Foundation.NSURLIsExcludedFromBackupKey
import platform.Foundation.NSUUID
import platform.Foundation.NSUserDomainMask
import platform.UIKit.UIViewController
import kotlin.time.Clock

/** The Compose UI as a view controller, hosted by the SwiftUI app (apps/brain-ios). */
fun MainViewController(): UIViewController {
    val dev = DevLaunchConfig.read()
    val keychain = KeychainSecretStorage()
    // DEBUG SEAM: an unsigned simulator build may be refused by the Keychain; a dev run then keeps the token in memory too.
    val secrets = if (dev != null) DevLaunchConfig.MemoryFallback(keychain) else keychain
    val profiles = PersistentProfileStore(UserDefaultsKeyValueStorage(), secrets)
    val http = brainHttpClient()
    val repository = BrainRepository(profiles, http)
    val env = TaskAppEnv(
        repository = repository,
        openSession = { profileId -> openSession(repository, http, profileId, dev?.fixture == true, dev?.keep == true) },
        devPrepare = { dev?.seed(profiles) },
    )
    return ComposeUIViewController { TaskApp(env) }
}

private fun nowMillis(): Long = Clock.System.now().toEpochMilliseconds()

/** The tasks of [profileId]: their SQLite file (one per profile) and their sync. */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
private fun openSession(repository: BrainRepository, http: io.ktor.client.HttpClient, profileId: String, fixture: Boolean = false, keep: Boolean = false): TasksSession {
    val file = "${tasksDirectory()}/tasks-${profileId.replace(Regex("[^A-Za-z0-9_-]"), "_")}.db"
    // DEBUG SEAM (-eriDevFixture): a throwaway file with invented tasks and no sync; never in release builds.
    if (fixture && !keep) NSFileManager.defaultManager.removeItemAtPath(file, null)
    val store = SqliteTaskStore(openIosSqlDb(file, TasksSchema))
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    val newId = { NSUUID().UUIDString }
    if (fixture) {
        val ops = TaskOps(store, ::nowMillis, newId)
        return TasksSession(
            env = TasksEnv(store, ops, null, scope, ::nowMillis, dev = DevLaunchConfig.readState()),
            close = { scope.cancel(); store.close() },
            prepare = { if (!keep || store.all().isEmpty()) TaskFixture.seed(store, ::nowMillis) },
        )
    }
    val engine = SyncEngine(store, ApiTasksRemote.of(repository, http, profileId), ::nowMillis, newId)
    val sync = SyncCoordinator(store, engine, ServerReachability(clock = ::nowMillis), scope)
    val ops = TaskOps(store, ::nowMillis, newId, onLocalChange = { sync.requestSoon() })
    return TasksSession(
        env = TasksEnv(store, ops, sync, scope, ::nowMillis),
        close = { sync.stop(); scope.cancel(); store.close() },
    )
}

/**
 * `Application Support/ERITask`: not Caches (the system may purge it, and it holds unsent edits); excluded from the
 * iCloud backup (a cache of the server: a restored backup must not resurrect old edits next to a newer server).
 */
@OptIn(ExperimentalForeignApi::class)
private fun tasksDirectory(): String {
    val base = (NSSearchPathForDirectoriesInDomains(NSApplicationSupportDirectory, NSUserDomainMask, true).firstOrNull() as? String) ?: "/tmp"
    val dir = "$base/ERITask"
    NSFileManager.defaultManager.createDirectoryAtPath(dir, true, null, null)
    NSURL.fileURLWithPath(dir).setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)
    return dir
}
