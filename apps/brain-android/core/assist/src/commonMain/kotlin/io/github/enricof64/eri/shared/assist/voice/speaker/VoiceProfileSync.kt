// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.speaker

import io.github.enricof64.eri.shared.net.VoiceCentroidWire
import io.github.enricof64.eri.shared.net.VoiceProfileWire

/**
 * One voice profile per person, shared by all of their devices (SPEC §850.6). This file is the portable
 * part (commonMain), so a desktop or web client can reuse it: the merge rule, the wire mapping and the
 * pull/push decisions. The server holds the profile encrypted for the signed-in user only; each device keeps
 * a local cache and works from it offline.
 */
object SpeakerProfileMerge {
    private fun newest(p: SpeakerProfile, lang: String): Long = p.centroids.filter { it.lang == lang }.maxOfOrNull { it.addedAt } ?: 0L

    /**
     * The same rule as the server (`voice_profile.merge`): per language the side whose newest centroid is
     * newer wins that whole language (ties go to [new]); the languages of both sides are kept. A different
     * model cannot be merged (embeddings are not comparable): the side with the newest centroid replaces the other.
     */
    fun merge(old: SpeakerProfile?, new: SpeakerProfile): SpeakerProfile {
        if (old == null || old.isEmpty) return new
        if (new.isEmpty) return old
        if (old.modelId != new.modelId) {
            return if (new.centroids.maxOf { it.addedAt } >= old.centroids.maxOf { it.addedAt }) new else old
        }
        val langs = (old.languages + new.languages).distinct().sorted()
        val out = langs.flatMap { lang ->
            val side = if (newest(new, lang) >= newest(old, lang)) new else old
            side.centroids.filter { it.lang == lang }
        }
        return new.copy(consentAt = maxOf(old.consentAt, new.consentAt), centroids = out)
    }
}

fun SpeakerProfile.toWire(): VoiceProfileWire = VoiceProfileWire(
    modelId = modelId,
    consentAt = consentAt,
    dim = centroids.firstOrNull()?.vector?.size ?: 0,
    centroids = centroids.map { VoiceCentroidWire(it.lang, it.condition, it.vector, it.addedAt) },
)

fun VoiceProfileWire.toProfile(userId: String): SpeakerProfile = SpeakerProfile(
    userId = userId,
    modelId = modelId,
    consentAt = consentAt,
    centroids = centroids.map { SpeakerCentroid(it.lang, it.condition, it.vector, it.addedAt) },
)

/** The server side of the sync, as the apps see it (the real one wraps `SectionsApi`). */
interface VoiceProfileRemote {
    /** The caller's profile on the server, or null when there is none. */
    suspend fun get(): VoiceProfileWire?
    /** Uploads; returns what the server now holds (merged unless [replace]). */
    suspend fun put(profile: VoiceProfileWire, replace: Boolean): VoiceProfileWire
    suspend fun delete()
}

/** What a pull or a push did, for the UI and for the tests. */
sealed interface SyncOutcome {
    /** Nothing to change on this device. */
    data object Unchanged : SyncOutcome
    /** The server holds the same profile as this device: it is in step. */
    data object InSync : SyncOutcome
    /** The server has no profile although this device had synced one: it was deleted elsewhere, drop the local copy. */
    data object Deleted : SyncOutcome
    /** This device now holds [profile] (downloaded or merged). */
    data class Updated(val profile: SpeakerProfile) : SyncOutcome
    /** The server's profile was made with another model than the one this app ships: it cannot be used here. */
    data class ModelMismatch(val remoteModelId: String) : SyncOutcome
    /** Server unreachable or it refused: the local cache keeps working. */
    data class Failed(val message: String) : SyncOutcome
}

object VoiceProfileSync {
    /**
     * New device / new login / app start: bring the server's profile here. With no local profile the server's
     * is adopted; with both, they are merged by language (newest wins). A local profile that the person has not
     * agreed to share ([shared] false) is never uploaded by a pull, and the server's one is not mixed into it
     * silently: the pull then adopts nothing and reports [SyncOutcome.Unchanged].
     *
     * A server that has NO profile (404) after this device had [hadSynced] one means the person deleted it
     * (here or on another device, or erased their data): the result is [SyncOutcome.Deleted] and the caller
     * drops the local copy, so a deleted voiceprint does not live on in a phone's cache. A device that never
     * synced (a profile only on this phone) is left alone.
     */
    suspend fun pull(
        remote: VoiceProfileRemote, local: SpeakerProfile?, userId: String, currentModelId: String, shared: Boolean,
        hadSynced: Boolean = false,
    ): SyncOutcome {
        val wire = try { remote.get() } catch (e: Exception) { return SyncOutcome.Failed(e.message ?: e::class.simpleName.orEmpty()) }
            ?: return if (hadSynced && local != null && !local.isEmpty) SyncOutcome.Deleted else SyncOutcome.Unchanged
        if (wire.modelId != currentModelId) return SyncOutcome.ModelMismatch(wire.modelId)
        if (local != null && !local.isEmpty && !shared) return SyncOutcome.Unchanged
        val merged = SpeakerProfileMerge.merge(local?.takeIf { it.modelId == currentModelId }, wire.toProfile(userId))
        return if (merged == local) SyncOutcome.InSync else SyncOutcome.Updated(merged)
    }

    /**
     * After an enrollment (or when the person agrees to share an existing local profile): upload [profile] and
     * adopt what the server returns (it may have merged in a language another device recorded).
     * [replace] = the profile is the whole truth (a language was deleted on this device).
     */
    suspend fun push(remote: VoiceProfileRemote, profile: SpeakerProfile, userId: String, replace: Boolean = false): SyncOutcome {
        if (profile.isEmpty && !replace) return SyncOutcome.Unchanged
        return try {
            val back = remote.put(profile.toWire(), replace).toProfile(userId)
            if (back == profile) SyncOutcome.Unchanged else SyncOutcome.Updated(back)
        } catch (e: Exception) {
            SyncOutcome.Failed(e.message ?: e::class.simpleName.orEmpty())
        }
    }

    /** "Delete everywhere": the server's copy goes first; the caller deletes the local one only on success or when offline is accepted. */
    suspend fun deleteEverywhere(remote: VoiceProfileRemote): SyncOutcome = try {
        remote.delete(); SyncOutcome.Unchanged
    } catch (e: Exception) {
        SyncOutcome.Failed(e.message ?: e::class.simpleName.orEmpty())
    }
}
