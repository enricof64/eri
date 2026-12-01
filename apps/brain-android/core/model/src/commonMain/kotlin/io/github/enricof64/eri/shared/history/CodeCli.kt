// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull

/** One line of a mirrored terminal transcript, ready to draw (SPEC §495). */
sealed interface CliBlock {
    val seq: Int
    data class Message(override val seq: Int, val user: Boolean, val text: String) : CliBlock
    data class ToolCall(override val seq: Int, val tool: String, val args: String) : CliBlock
    data class ToolResult(override val seq: Int, val tool: String, val ok: Boolean, val text: String) : CliBlock
    data class Model(override val seq: Int, val model: String) : CliBlock
    /** An event kind this app does not know (a newer CLI): a neutral row, never dropped silently, never a crash. */
    data class Other(override val seq: Int, val kind: String) : CliBlock
}

/** The pure rules of the `eri` CLI's mirrored sessions (SPEC §253, §495); the same code on Android and iOS. */
object CodeCli {
    const val ORIGIN = "cli"
    const val ID_PREFIX = "cli-"

    /** Events per page of `GET /v1/code/cli/sessions/{id}/events?after=&limit=` (the server allows up to 500). */
    const val PAGE_LIMIT = 200

    /** The longest tool-call arguments / result text kept in a row (the web keeps 2000 for the arguments). */
    const val MAX_TEXT = 2000

    /** The label of a row: «ERI CLI · machine», or without the machine when the server did not say. */
    fun machineOf(s: CodeSession): String? = s.machine?.trim()?.takeIf { it.isNotEmpty() }

    /** The events [more] added to [have]: by `seq`, ascending, a repeated seq keeps the latest copy (a page re-read after a reconnect). */
    fun merge(have: List<CodeCliEvent>, more: List<CodeCliEvent>): List<CodeCliEvent> =
        (have.associateBy { it.seq } + more.associateBy { it.seq }).values.sortedBy { it.seq }

    /** Where the next page starts: the highest seq seen, or -1 (the server's «from the start»). */
    fun cursor(events: List<CodeCliEvent>): Int = events.maxOfOrNull { it.seq } ?: -1

    /** A page that is full may have more behind it. */
    fun hasMore(page: List<CodeCliEvent>, limit: Int = PAGE_LIMIT): Boolean = page.size >= limit

    /** The transcript as rows, one per event, in `seq` order. */
    fun blocks(events: List<CodeCliEvent>): List<CliBlock> = events.sortedBy { it.seq }.map(::block)

    fun block(e: CodeCliEvent): CliBlock {
        val b = e.body
        return when (e.kind) {
            "message" -> CliBlock.Message(e.seq, user = str(b, "role") == "user", text = str(b, "text").orEmpty())
            "tool_call" -> CliBlock.ToolCall(e.seq, str(b, "tool").orEmpty(), (b["args"]?.toString() ?: "").take(MAX_TEXT))
            "tool_result" -> CliBlock.ToolResult(
                e.seq, str(b, "tool").orEmpty(), ok = (b["ok"] as? JsonPrimitive)?.booleanOrNull != false, text = str(b, "text").orEmpty().take(MAX_TEXT),
            )
            "model" -> CliBlock.Model(e.seq, str(b, "model").orEmpty())
            else -> CliBlock.Other(e.seq, e.kind)
        }
    }

    private fun str(o: JsonObject, key: String): String? = (o[key] as? JsonPrimitive)?.contentOrNull
}
