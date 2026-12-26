// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.offline

import io.github.enricof64.eri.brainshell.sections.KnowledgeBackend
import io.github.enricof64.eri.brainshell.sections.MemoriesBackend
import io.github.enricof64.eri.brainshell.sections.SectionsBackend
import io.github.enricof64.eri.core.sync.offline.OfflinePackStore
import io.github.enricof64.eri.core.sync.offline.OfflinePackSync
import io.github.enricof64.eri.core.sync.offline.PackSource
import io.github.enricof64.eri.core.sync.offline.PackViews
import io.github.enricof64.eri.core.sync.offline.Staleness
import io.github.enricof64.eri.core.sync.offline.StoredPack
import io.github.enricof64.eri.core.sync.offline.asPackSource
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.Profile
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * The pocket pack (SPEC 898) of every profile of the app, behind ONE object the shell holds: one [OfflinePackSync] per profile
 * (its own store row, key and cursor), the banner's state, and the wipe on sign-out. Absent from [io.github.enricof64.eri.brainshell.BrainShellEnv]
 * = the feature is off and nothing here runs.
 */
class OfflinePackHost(
    private val repository: BrainRepository,
    private val store: OfflinePackStore,
    private val now: () -> Long,
    /** For tests: another source than the server. */
    private val sourceFor: ((profileId: String) -> PackSource)? = null,
) {
    // a map swapped by compare-and-set: the shell reads it from the UI, the pulls run elsewhere
    private val syncs = MutableStateFlow<Map<String, OfflinePackSync>>(emptyMap())
    private val _notice = MutableStateFlow<Staleness?>(null)

    /** Non-null while a screen is showing the copy on the phone instead of the server's answer: how old it is. */
    val notice: StateFlow<Staleness?> = _notice.asStateFlow()

    fun syncFor(profileId: String): OfflinePackSync {
        syncs.value[profileId]?.let { return it }
        val created = OfflinePackSync(
            profileId = profileId,
            source = sourceFor?.invoke(profileId) ?: PackSource { since -> repository.apiFor(profileId).asPackSource().fetch(since) },
            store = store,
            expectedUserId = { repository.profiles.state.value.profiles.firstOrNull { it.id == profileId }?.userId },
            now = now,
        )
        while (true) {
            val cur = syncs.value
            cur[profileId]?.let { return it }
            if (syncs.compareAndSet(cur, cur + (profileId to created))) return created
        }
    }

    /** The clock the host reads, for the status row's age. */
    fun nowMs(): Long = now()

    /** The copy of the ACTIVE profile, or null (no profile, nothing downloaded). */
    suspend fun activeStored(): StoredPack? =
        repository.profiles.state.value.active?.id?.let { syncFor(it).stored() }

    /** A screen is about to show [stored]: the banner says how old it is. */
    internal fun servedFromPack(stored: StoredPack) { _notice.value = Staleness.of(stored, now()) }

    /** The server answered a screen: the banner goes away. */
    internal fun servedOnline() { _notice.value = null }

    suspend fun forget(profileId: String) {
        syncFor(profileId).wipe()
        syncs.value = syncs.value - profileId
        _notice.value = null
    }

    /** Memorie and Contatti of an app that builds its own backends (Android's screens): the same fallback as [OfflineSectionsBackend]. */
    fun wrap(memories: MemoriesBackend): MemoriesBackend = OfflineMemories(memories, this)
    fun wrap(knowledge: KnowledgeBackend): KnowledgeBackend = OfflineKnowledge(knowledge, this)

    /** [inner] plus the wipe of the pack: the copy of a profile never outlives its sign-out. */
    fun wrap(inner: LogoutHooks): LogoutHooks = object : LogoutHooks by inner {
        override suspend fun cleanup(profile: Profile, keepLocal: Boolean) {
            forget(profile.id)   // first: the pack is sealed with a key that goes with it, whatever `keepLocal` says
            inner.cleanup(profile, keepLocal)
        }
    }
}

/**
 * [delegate] with Memorie, Contatti and Agenda falling back to the pack when the server cannot be reached (network, timeout, 5xx).
 * A rejected token (401/403) is NOT a fallback: the account screen says so and the copy is not shown as if all were well.
 * Everything else is the delegate's, untouched; and writes are never served from the pack.
 */
class OfflineSectionsBackend(
    private val delegate: SectionsBackend,
    private val host: OfflinePackHost,
) : SectionsBackend by delegate {
    override suspend fun memories(query: String): List<MemoryItem> =
        host.orPack({ delegate.memories(query) }) { PackViews.memories(it.pack, query) }

    override suspend fun calendar(from: String, to: String): List<CalendarEvent> =
        host.orPack({ delegate.calendar(from, to) }) { PackViews.calendar(it.pack, from, to) }

    override suspend fun contacts(query: String): List<ContactSummary> =
        host.orPack({ delegate.contacts(query) }) { PackViews.contacts(it.pack, query, 100) }

    override val memoriesPort: MemoriesBackend = OfflineMemories(delegate.memoriesPort, host)
    override val knowledgePort: KnowledgeBackend = OfflineKnowledge(delegate.knowledgePort, host)
}

internal class OfflineMemories(private val d: MemoriesBackend, private val host: OfflinePackHost) : MemoriesBackend by d {
    // the person / household chips of the online search have no meaning in the pack: it is the caller's own memories
    override suspend fun memories(q: MemoryQuery): List<MemoryItem> =
        host.orPack({ d.memories(q) }) { PackViews.memories(it.pack, q.text) }
}

internal class OfflineKnowledge(private val d: KnowledgeBackend, private val host: OfflinePackHost) : KnowledgeBackend by d {
    override suspend fun contacts(query: String, limit: Int): List<ContactSummary> =
        host.orPack({ d.contacts(query, limit) }) { PackViews.contacts(it.pack, query, limit) }
}

/** [online] first; if the server is unreachable or failing, the pack when there is one (and says so), else the original error. */
internal suspend fun <T> OfflinePackHost.orPack(online: suspend () -> T, pack: (StoredPack) -> T): T {
    try {
        return online().also { servedOnline() }
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        if (e is BrainApiException && e.isAuth) throw e
        if (e is BrainApiException && e.status in 400..499) throw e   // the server answered and refused: not a connectivity problem
        val stored = activeStored() ?: throw e
        servedFromPack(stored)
        return pack(stored)
    }
}
