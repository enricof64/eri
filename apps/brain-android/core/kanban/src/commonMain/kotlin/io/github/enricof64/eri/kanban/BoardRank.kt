// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.kanban

/**
 * ERI Board contract, pure part (SPEC §778.2): rank between neighbours, planning a move, display order, the delta
 * reducer. The same functions exist in Python (`brain_core/scopes/board.py`) and JS (`js/kanban/model.js`);
 * `shared/board-golden/board.jsonl` is read by all three test suites, so they cannot drift.
 */
class BoardException(message: String) : RuntimeException(message)

object BoardRank {
    /** Base-62 digits in ASCII order: a plain string comparison orders the ranks. */
    const val DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

    /** A rank longer than this triggers a rebalance of its column. */
    const val MAX_LEN = 32

    private fun mid(a: String, b: String?): String {
        if (b != null) {
            var n = 0
            while ((if (n < a.length) a[n] else '0') == (if (n < b.length) b[n] else '\u0000')) n++
            if (n > 0) return b.substring(0, n) + mid(a.substring(minOf(n, a.length)), b.substring(n))
        }
        val da = if (a.isNotEmpty()) DIGITS.indexOf(a[0]) else 0
        val db = if (b != null) DIGITS.indexOf(b[0]) else DIGITS.length
        if (db - da > 1) return DIGITS[(da + db + 1) / 2].toString()
        if (b != null && b.length > 1) return b.substring(0, 1)
        return DIGITS[da].toString() + mid(if (a.isNotEmpty()) a.substring(1) else "", null)
    }

    /** A rank strictly between [lo] and [hi] (null or empty = open end). */
    fun between(lo: String?, hi: String?): String {
        val a = lo ?: ""
        val b = hi?.takeIf { it.isNotEmpty() }
        if (b != null && a >= b) throw BoardException("rank neighbours out of order")
        if (a.endsWith("0") || (b != null && b.endsWith("0"))) throw BoardException("a rank never ends with the zero digit")
        return mid(a, b)
    }

    /** [n] evenly spaced, increasing, fixed-width ranks (digits 1..61: never ends with the zero digit). */
    fun spread(n: Int): List<String> {
        val base = DIGITS.length - 1
        var width = 1
        var cap = base.toLong()
        while (cap <= n) { width++; cap *= base }
        return List(n) { i ->
            var x = i
            val chars = CharArray(width)
            for (k in 0 until width) { chars[width - 1 - k] = DIGITS[1 + x % base]; x /= base }
            chars.concatToString()
        }
    }

    /** Ranked cards by rank, then unranked ones newest-updated first; ties by id. */
    fun displayOrder(cards: List<BoardCard>): List<BoardCard> {
        val ranked = cards.filter { it.rank != null }
            .sortedWith(compareBy<BoardCard> { it.rank }.thenByDescending { it.updated }.thenBy { it.id })
        val unranked = cards.filter { it.rank == null }
            .sortedWith(compareByDescending<BoardCard> { it.updated }.thenBy { it.id })
        return ranked + unranked
    }

    data class Plan(val rank: String, val rewrites: Map<String, String>)

    /**
     * Where [moving] lands in [column] (the target column's cards; [moving] may be in it). [before] / [after] are card ids
     * of that column: «just above [before]» / «just below [after]»; none = the end.
     */
    fun planMove(column: List<BoardCard>, moving: String, before: String? = null, after: String? = null): Plan {
        val others = displayOrder(column).filter { it.id != moving }
        val ids = others.map { it.id }
        for (r in listOf(before, after)) if (r != null && r !in ids) throw BoardException("neighbour not in the target column")
        if (before != null && after != null && ids.indexOf(after) >= ids.indexOf(before)) throw BoardException("after must come before `before`")
        var rewrites = linkedMapOf<String, String>()
        val ranks = others.associate { it.id to it.rank }.toMutableMap()
        if (ranks.values.any { it == null }) {
            val fresh = spread(ids.size + 1)
            ids.forEachIndexed { i, id -> ranks[id] = fresh[i]; rewrites[id] = fresh[i] }
        }
        val i = when {
            before != null -> ids.indexOf(before)
            after != null -> ids.indexOf(after) + 1
            else -> ids.size
        }
        val lo = if (i > 0) ranks[ids[i - 1]] else null
        val hi = if (i < ids.size) ranks[ids[i]] else null
        // two moves racing on the same neighbours can leave equal ranks: rebalance instead of refusing for ever
        var rank = if (lo == null || hi == null || lo < hi) between(lo, hi) else ""
        if (rank.isEmpty() || rank.length > MAX_LEN) {
            val fresh = spread(ids.size + 1)
            val order = ids.take(i) + moving + ids.drop(i)
            val full = order.zip(fresh).toMap().toMutableMap()
            rank = full.remove(moving)!!
            rewrites = LinkedHashMap(full)
        }
        return Plan(rank, rewrites)
    }

    data class Reduced(val cards: Map<String, BoardCard>, val resync: Boolean)

    /**
     * Applies a delta to a client's `{id: card}`. Idempotent and order-safe: a card is replaced only by one whose `updated`
     * is not older. [Board.order], when present, lists every live id: others are dropped, and `resync` is true when it names
     * a card the client does not hold (restored from the trash, say).
     */
    fun reduce(cards: Map<String, BoardCard>, delta: Board): Reduced {
        val out = cards.toMutableMap()
        for (c in delta.cards) {
            val cur = out[c.id]
            if (cur == null || c.updated >= cur.updated) out[c.id] = c
        }
        for (id in delta.removed) out.remove(id)
        var resync = false
        delta.order?.let { order ->
            val keep = order.toSet()
            out.keys.retainAll(keep)
            resync = keep.any { it !in out }
        }
        return Reduced(out, resync)
    }

    /** A drop at [index] of a column WITHOUT the moving card: the card it lands above (null = the end). */
    fun neighbourAt(cards: List<BoardCard>, moving: String, index: Int): String? {
        val others = cards.filter { it.id != moving }
        return others.getOrNull(index.coerceIn(0, others.size))?.id
    }
}
