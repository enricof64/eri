// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.localbrain

/**
 * The prompt of an offline turn for a small on-device model (Gemma E2B: short
 * context, slow prefill on CPU). Three parts, each with a budget:
 * - a short system prompt (given by the app, localised) saying that the
 *   assistant is offline, has no tools and must cite the cache;
 * - the best brain-cache snippets, at most [snippetTokens];
 * - the last turns of the conversation, at most [historyTokens], newest first
 *   kept, then the question.
 * Token counts are estimated (≈ 3.5 characters per token for it/en/fr text):
 * an over-estimate on purpose, the real tokenizer is on the other side.
 */
class OfflinePrompt(
    private val snippetTokens: Int = 1_500,
    private val historyTokens: Int = 1_000,
    private val maxSnippetChars: Int = 600,
) {
    data class Built(
        val request: LocalGenerateRequest,
        /** The snippets that made it into the prompt (to cite them). */
        val used: List<CacheSnippet>,
        val estimatedTokens: Int,
    )

    /**
     * @param system localised system prompt
     * @param cacheHeader localised header of the snippet block, e.g. "From the phone's cache:"
     * @param history earlier messages of the conversation, oldest first (role `user`/`assistant`)
     * @param date formats a snippet's `cached_at` for the model ("7 Oct 14:02")
     */
    fun build(
        system: String,
        cacheHeader: String,
        history: List<LocalChatMessage>,
        question: String,
        snippets: List<CacheSnippet>,
        date: (Long) -> String,
        maxTokens: Int = 512,
    ): Built {
        val used = ArrayList<CacheSnippet>()
        val block = StringBuilder()
        var spent = 0
        for (s in snippets) {
            val line = "- [${s.kind} · ${date(s.cachedAt)}] ${s.title}: ${s.text.take(maxSnippetChars)}".replace('\n', ' ')
            val cost = estimateTokens(line) + 1
            if (spent + cost > snippetTokens) continue   // a shorter one further down may still fit
            block.append(line).append('\n')
            spent += cost
            used += s
        }
        val sys = if (used.isEmpty()) system else "$system\n\n$cacheHeader\n$block".trimEnd()

        val kept = ArrayList<LocalChatMessage>()
        var histSpent = 0
        for (m in history.asReversed()) {
            if (m.text.isBlank()) continue
            val cost = estimateTokens(m.text) + 4
            if (histSpent + cost > historyTokens) break
            kept += m
            histSpent += cost
        }
        kept.reverse()
        // The model wants user/assistant alternating and starting with the user.
        while (kept.isNotEmpty() && kept.first().role != "user") kept.removeAt(0)

        val messages = buildList {
            add(LocalChatMessage("system", sys))
            addAll(kept)
            add(LocalChatMessage("user", question))
        }
        val total = messages.sumOf { estimateTokens(it.text) + 4 }
        return Built(LocalGenerateRequest(messages, maxTokens = maxTokens), used, total)
    }

    companion object {
        fun estimateTokens(text: String): Int = (text.length * 2 + 6) / 7

        /** Kinds the snippets of an answer came from, in order of first use. */
        fun kindsOf(used: List<CacheSnippet>): List<String> = used.map { it.kind }.distinct()

        /** The oldest refresh among the cited snippets: "from the cache of <that date>" is never too optimistic. */
        fun oldest(used: List<CacheSnippet>): Long? = used.map { it.cachedAt }.filter { it > 0 }.minOrNull()
    }
}
