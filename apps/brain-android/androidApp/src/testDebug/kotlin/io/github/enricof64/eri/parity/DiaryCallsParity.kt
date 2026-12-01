// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import android.app.Application
import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.CallAmount
import io.github.enricof64.eri.shared.model.CallCommitment
import io.github.enricof64.eri.shared.model.CallDate
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.shared.model.CallSaved
import io.github.enricof64.eri.shared.model.CallSummary
import io.github.enricof64.eri.shared.model.CallTaskProposal
import io.github.enricof64.eri.shared.model.JournalAnalysis
import io.github.enricof64.eri.shared.model.JournalAudioResult
import io.github.enricof64.eri.shared.model.JournalDay
import io.github.enricof64.eri.shared.model.JournalLine
import io.github.enricof64.eri.ui.sections.CallsViewModel
import io.github.enricof64.eri.ui.sections.JournalViewModel
import java.time.LocalDate

/**
 * Diario and Chiamate of Altro (SPEC 604) on invented data. [rememberDiaryCallsPreview] gives the action that puts the sample state of
 * one shot into the section's view model (the test repeats it until the shot is taken). Android's view models keep these names and
 * `preview` signatures, so this file is the same before and after the sections move.
 */
@Composable
fun rememberDiaryCallsPreview(shot: String?): (() -> Unit)? {
    if (shot == null) return null
    val ctx = LocalContext.current
    val app = ctx.container
    return when (shot) {
        "journal", "journal-voice" -> { val vm = viewModel(key = "journal-") { JournalViewModel(app, null) }; { DiaryCallsFx.journal(vm, shot == "journal-voice") } }
        "calls", "call-detail", "call-failed" -> { val vm = viewModel { CallsViewModel(app, ctx.applicationContext as Application) }; { DiaryCallsFx.calls(vm, shot) } }
        else -> null
    }
}

private object DiaryCallsFx {
    private val today = LocalDate.now()
    private fun d(plus: Long) = today.plusDays(plus).toString()

    fun journal(vm: JournalViewModel, voice: Boolean) {
        val days = listOf(
            JournalDay(d(0), listOf(
                JournalLine("j1", "Walked by the lake, then dinner with friends. Talked about the roof plans.", "voice", listOf("audio-diary"), "A long walk and a quiet dinner.", "calm"),
                JournalLine("j2", "Water the plants, call the dentist.", "brain-android", emptyList(), null, null),
                JournalLine("j4", "Sent the drawings to Alex.", "claude", emptyList(), null, "focused"),
            )),
            JournalDay(d(-1), listOf(
                JournalLine("j3", "Rain all day. Read a book and cooked soup.", "brain-assist", emptyList(), "A rainy day spent reading.", "relaxed"),
            )),
            JournalDay(d(-4), listOf(JournalLine("j5", "Market in the morning.", null, emptyList(), null, null))),
        )
        val result = if (voice) JournalAudioResult(
            date = d(0), userId = "sample",
            transcript = "Today I walked by the lake with Sam, we talked about the garden party and I should send the drawings to Alex.",
            analysis = JournalAnalysis(summary = "A walk by the lake.", mood = "calm"), factsStored = 2,
        ) else null
        vm.preview(days, result)
    }

    private val inCall = CallSummary(
        summary = "Alex confirmed the visit on Thursday and asked for the drawings of the roof before then.",
        topics = listOf("roof", "visit", "drawings"),
        commitments = listOf(CallCommitment("Alex", "Bring the quote", d(2)), CallCommitment(null, "Send the drawings")),
        dates = listOf(CallDate(d(2), "Visit at the house")),
        amounts = listOf(CallAmount("1.200 EUR", "Quote for the tiles")),
        followUps = listOf("Check the guarantee"),
        tasks = listOf(CallTaskProposal("Send the drawings to Alex", d(1)), CallTaskProposal("Check the guarantee")),
    )

    private fun records() = listOf(
        CallRecord("c1", direction = "in", number = "+39 000 000 0001", e164 = "+390000000001", startedAt = "${d(0)}T09:12:00", status = "done", contactName = "Alex Rivera", contactId = "7", summary = inCall, durationS = 312.0),
        CallRecord("c2", direction = "out", number = "+39 000 000 0002", e164 = "+390000000002", startedAt = "${d(-1)}T18:40:00", status = "done", contactName = "Sam Doe", summary = CallSummary(summary = "Friday is fine, bring the board games."), durationS = 45.0),
        CallRecord("c3", direction = "in", number = "+39 000 000 0003", e164 = "+390000000003", startedAt = "${d(-2)}T11:05:00", status = "processing"),
        CallRecord("c4", direction = "in", number = "+39 000 000 0004", e164 = "+390000000004", startedAt = "${d(-3)}T15:30:00", status = "failed", error = "Transcription timed out", durationS = 1500.0),
        CallRecord("c5", direction = "out", number = "+39 000 000 0005", e164 = "+390000000005", startedAt = "${d(-9)}T08:00:00", status = "empty"),
    )

    fun calls(vm: CallsViewModel, shot: String) {
        val list = records()
        when (shot) {
            "calls" -> vm.preview(list)
            "call-failed" -> vm.preview(list, list[3])
            else -> vm.preview(
                list,
                list[0].copy(
                    transcript = "Hello Alex, it is me. I was calling about the visit on Thursday and the quote for the tiles. " + "Yes, bring the drawings, I will send the quote. ".repeat(6),
                    saved = CallSaved(monicaActivity = true, journal = true),
                    audioDeleted = true,
                ),
                createdTasks = setOf("c1/Send the drawings to Alex"),
            )
        }
    }
}
