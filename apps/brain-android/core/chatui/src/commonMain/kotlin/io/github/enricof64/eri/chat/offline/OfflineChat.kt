// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.offline

import io.github.enricof64.eri.shared.localbrain.CacheSnippet
import io.github.enricof64.eri.shared.localbrain.OfflinePrompt
import io.github.enricof64.eri.shared.net.ServerReachability

/** Everything the conversation needs to answer without the server (SPEC §16.9). */
class OfflineChat(
    val brain: LocalBrain,
    val queue: PendingQueue,
    /** The family's shared "is the server reachable" rule. */
    val reachability: ServerReachability,
    val texts: Texts,
    val prompt: OfflinePrompt = OfflinePrompt(),
    /** Seconds since the epoch. */
    val now: () -> Double = { kotlin.time.Clock.System.now().toEpochMilliseconds() / 1000.0 },
    /** Whose brain cache to search in Second Brain: this profile's server and user id. */
    val ownerServer: String? = null,
    val ownerUserId: String? = null,
) {
    data class Texts(
        /** Short system prompt: offline, no server tools, cite the cache, answer in the user's language. */
        val system: String,
        /** Header of the snippet block in the prompt. */
        val cacheHeader: String,
        /** Formats a `cached_at` (epoch millis), for the prompt and the citation. */
        val date: (Long) -> String,
        /** The citation line under an answer that used the cache: (date, kinds) → text. */
        val citation: (String, String) -> String,
        /** Localised name of a cache kind (`today`, `contacts`…). */
        val kind: (String) -> String,
        val notInstalled: String,
        val noModel: String,
        val failed: String,
        val noAttachments: String,
        /** Shown in the selector when ERI Brain does not say its model's name. */
        val localModelName: String = "on-device",
    )

    /** The line that tells where an offline answer's facts came from ("from the cache of 7 Oct 14:02 · Contacts"). */
    fun citation(used: List<CacheSnippet>): String? {
        if (used.isEmpty()) return null
        val oldest = OfflinePrompt.oldest(used) ?: return null
        return texts.citation(texts.date(oldest), OfflinePrompt.kindsOf(used).joinToString(", ") { texts.kind(it) })
    }

    /** Model label stored with an offline answer. */
    fun modelLabel(name: String?): String = "local:" + (name?.takeIf { it.isNotBlank() } ?: "model")
}
