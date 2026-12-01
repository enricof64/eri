// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull

/** One row of a progress list (SPEC §312.5b). */
data class ProgressItem(
    val id: String, val label: String, val sublabel: String, val detail: String,
    /** One of [ProgressLists.STATUSES]; an unknown value is `queued`. */
    val status: String,
    /** 0..1, or null. */
    val progress: Double?,
)

data class ProgressList(val title: String, val summary: String, val items: List<ProgressItem>)

/** The animation preference `animations` (SPEC §312.5b): the person's choice, the OS's reduce-motion always wins. */
enum class AnimationMode {
    PLAYFUL, CALM, OFF;

    companion object {
        /** A stored value (`playful` | `calm` | `off`); anything else (or null, an older server) = playful. */
        fun of(pref: String?): AnimationMode = when (pref) { "calm" -> CALM; "off" -> OFF; else -> PLAYFUL }

        /** `prefers-reduced-motion` (or the OS equivalent) forces [OFF]. */
        fun effective(pref: String?, reducedMotion: Boolean): AnimationMode = if (reducedMotion) OFF else of(pref)
    }
}

/** What a row's state shows: the percentage while downloading, else the status word. */
sealed interface ProgressState {
    data class Percent(val pct: Int) : ProgressState
    data class Word(val status: String) : ProgressState
}

data class ProgressFooter(val done: Int, val total: Int, val review: Int, val finished: Boolean)

/** The live `progress_list` card (SPEC §312.5b): a 1:1 port of the web's `progress.js`, vectors of `progress.test.mjs`. */
object ProgressLists {
    val STATUSES = listOf("queued", "searching", "found", "not_found", "downloading", "importing", "done", "failed", "skipped", "needs_action")
    val ACTIVE = setOf("searching", "downloading", "importing")
    /** Attention rows come first, in this order. */
    val ATTENTION = listOf("failed", "needs_action", "not_found")
    const val COLLAPSE_AFTER = 8

    private fun str(e: JsonElement?): String? = (e as? JsonPrimitive)?.takeIf { it.isString || it.contentOrNull != null }?.contentOrNull

    /** A sanitized list, or null when [d] is not a progress list. */
    fun clean(d: JsonElement?): ProgressList? {
        val o = d as? JsonObject ?: return null
        if (str(o["type"]) != "progress_list") return null
        val arr = o["items"] as? JsonArray ?: return null
        val seen = HashSet<String>()
        val items = ArrayList<ProgressItem>()
        arr.take(200).forEachIndexed { i, el ->
            val it = el as? JsonObject ?: return@forEachIndexed
            val id = (str(it["id"]) ?: i.toString()).take(64).ifEmpty { i.toString() }
            if (!seen.add(id)) return@forEachIndexed
            val pr = (it["progress"] as? JsonPrimitive)?.takeIf { p -> !p.isString }?.doubleOrNull
            val status = str(it["status"])?.takeIf { s -> s in STATUSES } ?: "queued"
            items += ProgressItem(
                id, (str(it["label"]) ?: "").take(120), (str(it["sublabel"]) ?: "").take(120), (str(it["detail"]) ?: "").take(300),
                status, pr?.coerceIn(0.0, 1.0),
            )
        }
        return ProgressList((str(o["title"]) ?: "").take(120), (str(o["summary"]) ?: "").take(300), items)
    }

    /** The chips, zero counts hidden, in the contract's order: done, progress (searching+downloading+importing+found), queued, not_found, needs_action, failed, skipped. */
    fun counters(items: List<ProgressItem>): List<Pair<String, Int>> {
        val c = items.groupingBy { it.status }.eachCount()
        fun n(s: String) = c[s] ?: 0
        val prog = n("searching") + n("downloading") + n("importing") + n("found")
        return listOf("done" to n("done"), "progress" to prog, "queued" to n("queued"), "not_found" to n("not_found"),
            "needs_action" to n("needs_action"), "failed" to n("failed"), "skipped" to n("skipped")).filter { it.second > 0 }
    }

    /** No item is queued or active any more. */
    fun finished(items: List<ProgressItem>): Boolean =
        items.isNotEmpty() && items.all { it.status !in ACTIVE && it.status != "queued" && it.status != "found" }

    fun footer(items: List<ProgressItem>): ProgressFooter = ProgressFooter(
        items.count { it.status == "done" }, items.size, items.count { it.status in ATTENTION }, finished(items))

    /** Attention rows first (failed, needs_action, not_found), then the tool's own order. */
    fun ordered(items: List<ProgressItem>): List<ProgressItem> =
        items.withIndex().sortedWith(compareBy({ ATTENTION.indexOf(it.value.status).let { r -> if (r < 0) ATTENTION.size else r } }, { it.index })).map { it.value }

    /** All rows when expanded or short; else the first [COLLAPSE_AFTER] (attention rows are always inside them). */
    fun visible(items: List<ProgressItem>, expanded: Boolean): List<ProgressItem> {
        val list = ordered(items)
        return if (expanded || list.size <= COLLAPSE_AFTER) list else list.take(COLLAPSE_AFTER)
    }

    /** Ids whose status changed since [prev] (`id -> status`): their settled animation plays ONCE. A first render (reload, history) is static. */
    fun changed(prev: Map<String, String>?, items: List<ProgressItem>): Set<String> {
        if (prev.isNullOrEmpty()) return emptySet()
        return items.filter { prev[it.id] != it.status }.map { it.id }.toSet()
    }

    fun snapshot(items: List<ProgressItem>): Map<String, String> = items.associate { it.id to it.status }

    fun stateOf(it: ProgressItem): ProgressState =
        if (it.status == "downloading" && it.progress != null) ProgressState.Percent(kotlin.math.round(it.progress * 100).toInt()) else ProgressState.Word(it.status)

    /** The key of the polite live region: changes when the counters change, never per tick. */
    fun liveKey(items: List<ProgressItem>): String = counters(items).joinToString("|") { "${it.first}:${it.second}" }
}
