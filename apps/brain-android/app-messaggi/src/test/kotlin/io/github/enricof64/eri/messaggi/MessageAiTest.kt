package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.AiChipVisualState
import io.github.enricof64.eri.messaggi.ui.MessageAiState
import io.github.enricof64.eri.messaggi.ui.aiChipStateFor
import io.github.enricof64.eri.messaggi.ui.isLongVoiceNote
import io.github.enricof64.eri.messaggi.ui.MIN_SUMMARY_TRANSCRIPT_CHARS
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
    @Test fun thirtySecondsIsTheLine() {
        assertFalse(isLongVoiceNote(29_000L))
        assertTrue(isLongVoiceNote(30_000L))
        assertFalse(isLongVoiceNote(null))
    }

    private val longText = "word ".repeat(MIN_SUMMARY_TRANSCRIPT_CHARS)

    @Test fun shortVoiceNoteWithNoDurationAndNoTranscriptHidesSummary() {
        assertEquals(VoiceSummaryAvailability.HIDDEN, voiceSummaryAvailability(null, null))
        assertEquals(VoiceSummaryAvailability.HIDDEN, voiceSummaryAvailability(5_000L, null))
        assertEquals(VoiceSummaryAvailability.HIDDEN, voiceSummaryAvailability(5_000L, "   "))
    }

    @Test fun longEnoughDurationOffersSummaryEvenWithoutATranscriptYet() {
        assertEquals(VoiceSummaryAvailability.ENABLED, voiceSummaryAvailability(45_000L, null))
    }

    // The reported bug: after «Trascrivi» a short or duration-less note had no «Riassumi» at all.
    @Test fun aTranscriptAlwaysShowsSummaryWhateverTheDuration() {
        assertEquals(VoiceSummaryAvailability.ENABLED, voiceSummaryAvailability(null, longText))
        assertEquals(VoiceSummaryAvailability.ENABLED, voiceSummaryAvailability(4_000L, longText))
        assertEquals(VoiceSummaryAvailability.DISABLED_TOO_SHORT, voiceSummaryAvailability(null, "ciao a tutti"))
        assertEquals(VoiceSummaryAvailability.DISABLED_TOO_SHORT, voiceSummaryAvailability(60_000L, "ok"))
    }

    @Test fun anExistingSummaryKeepsTheChipEnabled() {
        assertEquals(VoiceSummaryAvailability.ENABLED, voiceSummaryAvailability(null, "ok", summary = "A summary."))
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
