// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.code

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull

/**
 * What the agent is doing right now (SPEC §90): the `activity` event of the
 * Code stream. Ephemeral on the server; here only the latest one is kept.
 * [receivedAt] is the phone's clock when it arrived: the time in the phase
 * is [elapsedMs] + the time since then (no server/phone clock comparison).
 */
data class CodeActivity(
    val phase: String,
    val elapsedMs: Long = 0,
    val receivedAt: Long = 0,
    val tool: String? = null,
    val args: String? = null,
    val position: Int? = null,
    val length: Int? = null,
    val ahead: List<CodeAhead> = emptyList(),
    val attempt: Int? = null,
    val maxAttempts: Int? = null,
    val delayMs: Long? = null,
    val error: String? = null,
    val llm: CodeLlm? = null,
) {
    /** Milliseconds in this phase at [now] (the phone's clock). */
    fun elapsedAt(now: Long): Long = elapsedMs + (now - receivedAt).coerceAtLeast(0)

    /** The model is working on this session's call (the orb thinks or speaks). */
    val modelWorking: Boolean get() = phase in MODEL_WORKING

    companion object {
        const val QUEUED = "queued"
        const val STARTING = "starting"
        const val REQUESTING = "requesting"
        const val WAITING_TURN = "waiting_turn"
        const val LOADING_MODEL = "loading_model"
        const val MODEL_BUSY = "model_busy"
        const val PREFILL = "prefill"
        const val THINKING = "thinking"
        const val GENERATING = "generating"
        const val PROCESSING = "processing"
        const val TOOL = "tool"
        const val WAITING_APPROVAL = "waiting_approval"
        const val RETRYING = "retrying"
        const val MODEL_ERROR = "model_error"
        const val COMPACTING = "compacting"
        const val IDLE = "idle"
        private val MODEL_WORKING = setOf(PREFILL, THINKING, GENERATING, PROCESSING, COMPACTING, LOADING_MODEL)

        /** The event → state; null for `idle` (nothing to show) or a malformed event. */
        fun parse(ev: JsonObject, now: Long): CodeActivity? {
            val phase = ev.str("phase")?.takeIf { it.isNotBlank() } ?: return null
            if (phase == IDLE) return null
            val ahead = (ev["ahead"] as? JsonArray)?.mapNotNull { a ->
                (a as? JsonObject)?.let { CodeAhead(it.bool("own") == true, it.str("state") ?: "running", it.str("title")) }
            } ?: emptyList()
            return CodeActivity(
                phase = phase, elapsedMs = ev.long("elapsed_ms") ?: 0, receivedAt = now,
                tool = ev.str("tool"), args = ev.str("args"),
                position = ev.int("position"), length = ev.int("length"), ahead = ahead,
                attempt = ev.int("attempt"), maxAttempts = ev.int("max"), delayMs = ev.long("delay_ms"),
                error = ev.str("error")?.takeIf { it.isNotBlank() },
                llm = (ev["llm"] as? JsonObject)?.let(CodeLlm::parse),
            )
        }
    }
}

/** A session ahead in the GPU queue; another person's has no title. */
data class CodeAhead(val own: Boolean, val state: String, val title: String?)

