// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.history.AgentAutonomyCaps
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.coroutines.CancellationException

/**
 * What the server last said it offers for autonomous agents (crews, roster, proposals inbox), kept on the device.
 * The drawer's tiles (Crew…) are drawn from it until the new answer arrives, so the grid does not jump or lose a tile
 * on a cold start. One store per profile. A missing or unreadable copy is `null`, never an error: the server stays the
 * source of truth (a flag is the server's, never inferred) and replaces the copy on every answer.
 */
interface AutonomyCache {
    suspend fun load(): AgentAutonomyCaps?
    suspend fun save(caps: AgentAutonomyCaps)
}

object NoAutonomyCache : AutonomyCache {
    override suspend fun load(): AgentAutonomyCaps? = null
    override suspend fun save(caps: AgentAutonomyCaps) = Unit
}

/** [AutonomyCache] over a [BlobStore] (a file on Android, on iOS). Any I/O or decode failure is swallowed. */
class BlobAutonomyCache(private val store: BlobStore, private val name: String = "agents-autonomy.json") : AutonomyCache {
    override suspend fun load(): AgentAutonomyCaps? = try {
        store.read(name)?.let { BrainJson.decodeFromString(AgentAutonomyCaps.serializer(), it) }
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        null
    }

    override suspend fun save(caps: AgentAutonomyCaps) {
        try {
            store.write(name, BrainJson.encodeToString(AgentAutonomyCaps.serializer(), caps))
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // the copy is a convenience: not being able to keep it changes nothing
        }
    }
}
