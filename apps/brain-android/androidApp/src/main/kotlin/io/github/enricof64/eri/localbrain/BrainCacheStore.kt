package io.github.enricof64.eri.localbrain

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.shared.localbrain.BrainCacheSearch
import io.github.enricof64.eri.shared.localbrain.BrainCacheSnapshot
import io.github.enricof64.eri.shared.localbrain.BrainCacheSnippets
import io.github.enricof64.eri.shared.localbrain.CacheKinds
import io.github.enricof64.eri.shared.localbrain.CacheSearchRequest
import io.github.enricof64.eri.shared.localbrain.CacheSnippet
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.ui.sections.sections
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.File

/**
 * The on-device brain cache (SPEC §16.9): a small JSON snapshot per profile
 * with what the phone can still use without the server — today's agenda,
 * recent memories, open tasks, contacts, the last notifications. Refreshed in
 * the background when the server is reachable and the copy is older than
 * [STALE_MS] (and at most once per [MIN_GAP_MS]); every kind is fetched on its
 * own, so one failing section keeps its previous copy.
 *
 * Private app storage (`noBackupFilesDir`): read only by this app, and lent
 * to the family's apps through [LocalBrainService] one search at a time.
 *
 * One file per profile id, and every read names its profile (multi-user audit,
 * finding 20): a refresh captures the profile ONCE and fetches with that
 * profile's own client, so switching profile in the middle cannot write one
 * person's data into the other's cache; removing a profile deletes its file
 * ([delete], from [io.github.enricof64.eri.ProfileCleanup]).
 */
class BrainCacheStore(private val context: Context, private val app: AppContainer) {
    private val lock = Mutex()
    private val lastAttempt = java.util.concurrent.ConcurrentHashMap<String, Long>()

    private fun file(profileId: String) =
        File(context.noBackupFilesDir, "brain-cache/" + profileId.replace(Regex("[^A-Za-z0-9_-]"), "_") + ".json")

    /**
     * Debug only, like `local-model-test.litertlm`: a snapshot pushed with
     * `adb push cache.json /sdcard/Android/data/io.github.enricof64.eri.debug/files/brain-cache-test.json`
     * replaces the real one (to try the offline chat with fictional data). Remove it to go back.
     */
    private val testSnapshot: File? =
        if (io.github.enricof64.eri.BuildConfig.DEBUG) context.getExternalFilesDir(null)?.let { File(it, "brain-cache-test.json") } else null

    fun snapshot(profileId: String?): BrainCacheSnapshot {
        testSnapshot?.takeIf { it.isFile }?.let { return BrainCacheSnapshot.fromJson(runCatching { it.readText() }.getOrNull()) }
        val f = profileId?.let(::file) ?: return BrainCacheSnapshot()
        return if (f.isFile) BrainCacheSnapshot.fromJson(runCatching { f.readText() }.getOrNull()) else BrainCacheSnapshot()
    }

    /** Searches the cache of [profileId] only; no profile = nothing. */
    fun search(profileId: String?, request: CacheSearchRequest): List<CacheSnippet> =
        if (profileId == null) emptyList() else BrainCacheSearch.search(snapshot(profileId).all(), request)

    /** The profile was removed from the phone: its cache goes with it. */
    suspend fun delete(profileId: String) = lock.withLock {
        val f = file(profileId)
        f.delete()
        File(f.path + ".tmp").delete()
        lastAttempt.remove(profileId)
        Unit
    }

    /** Starts the background refresh: now if stale, and whenever the server becomes reachable again. */
    fun start() {
        app.appScope.launch { app.connectivity.onlineFlow.filter { it }.collect { refresh(force = false) } }
        // Another profile became active: its own cache, if stale.
        app.appScope.launch {
            app.profiles.state.map { it.active?.id }.distinctUntilChanged().drop(1).collect { refresh(force = false) }
        }
    }

    suspend fun refresh(force: Boolean): Int? = lock.withLock {
        // The profile is captured ONCE: every fetch below uses its own client.
        val profile = app.profiles.state.value.active ?: return@withLock null
        val now = System.currentTimeMillis()
        val snap = snapshot(profile.id)
        val oldest = CacheKinds.ALL.minOf { snap.kinds[it]?.cachedAt ?: 0L }
        if (!force && (now - oldest < STALE_MS || now - (lastAttempt[profile.id] ?: 0L) < MIN_GAP_MS)) return@withLock null
        if (!app.connectivity.online()) return@withLock null
        lastAttempt[profile.id] = now
        val brain = try { app.repository.apiFor(profile.id) } catch (e: Exception) { return@withLock null }
        val sections = try { app.sections.apiFor(profile.id) } catch (e: Exception) { return@withLock null }
        var out = snap
        suspend fun kind(name: String, fetch: suspend () -> List<CacheSnippet>) {
            try {
                out = out.with(name, fetch(), System.currentTimeMillis())
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "brain cache: $name not refreshed (${e.message})")
            }
        }
        kind(CacheKinds.TODAY) { BrainCacheSnippets.today(brain.today()) }
        kind(CacheKinds.MEMORIES) { BrainCacheSnippets.memories(sections.memories(MemoryQuery(limit = MEMORIES))) }
        kind(CacheKinds.TASKS) { BrainCacheSnippets.tasks(sections.tasks(done = false)) }
        kind(CacheKinds.CONTACTS) { BrainCacheSnippets.contacts(sections.contacts(limit = CONTACTS)) }
        kind(CacheKinds.NOTIFICATIONS) { BrainCacheSnippets.notifications(sections.notifications(limit = NOTIFICATIONS).results) }
        if (out == snap) return@withLock 0
        // Removed while we were fetching: nothing is written back for it.
        if (app.profiles.state.value.profiles.none { it.id == profile.id }) return@withLock null
        val f = file(profile.id)
        f.parentFile?.mkdirs()
        val tmp = File(f.path + ".tmp")
        tmp.writeText(out.toJson())
        if (!tmp.renameTo(f)) { f.delete(); tmp.renameTo(f) }
        val n = out.all().size
        Log.i(TAG, "brain cache refreshed: ${out.info().joinToString { "${it.kind}=${it.count}" }}")
        n
    }

    companion object {
        const val TAG = "BrainLocalBrain"
        const val STALE_MS = 6 * 3_600_000L
        const val MIN_GAP_MS = 10 * 60_000L
        const val MEMORIES = 150
        const val CONTACTS = 300
        const val NOTIFICATIONS = 30
    }
}
