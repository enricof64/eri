package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.AiChipVisualState
import io.github.enricof64.eri.messaggi.ui.MessageAiState
import io.github.enricof64.eri.messaggi.ui.aiChipStateFor
import io.github.enricof64.eri.messaggi.ui.isLongVoiceNote
import io.github.enricof64.eri.messaggi.ui.shouldOfferVoiceSummary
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

    @Test fun shortVoiceNoteWithNoDurationAndNoTranscriptNeverOffersSummary() {
        assertFalse(shouldOfferVoiceSummary(null, null))
        assertFalse(shouldOfferVoiceSummary(5_000L, null))
    }

    @Test fun longEnoughDurationOffersSummaryEvenWithoutATranscriptYet() {
        assertTrue(shouldOfferVoiceSummary(45_000L, null))
    }

    @Test fun noDurationMetadataFallsBackToTranscriptLength() {
        // Below the shared 280-char threshold ([ERI_CARD_LONG_MESSAGE_CHARS]) — no duration AND
        // a short transcript means genuinely not long.
        assertFalse(shouldOfferVoiceSummary(null, "breve"))
        assertTrue(shouldOfferVoiceSummary(null, "x".repeat(280)))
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
}
