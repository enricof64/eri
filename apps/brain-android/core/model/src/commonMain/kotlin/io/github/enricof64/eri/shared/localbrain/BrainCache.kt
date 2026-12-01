// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.localbrain

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.Serializable

/**
 * The on-device brain cache as stored by the provider: per kind, the snippets
 * of the last refresh and when it happened. Small by design (a few hundred
 * short texts): it is what a 2B model on the phone can use without the server.
 */
@Serializable
data class BrainCacheSnapshot(
    val kinds: Map<String, BrainCacheKind> = emptyMap(),
) {
    fun with(kind: String, snippets: List<CacheSnippet>, at: Long): BrainCacheSnapshot =
        copy(kinds = kinds + (kind to BrainCacheKind(at, snippets.take(MAX_PER_KIND).map { it.copy(kind = kind, cachedAt = at) })))

    fun info(): List<CacheKindInfo> = kinds.entries.sortedBy { it.key }.map { (k, v) -> CacheKindInfo(k, v.snippets.size, v.cachedAt) }

    fun all(): List<CacheSnippet> = kinds.values.flatMap { it.snippets }

    fun toJson(): String = BrainJson.encodeToString(serializer(), this)

    companion object {
        const val MAX_PER_KIND = 300
        fun fromJson(json: String?): BrainCacheSnapshot =
            json?.let { runCatching { BrainJson.decodeFromString(serializer(), it) }.getOrNull() } ?: BrainCacheSnapshot()
    }
}

@Serializable
data class BrainCacheKind(val cachedAt: Long = 0, val snippets: List<CacheSnippet> = emptyList())

/**
 * Keyword retrieval over the cache: no embeddings on the phone, but accent- and
 * case-folded words, prefix matches ("dentist" finds "dentista") and a boost
 * for the day-bound kinds when the question is about today/tomorrow. Good
 * enough for "when is X's birthday", "what do I have today", "Y's number".
 */
object BrainCacheSearch {

    fun search(snippets: List<CacheSnippet>, request: CacheSearchRequest): List<CacheSnippet> {
        val pool = if (request.kinds.isEmpty()) snippets else snippets.filter { it.kind in request.kinds }
        val terms = terms(request.query)
        val dayQuestion = terms.any { it in DAY_WORDS }
        val scored = pool.mapNotNull { s ->
            val words = words("${s.title} ${s.text}")
            val titleWords = words(s.title)
            var score = 0.0
            for (t in terms) {
                when {
                    t in titleWords -> score += 3.0
                    t in words -> score += 2.0
                    t.length >= 4 && words.any { w -> w.length >= 4 && (w.startsWith(t.take(5)) || t.startsWith(w.take(5))) } -> score += 1.0
                }
            }
            if (dayQuestion && (s.kind == CacheKinds.TODAY || s.kind == CacheKinds.TASKS)) score += 2.5
            if (score <= 0.0) null else s.copy(score = score)
        }
        return scored.sortedWith(compareByDescending<CacheSnippet> { it.score }.thenByDescending { it.cachedAt })
            .take(request.limit.coerceIn(1, 50))
    }

    /** Meaningful words of a question (stop words of it/en/fr removed). */
    fun terms(text: String): List<String> = words(text).filter { it.length >= 2 && it !in STOP }.distinct()

    fun words(text: String): Set<String> =
        fold(text).split(Regex("[^a-z0-9]+")).filter { it.isNotEmpty() }.toSet()

    /** Lower case without accents (è → e), so that "perche" finds "perché". */
    fun fold(text: String): String = buildString(text.length) {
        for (c in text.lowercase()) append(ACCENTS[c] ?: c)
    }

    private val ACCENTS: Map<Char, Char> = buildMap {
        "àáâäãå".forEach { put(it, 'a') }
        "èéêë".forEach { put(it, 'e') }
        "ìíîï".forEach { put(it, 'i') }
        "òóôöõ".forEach { put(it, 'o') }
        "ùúûü".forEach { put(it, 'u') }
        put('ç', 'c'); put('ñ', 'n')
    }

    private val DAY_WORDS = setOf(
        "oggi", "domani", "stasera", "stamattina", "agenda", "impegni", "appuntamenti", "scadenze",
        "today", "tomorrow", "tonight", "schedule", "agenda", "appointments",
        "aujourd", "demain", "soir",
    )

    private val STOP = setOf(
        // it
        "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "di", "da", "in", "con", "su", "per", "tra", "fra",
        "del", "della", "dei", "delle", "al", "alla", "ai", "alle", "nel", "nella", "che", "chi", "cosa", "come",
        "quando", "dove", "quale", "quali", "quanto", "mi", "ti", "si", "ci", "vi", "ne", "e", "ed", "o", "ma",
        "non", "ho", "hai", "ha", "abbiamo", "sono", "sei", "e", "era", "mio", "mia", "miei", "mie", "tuo", "tua",
        "sai", "dimmi", "puoi", "c", "l", "d", "qual",
        // en
        "the", "a", "an", "of", "to", "in", "on", "at", "for", "with", "and", "or", "is", "are", "was", "do", "does",
        "what", "who", "when", "where", "which", "how", "my", "me", "i", "you", "your", "it", "this", "that", "have", "has",
        // fr
        "le", "les", "des", "du", "de", "et", "ou", "est", "sont", "que", "qui", "quoi", "quand", "ou", "mon", "ma", "mes",
        "je", "tu", "il", "elle", "nous", "vous", "un", "une", "au", "aux", "pour", "avec", "sur", "dans",
    )
}
