// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.speaker

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlin.math.sqrt

/**
 * Voice recognition (design: docs/design/2026-12-08-voice-in-noise.md).
 *
 * A [SpeakerProfile] is what ERI keeps to know "is this the owner's voice": a few
 * embeddings (numbers, a few hundred floats each), never audio. It belongs to ONE
 * user ([userId]); the store that holds it is per user and nobody else (not even an
 * admin) can read or delete it. It is biometric data: it stays on the phone, is
 * never synced, never logged, never in diagnostics.
 */
@Serializable
data class SpeakerCentroid(
    /** `it`, `en`, `fr`, or `free` for free speech in another language. */
    val lang: String,
    /** One of [SpeakerCondition]'s ids. */
    val condition: String,
    val vector: List<Float>,
    val addedAt: Long,
)

/** How the person was speaking when a centroid was recorded (guided steps). */
enum class SpeakerCondition(val id: String) {
    NORMAL("normal"), QUIET("quiet"), LOUD("loud"), FAR("far"), NOISY("noisy");

    companion object {
        fun of(id: String): SpeakerCondition? = entries.firstOrNull { it.id == id }
    }
}

@Serializable
data class SpeakerProfile(
    val userId: String,
    /** Embeddings of different models are not comparable: a model change means re-enrolling. */
    val modelId: String,
    /** When the person gave the (separate, explicit) consent for this biometric data. */
    val consentAt: Long,
    val centroids: List<SpeakerCentroid> = emptyList(),
) {
    val languages: List<String> get() = centroids.map { it.lang }.distinct()
    val isEmpty: Boolean get() = centroids.isEmpty()

    /**
     * Best cosine similarity of [embedding] against every centroid and their
     * mean: covers "whisper to loud" without any change of model. 0 for an empty profile.
     */
    fun score(embedding: FloatArray): Float {
        if (centroids.isEmpty()) return 0f
        val e = SpeakerMath.normalize(embedding)
        val vs = centroids.map { SpeakerMath.normalize(it.vector.toFloatArray()) }
        val best = vs.maxOf { SpeakerMath.dot(e, it) }
        val mean = SpeakerMath.dot(e, SpeakerMath.normalize(SpeakerMath.mean(vs)))
        return maxOf(best, mean)
    }

    /**
     * Adds a centroid. At most [MAX_PER_KIND] per (language, condition): past the
     * cap the oldest of the same kind is replaced.
     */
    fun withCentroid(c: SpeakerCentroid): SpeakerProfile {
        val same = centroids.filter { it.lang == c.lang && it.condition == c.condition }.sortedBy { it.addedAt }
        val drop = if (same.size >= MAX_PER_KIND) same.take(same.size - MAX_PER_KIND + 1).toSet() else emptySet()
        return copy(centroids = centroids.filterNot { it in drop } + c)
    }

    fun withoutLanguage(lang: String): SpeakerProfile = copy(centroids = centroids.filterNot { it.lang == lang })

    fun encode(): String = JSON.encodeToString(serializer(), this)

    companion object {
        const val MAX_PER_KIND = 4
        private val JSON = Json { ignoreUnknownKeys = true }

        fun decode(text: String): SpeakerProfile? = runCatching { JSON.decodeFromString(serializer(), text) }.getOrNull()
    }
}

/** Where a person's profile lives. One store per user: `load`/`delete` take no other user's id. */
interface SpeakerProfileStore {
    fun load(): SpeakerProfile?
    fun save(profile: SpeakerProfile)
    /** Deletes everything held for this user (profile and any enrollment leftovers). */
    fun delete()
}

object SpeakerMath {
    fun dot(a: FloatArray, b: FloatArray): Float {
        val n = minOf(a.size, b.size)
        var s = 0f
        for (i in 0 until n) s += a[i] * b[i]
        return s
    }

    fun norm(a: FloatArray): Float = sqrt(dot(a, a))

    fun normalize(a: FloatArray): FloatArray {
        val n = norm(a)
        return if (n <= 1e-9f) a.copyOf() else FloatArray(a.size) { a[it] / n }
    }

    fun cosine(a: FloatArray, b: FloatArray): Float = dot(normalize(a), normalize(b))

    /** Component-wise mean of equally long vectors (not normalised). */
    fun mean(vs: List<FloatArray>): FloatArray {
        require(vs.isNotEmpty())
        val out = FloatArray(vs[0].size)
        for (v in vs) for (i in out.indices) out[i] += v[i]
        for (i in out.indices) out[i] /= vs.size
        return out
    }
}