/** The model call as the egress proxy sees it (SPEC §90.2). */
data class CodeLlm(
    val model: String? = null,
    val upstream: String? = null,
    val tokens: Int = 0,
    val thinkTokens: Int = 0,
    val tps: Double? = null,
    val ttftMs: Long? = null,
    val prefillDone: Long? = null,
    val prefillTotal: Long? = null,
    val prefillRate: Long? = null,
    val prefillEstimated: Boolean = false,
    val slotsBusy: Int? = null,
    val slotsTotal: Int? = null,
    val interactive: Int? = null,
    val loading: String? = null,
    val errorStatus: Int? = null,
    val calls: Int? = null,
    val last: CodeLlmCall? = null,
    /** SPEC §195: what a long reasoning is working on — the newest few one-line headlines. */
    val lines: List<String> = emptyList(),
) {
    companion object {
        fun parse(o: JsonObject): CodeLlm {
            val pf = o["prefill"] as? JsonObject
            val sl = o["slots"] as? JsonObject
            val err = o["error"] as? JsonObject
            return CodeLlm(
                model = o.str("model"), upstream = o.str("upstream"),
                tokens = o.int("tokens") ?: 0, thinkTokens = o.int("think_tokens") ?: 0,
                tps = o.double("tps"), ttftMs = o.long("ttft_ms"),
                prefillDone = pf?.long("done"), prefillTotal = pf?.long("total"), prefillRate = pf?.long("rate"),
                prefillEstimated = pf?.bool("estimated") == true,
                slotsBusy = sl?.int("busy"), slotsTotal = sl?.int("total"),
                interactive = o.int("interactive"), loading = o.str("loading"),
                errorStatus = err?.int("status"), calls = o.int("calls"),
                lines = (o["lines"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull?.takeIf { s -> s.isNotBlank() } }
                    .orEmpty().takeLast(4),
                last = (o["last"] as? JsonObject)?.let { l ->
                    CodeLlmCall(l.long("prompt"), l.long("cached"), l.long("completion"), l.long("ttft_ms"),
                        l.long("gen_ms"), l.double("tps"), l.long("total_ms"), l.long("wait_ms"))
                },
            )
        }
    }
}

/** The previous model call: tokens read (of which cached) and written, timings. */
data class CodeLlmCall(
    val prompt: Long? = null,
    val cached: Long? = null,
    val completion: Long? = null,
    val ttftMs: Long? = null,
    val genMs: Long? = null,
    val tps: Double? = null,
    val totalMs: Long? = null,
    val waitMs: Long? = null,
)

/** Compact numbers for the terminal-style lines (pure, unit-tested). */
object ActivityFmt {
    /** 950 → «950», 1234 → «1.2k», 15098 → «15k», 1_200_000 → «1.2M». */
    fun tokens(n: Long): String = when {
        n < 1000 -> n.toString()
        n < 10_000 -> trim1(n / 1000.0) + "k"
        n < 1_000_000 -> (n / 1000).toString() + "k"
        else -> trim1(n / 1_000_000.0) + "M"
    }

    /** 0.4 s → «0.4 s», 12 s → «12 s», 75 s → «1:15», 3700 s → «1:01:40». */
    fun duration(ms: Long): String {
        val s = (ms.coerceAtLeast(0) / 1000)
        return when {
            ms < 10_000 -> trim1(ms / 1000.0) + " s"
            s < 60 -> "$s s"
            s < 3600 -> "${s / 60}:${(s % 60).toString().padStart(2, '0')}"
            else -> "${s / 3600}:${((s / 60) % 60).toString().padStart(2, '0')}:${(s % 60).toString().padStart(2, '0')}"
        }
    }

    /** Tokens per second, one decimal under 10. */
    fun rate(tps: Double): String = (if (tps < 10) trim1(tps) else tps.toLong().toString()) + " tok/s"

    private fun trim1(v: Double): String {
        val r = kotlin.math.floor(v * 10 + 0.5) / 10.0
        return if (r == kotlin.math.floor(r)) r.toLong().toString() else r.toString()
    }
}

private fun JsonObject.prim(k: String): JsonPrimitive? = this[k] as? JsonPrimitive
private fun JsonObject.str(k: String): String? = prim(k)?.contentOrNull
private fun JsonObject.int(k: String): Int? = prim(k)?.contentOrNull?.toDoubleOrNull()?.toInt()
private fun JsonObject.long(k: String): Long? = prim(k)?.contentOrNull?.toDoubleOrNull()?.toLong()
private fun JsonObject.double(k: String): Double? = prim(k)?.contentOrNull?.toDoubleOrNull()
private fun JsonObject.bool(k: String): Boolean? = prim(k)?.booleanOrNull
