// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.parity

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.GroupUi
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.chatui.approval.ApprovalStrings
import io.github.enricof64.eri.chatui.approval.GroupActions
import io.github.enricof64.eri.chatui.approval.GroupedApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalGroup
import io.github.enricof64.eri.shared.model.ApprovalGroups
import io.github.enricof64.eri.shared.model.GroupSelection

/** The grouped approval card on the shared fixture data (SPEC §312). */
object ApprovalFx {
    @Composable
    fun group(lang: String, open: Boolean) {
        val cards = FixtureChatBackend.FIXTURE_APPROVAL_CARDS
        val sel = ApprovalGroups.sync(GroupSelection(), cards)
        Box(Modifier.fillMaxSize().padding(16.dp)) {
            GroupedApprovalCard(
                ApprovalGroup(cards.first().groupId!!, cards.first().groupTitle.orEmpty(), cards),
                GroupUi(selection = sel), ApprovalStrings.forLanguage(lang),
                GroupActions({}, {}, { _ -> }, {}, {}), startOpen = open,
            )
        }
    }

    private fun ev(json: String) = io.github.enricof64.eri.shared.model.BrainJson.parseToJsonElement(json) as kotlinx.serialization.json.JsonObject
    private fun row(json: String, i: Int) = io.github.enricof64.eri.shared.model.ApprovalOutcomes.row(ev(json), "r$i")

    /** SPEC §312.4: one compact outcome row (expanded: the readable fields) or a batch («3 done, 1 failed…»). */
    @Composable
    fun outcome(lang: String, batch: Boolean) {
        val rows = if (!batch) listOf(row("""{"status":"executed","title":"Request book","summary":"queued","display":{"summary":"Search started on the indexers","status":"requested","fields":[{"label":"Title","value":"Harbor Lights"},{"label":"Author","value":"Example Author"}]},"result":"{\"esito\":\"richiesto\"}"}""", 0))
        else listOf(
            row("""{"status":"executed","title":"Request book: Harbor Lights","display":{"summary":"Search started","status":"requested","fields":[]}}""", 1),
            row("""{"status":"executed","title":"Request book: Salt and Iron","display":{"summary":"Added to the library","status":"done","fields":[]}}""", 2),
            row("""{"status":"failed","title":"Request book: Paper Moons","summary":"No indexer answered"}""", 3),
            row("""{"status":"expired","title":"Request book: Night Ferry"}""", 4),
            row("""{"status":"executed","title":"Request book: The Quiet Orchard","summary":"Added to the library"}""", 5),
        )
        Box(Modifier.fillMaxSize().padding(16.dp)) {
            io.github.enricof64.eri.chatui.approval.ApprovalOutcomeView(rows, io.github.enricof64.eri.chatui.approval.OutcomeStrings.forLanguage(lang), startOpen = true)
        }
    }

    /** SPEC §312.5: ONE «Thinking» toggle, ONE «N steps» pill, the interim text inline as markdown. */
    @Composable
    fun timeline(lang: String) {
        val steps = listOf(
            io.github.enricof64.eri.shared.history.ChatStep(id = "r1", kind = "reasoning", status = "ok", ms = 34000.0, text = "Plan: search each book, then request the missing ones."),
            io.github.enricof64.eri.shared.history.ChatStep(id = "t0", kind = "text", text = "Found 14 of 15:\n1. Harbor Lights\n2. Salt and Iron\n3. Paper Moons", phase = "interim", seg = 0),
        ) + (0 until 16).map { io.github.enricof64.eri.shared.history.ChatStep(id = "c$it", kind = "tool", name = "search_book", status = "ok", ms = 100.0) } + listOf(
            io.github.enricof64.eri.shared.history.ChatStep(id = "t1", kind = "text", text = "Retrying the last one.", phase = "interim", seg = 1),
            io.github.enricof64.eri.shared.history.ChatStep(id = "c99", kind = "tool", name = "request_book", status = "ok", ms = 800.0),
        )
        Box(Modifier.fillMaxSize().padding(16.dp)) {
            io.github.enricof64.eri.chat.ui.TurnTimelineBlock(steps, "fx", showThinking = true, totalMs = 130000.0,
                labels = io.github.enricof64.eri.ui.components.ChatMarkdownLabels("Copy", "Copied", "Code"))
        }
    }

    /** SPEC §312.5b: the progress list on invented books: attention rows first, collapse beyond 8, counters, a download bar. */
    @Composable
    fun progress(lang: String, all: Boolean) {
        val items = listOf("Harbor Lights" to "done", "The Quiet Orchard" to "downloading", "Salt and Iron" to "searching", "Paper Moons" to "not_found",
            "Night Ferry" to "importing", "The Lantern Keeper" to "done", "Slow Rivers" to "failed", "Glass Meridian" to "queued", "Winter Ledger" to "found",
            "Copper Tides" to "needs_action", "Small Hours" to "skipped", "Open Water" to "done")
        val json = """{"type":"progress_list","title":"Books","summary":"Library request","items":[${items.mapIndexed { i, (l, s) ->
            """{"id":"b$i","label":"$l","sublabel":"Example Author $i","status":"$s"${if (s == "downloading") ""","progress":0.46""" else ""}${if (s == "failed") ""","detail":"No indexer answered"""" else ""}}""" }.joinToString(",")}]}"""
        Box(Modifier.fillMaxSize().padding(16.dp)) {
            io.github.enricof64.eri.chatui.approval.ProgressDisplayCard(ev(json), "fx-progress", io.github.enricof64.eri.chatui.approval.ProgressStrings.forLanguage(lang))
        }
    }
}
