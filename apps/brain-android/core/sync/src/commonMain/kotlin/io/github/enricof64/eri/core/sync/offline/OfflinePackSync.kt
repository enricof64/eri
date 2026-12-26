// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** Where a pack comes from: the server (see [asPackSource]), or a fake in the tests. [since] null = a full pack. */
fun interface PackSource {
    suspend fun fetch(since: String?): OfflinePack
}

/** `GET /v1/app/offline-pack` decoded with the app's JSON. A body that is not a pack throws [BrainApiException] `decode`. */
fun BrainApi.asPackSource(): PackSource = PackSource { since ->
    val raw = offlinePack(since)
    try {
        BrainJson.decodeFromJsonElement(OfflinePack.serializer(), raw)
    } catch (e: Exception) {
        throw BrainApiException(200, "decode", "offline pack in an unexpected format", e)
    }
}

/** Why a pull did not update the pack. The stored pack is never touched by a failed pull. */
enum class PullFailure {
    /** The server could not be reached: the pack on the phone keeps answering. */
    OFFLINE,

    /** 401/403: the token is no longer accepted (the account screen already says so); nothing is stored or wiped here. */
    REJECTED,

    /** The server has no pack endpoint (404), or sent a pack version this build does not know: keep what is stored. */
    UNSUPPORTED,

    /** The pack belongs to another person than the profile's: never stored. */
    WRONG_USER,

    /** Anything else (5xx, a body that is not a pack). */
    SERVER,
}

sealed interface PullResult {
    data class Updated(val stored: StoredPack, val full: Boolean) : PullResult
    data class Failed(val reason: PullFailure) : PullResult
}

/** What the "Offline data" status row shows. */
data class PackStatus(
    val syncing: Boolean = false,
    /** Epoch ms of the last successful pull, null = nothing stored yet. */
    val lastSyncAtMs: Long? = null,
    val lastFailure: PullFailure? = null,
    val truncated: Boolean = false,
)

/**
 * The pull of ONE profile's pocket pack (SPEC 898): reads what is stored, asks the server for the changes since the stored cursor
 * (or for a full pack when [PackMerge.needsFull]), merges, stores. [expectedUserId] is the profile's verified user
 * (`Profile.userId`): a pack of anyone else is refused, so a wrong server answer never lands in this profile's store.
 * One pull at a time; a second call while one runs waits and then pulls again.
 */
class OfflinePackSync(
    private val profileId: String,
    private val source: PackSource,
    private val store: OfflinePackStore,
    private val expectedUserId: () -> String? = { null },
    private val now: () -> Long,
) {
    private val lock = Mutex()
    private val _status = MutableStateFlow(PackStatus())
    val status: StateFlow<PackStatus> = _status.asStateFlow()

    /** What is stored now (also fills [status] after a restart). Null when there is no pack. */
    suspend fun stored(): StoredPack? = store.load(profileId).also { s ->
        if (s != null) _status.update { it.copy(lastSyncAtMs = it.lastSyncAtMs ?: s.savedAtMs, truncated = s.pack.truncated) }
    }

    suspend fun refresh(): PullResult = lock.withLock {
        _status.update { it.copy(syncing = true) }
        val result = try {
            pull()
        } catch (e: CancellationException) {
            _status.update { it.copy(syncing = false) }
            throw e
        }
        _status.update {
            when (result) {
                is PullResult.Updated -> PackStatus(false, result.stored.savedAtMs, null, result.stored.pack.truncated)
                is PullResult.Failed -> it.copy(syncing = false, lastFailure = result.reason)
            }
        }
        result
    }

    private suspend fun pull(): PullResult {
        val t = now()
        val stored = store.load(profileId)
        val since = PackMerge.sinceFor(stored, t)
        var full = since == null
        var incoming = try {
            fetch(since)
        } catch (e: BrainApiException) {
            if (since != null && e.status == 422 && e.code == BAD_CURSOR) {
                full = true   // the cursor was refused: one full pull instead
                try { fetch(null) } catch (e2: BrainApiException) { return fail(e2) }
            } else {
                return fail(e)
            }
        }
        if (incoming.version != PackMerge.SUPPORTED_VERSION) return PullResult.Failed(PullFailure.UNSUPPORTED)
        val owner = expectedUserId()
        if (owner != null && !owner.equals(incoming.userId, ignoreCase = true)) return PullResult.Failed(PullFailure.WRONG_USER)
        // a pack that says "incremental" to a full request is stored as the full one it is
        if (full && incoming.incremental) incoming = incoming.copy(incremental = false)
        val merged = PackMerge.apply(stored, incoming, t)
        store.save(profileId, merged)
        return PullResult.Updated(merged, full = full)
    }

    private suspend fun fetch(since: String?): OfflinePack = try {
        source.fetch(since)
    } catch (e: BrainApiException) {
        throw e
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        throw BrainApiException(0, "network", e.message ?: "network", e)
    }

    private fun fail(e: BrainApiException): PullResult = PullResult.Failed(
        when {
            e.isNetwork -> PullFailure.OFFLINE
            e.isAuth -> PullFailure.REJECTED
            e.status == 404 -> PullFailure.UNSUPPORTED
            else -> PullFailure.SERVER
        },
    )

    /** Sign-out: the pack and its key are wiped (the store does both) and the status resets. */
    suspend fun wipe() = lock.withLock {
        store.wipe(profileId)
        _status.value = PackStatus()
    }

    private companion object {
        const val BAD_CURSOR = "offline_pack.bad_cursor"
    }
}
