// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.AiChipVisualState
import io.github.enricof64.eri.messaggi.ui.MessageAiState
import io.github.enricof64.eri.messaggi.ui.aiChipStateFor
import io.github.enricof64.eri.messaggi.ui.MIN_SUMMARY_TRANSCRIPT_WORDS
import io.github.enricof64.eri.messaggi.ui.VoiceSummaryAvailability
import io.github.enricof64.eri.messaggi.ui.voiceSummaryAvailability
import io.github.enricof64.eri.messaggi.ui.voiceTimeLabel
import io.github.enricof64.eri.messaggi.ui.AiFailure
import io.github.enricof64.eri.messaggi.ui.aiFailureText
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * Roadmap item 5 (on-demand transcription + summary) pure logic: the long-voice-note threshold
 * ([isLongVoiceNote]/[shouldOfferVoiceSummary] — see their own doc for the 30s choice within the
 * task's given 30-45s range, and the no-duration-metadata transcript-length fallback) and the
 * chip visual-state mapping ([aiChipStateFor]).
 */
class MessageAiTest {
    private val longText = "word ".repeat(MIN_SUMMARY_TRANSCRIPT_WORDS)

    // SPEC §411: «Riassumi» is never hidden; with no transcript yet it is enabled (the tap transcribes first).
    @Test fun noTranscriptYetStillEnabled() {
        assertEquals(VoiceSummaryAvailability.ENABLED, voiceSummaryAvailability(null))
        assertEquals(VoiceSummaryAvailability.ENABLED, voiceSummaryAvailability("   "))
    }

    @Test fun transcriptThresholdIsInWords() {
        assertEquals(VoiceSummaryAvailability.ENABLED, voiceSummaryAvailability(longText))
        assertEquals(VoiceSummaryAvailability.DISABLED_TOO_SHORT, voiceSummaryAvailability("word ".repeat(MIN_SUMMARY_TRANSCRIPT_WORDS - 1)))
        assertEquals(VoiceSummaryAvailability.DISABLED_TOO_SHORT, voiceSummaryAvailability("ok"))
    }

    @Test fun anExistingSummaryKeepsItEnabled() {
        assertEquals(VoiceSummaryAvailability.ENABLED, voiceSummaryAvailability("ok", summary = "A summary."))
    }

    @Test fun timeLabelShowsElapsedAndTotal() {
        assertEquals("0:05 / 0:45", voiceTimeLabel(5_000L, 45_000L))
        assertEquals("0:05", voiceTimeLabel(5_000L, 0L))
    }

    @Test fun aRunningActionKeepsTheTranscriptAndShowsLoadingOnBothChips() {
        val busy = MessageAiState.Done(transcript = "synthetic transcript", busy = true)
        assertEquals(AiChipVisualState.LOADING, aiChipStateFor(busy, forTranscript = true))
        assertEquals(AiChipVisualState.LOADING, aiChipStateFor(busy, forTranscript = false))
    }

    @Test fun aFailedSummaryKeepsTheTranscriptAndMarksOnlyTheSummaryChip() {
        val failed = MessageAiState.Done(transcript = "synthetic transcript", failure = AiFailure("error", forTranscript = false))
        assertEquals(AiChipVisualState.DONE, aiChipStateFor(failed, forTranscript = true))
        assertEquals(AiChipVisualState.FAILED, aiChipStateFor(failed, forTranscript = false))
    }

    @Test fun chipStateIdleWhenNothingInFlightOrDone() {
        assertEquals(AiChipVisualState.IDLE, aiChipStateFor(MessageAiState.Idle, forTranscript = true))
        assertEquals(AiChipVisualState.IDLE, aiChipStateFor(MessageAiState.Idle, forTranscript = false))
    }

    @Test fun chipStateLoadingAppliesToBothChipsAtOnce() {
        // Deliberate simplification (see [aiChipStateFor]'s own doc): there is only ever one
        // in-flight job per message, so both the transcribe and summarize chip read as loading.
        assertEquals(AiChipVisualState.LOADING, aiChipStateFor(MessageAiState.Loading, forTranscript = true))
        assertEquals(AiChipVisualState.LOADING, aiChipStateFor(MessageAiState.Loading, forTranscript = false))
    }

    @Test fun chipStateDoneOnlyForTheActionThatActuallyProducedAResult() {
        val transcribedOnly = MessageAiState.Done(transcript = "ciao", summary = null)
        assertEquals(AiChipVisualState.DONE, aiChipStateFor(transcribedOnly, forTranscript = true))
        // No summary yet — the Riassumi chip must still read as idle/tappable, not falsely done.
        assertEquals(AiChipVisualState.IDLE, aiChipStateFor(transcribedOnly, forTranscript = false))

        val both = MessageAiState.Done(transcript = "ciao", summary = "Riassunto.")
        assertEquals(AiChipVisualState.DONE, aiChipStateFor(both, forTranscript = true))
        assertEquals(AiChipVisualState.DONE, aiChipStateFor(both, forTranscript = false))
    }

    @Test fun chipStateFailedForEitherAction() {
        val failed = MessageAiState.Failed("stt.unreachable")
        assertEquals(AiChipVisualState.FAILED, aiChipStateFor(failed, forTranscript = true))
        assertEquals(AiChipVisualState.FAILED, aiChipStateFor(failed, forTranscript = false))
    }

    @Test fun failureTextIsOnItsOwnLineAndNullWhenNothingFailed() {
        assertEquals(null, aiFailureText(MessageAiState.Idle, "failed", "needs profile"))
        assertEquals("failed", aiFailureText(MessageAiState.Failed("error"), "failed", "needs profile"))
        assertEquals("needs profile", aiFailureText(MessageAiState.Failed("no_token"), "failed", "needs profile"))
        assertEquals("failed", aiFailureText(MessageAiState.Done("t", failure = AiFailure("error", false)), "failed", "needs profile"))
    }
}
