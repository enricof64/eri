// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.ItemState
import io.github.enricof64.eri.phone.domain.NoteMode
import io.github.enricof64.eri.phone.domain.NoteOutbox
import io.github.enricof64.eri.phone.domain.OutboxItem
import io.github.enricof64.eri.phone.domain.Outcome
import io.github.enricof64.eri.phone.domain.PostCall
import io.github.enricof64.eri.phone.domain.PostCallEvent
import io.github.enricof64.eri.phone.domain.PostCallState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class PostCallNoteTest {
    private fun run(vararg e: PostCallEvent, from: PostCallState = PostCallState()) = e.fold(from) { s, ev -> PostCall.reduce(s, ev) }

    // ── the state machine ───────────────────────────────────────────────────
    @Test fun typedNoteSavesOnlyWithText() {
        assertFalse(PostCall.canSave(PostCallState()))
        val s = run(PostCallEvent.Type("  richiamare domani  "))
        assertTrue(PostCall.canSave(s))
        assertEquals("richiamare domani", PostCall.payload(s)!!.text)
        assertEquals(PostCallState.Closed.SAVED, run(PostCallEvent.Save, from = s).closed)
    }

    @Test fun dictationShowsPartialLiveThenAppendsFinalAndStaysEditable() {
        var s = run(PostCallEvent.DictationStarted)
        assertTrue(s.dictating && s.mode == NoteMode.DICTATE)
        s = run(PostCallEvent.DictationPartial("il preventivo"), from = s)
        assertEquals("il preventivo", s.partial)
        assertEquals("", s.text)                                 // tentative text is never in the field
        assertFalse(PostCall.canSave(s))                         // still dictating: finish first
        s = run(PostCallEvent.DictationText("il preventivo è pronto"), from = s)
        assertEquals("il preventivo è pronto", s.text); assertEquals("", s.partial)
        s = run(PostCallEvent.DictationText("entro lunedì"), PostCallEvent.DictationStopped, from = s)
        assertEquals("il preventivo è pronto entro lunedì", s.text)
        s = run(PostCallEvent.Type(s.text + " (verificare)"), from = s)         // editable before saving
        assertTrue(PostCall.canSave(s))
        assertEquals(NoteMode.DICTATE, PostCall.payload(s)!!.mode)
    }

    @Test fun aPartialAfterStopIsIgnored() {
        val s = run(PostCallEvent.DictationStarted, PostCallEvent.DictationStopped, PostCallEvent.DictationPartial("tardivo"))
        assertEquals("", s.partial)
    }

    @Test fun audioNoteNeedsARealRecording() {
        var s = run(PostCallEvent.RecordingStarted)
        assertTrue(s.recording && s.mode == NoteMode.AUDIO)
        assertFalse(PostCall.canSave(s))                                       // still recording
        s = run(PostCallEvent.SetMode(NoteMode.TYPE), from = s)
        assertEquals(NoteMode.AUDIO, s.mode)                                   // cannot leave while recording
        s = run(PostCallEvent.RecordingStopped(300), from = s)
        assertFalse(s.audioReady); assertFalse(PostCall.canSave(s))            // a mistap is not a note
        s = run(PostCallEvent.RecordingStarted, PostCallEvent.RecordingStopped(5_000), from = s)
        assertTrue(s.audioReady && PostCall.canSave(s))
        assertTrue(PostCall.payload(s)!!.hasAudio)
        assertFalse(PostCall.canSave(run(PostCallEvent.DiscardAudio, from = s)))
    }

    @Test fun textAndRecordingSurviveSwitchingMode() {
        var s = run(PostCallEvent.Type("ciao"), PostCallEvent.RecordingStarted, PostCallEvent.RecordingStopped(2_000))
        s = run(PostCallEvent.SetMode(NoteMode.TYPE), from = s)
        assertEquals("ciao", s.text); assertTrue(s.audioReady)
    }

    @Test fun chipsProposeATaskAndCanBeTheWholeNote() {
        var s = run(PostCallEvent.PickOutcome(Outcome.CALLBACK))
        assertTrue(PostCall.canSave(s))
        val p = PostCall.payload(s)!!
        assertEquals(Outcome.CALLBACK, p.outcome); assertEquals(NoteMode.TYPE, p.mode); assertEquals(Outcome.CALLBACK.noteText, p.text)
        s = run(PostCallEvent.PickOutcome(Outcome.CALLBACK), from = s)           // tap again clears
        assertNull(s.outcome); assertFalse(PostCall.canSave(s))
        s = run(PostCallEvent.PickOutcome(Outcome.NONE))                         // «nessuna azione» alone is not a note
        assertFalse(PostCall.canSave(s))
        s = run(PostCallEvent.Type("Mario manda il preventivo"), PostCallEvent.PickOutcome(Outcome.SEND_DOCUMENT))
        assertEquals("Mario manda il preventivo", PostCall.payload(s)!!.text)    // the typed words win over the chip's
        assertEquals(Outcome.SEND_DOCUMENT, PostCall.payload(s)!!.outcome)
    }

    @Test fun skipIsFinalNeverNagsAndSavesNothing() {
        val s = run(PostCallEvent.Type("abc"), PostCallEvent.Skip)
        assertEquals(PostCallState.Closed.SKIPPED, s.closed)
        assertEquals(s, run(PostCallEvent.Save, from = s))                        // nothing reopens a closed popup
        assertEquals(s, run(PostCallEvent.DictationText("tardivo"), from = s))
        assertFalse(PostCall.canSave(s))
    }

    // ── timing: the freeze ──────────────────────────────────────────────────
    @Test fun aConnectedCallNeverWaitsFiveSecondsForTheSheet() {
        assertEquals(150, PostCall.sheetDelayMs(true, 2))
        assertEquals(400, PostCall.sheetDelayMs(true, 3))
        assertEquals(400, PostCall.sheetDelayMs(true, PostCall.CAUSE_UNKNOWN))   // the conflated cause: was 5000
        assertEquals(400, PostCall.sheetDelayMs(true, 7))
        assertEquals(5_000, PostCall.sheetDelayMs(false, PostCall.CAUSE_UNKNOWN)) // an unconnected call keeps the old reading time
    }

    // ── the outbox ──────────────────────────────────────────────────────────
    private fun item(id: String = "id-0000001", at: Long = 1_000, text: String? = "nota", created: Long = 10_000, audio: String? = null) =
        OutboxItem(clientId = id, number = "+33 6 39 98 00 01", startedAtMillis = at, mode = "typed", text = text, audioFile = audio,
            createdAtMillis = created)

    @Test fun enqueueIsIdempotentByClientIdAndByDoubleTap() {
        var q = NoteOutbox.enqueue(emptyList(), item())
        q = NoteOutbox.enqueue(q, item())                                         // same id
        q = NoteOutbox.enqueue(q, item(id = "id-0000002", created = 12_000))      // double tap: same call, same content
        assertEquals(1, q.size)
        q = NoteOutbox.enqueue(q, item(id = "id-0000003", text = "altra", created = 13_000))
        q = NoteOutbox.enqueue(q, item(id = "id-0000004", created = 10_000 + NoteOutbox.DOUBLE_TAP_MS + 1))   // much later: a real second note
        assertEquals(3, q.size)
    }

    @Test fun retryBacksOffExponentiallyAndStaysDueOnlyWhenTheTimeComes() {
        var q = NoteOutbox.enqueue(emptyList(), item())
        assertEquals(1, NoteOutbox.due(q, 10_000).size)
        q = NoteOutbox.failed(q, "id-0000001", 100_000, "timeout")
        assertEquals(130_000, q[0].nextAtMillis)
        assertTrue(NoteOutbox.due(q, 129_999).isEmpty()); assertEquals(1, NoteOutbox.due(q, 130_000).size)
        q = NoteOutbox.failed(q, "id-0000001", 200_000, "timeout")
        assertEquals(260_000, q[0].nextAtMillis)
        assertEquals(30_000, NoteOutbox.backoffMs(1)); assertEquals(60_000, NoteOutbox.backoffMs(2))
        assertEquals(NoteOutbox.MAX_BACKOFF_MS, NoteOutbox.backoffMs(30))
        assertEquals(260_000L, NoteOutbox.nextWake(q))
    }

    @Test fun aRefusalTheServerWillRepeatGivesUpButANetworkErrorNever() {
        val q = NoteOutbox.enqueue(emptyList(), item())
        assertEquals(ItemState.GAVE_UP, NoteOutbox.failed(q, "id-0000001", 0, "too large", 413)[0].state)
        assertEquals(ItemState.PENDING, NoteOutbox.failed(q, "id-0000001", 0, "unauthorised", 401)[0].state)
        assertEquals(ItemState.PENDING, NoteOutbox.failed(q, "id-0000001", 0, "bad gateway", 502)[0].state)
        var n = q
        repeat(NoteOutbox.MAX_ATTEMPTS) { n = NoteOutbox.failed(n, "id-0000001", 0, "x", 0) }
        assertEquals(ItemState.GAVE_UP, n[0].state)
    }

    @Test fun sentItemsStopRetryingAndTheirAudioIsPruned() {
        var q = NoteOutbox.enqueue(emptyList(), item(text = null, audio = "a.m4a"))
        q = NoteOutbox.sent(q, "id-0000001", "c1", now = 50_000)
        assertTrue(NoteOutbox.due(q, 1_000_000).isEmpty())
        val (kept, files) = NoteOutbox.prune(q, 60_000)
        assertEquals(1, kept.size); assertNull(kept[0].audioFile); assertEquals(listOf("a.m4a"), files)
        val (gone, _) = NoteOutbox.prune(q, 50_000 + NoteOutbox.KEEP_SENT_MS + 1)
        assertTrue(gone.isEmpty())
    }

    @Test fun waitingForANumberMatchesAcrossFormats() {
        val q = NoteOutbox.enqueue(emptyList(), item())
        val key: (String) -> String? = { n -> n.filter { it.isDigit() }.takeLast(9).takeIf { it.length == 9 } }
        assertEquals(1, NoteOutbox.waiting(q, key, "06 39 98 00 01").size)
        assertTrue(NoteOutbox.waiting(q, key, "+1 555 010 0199").isEmpty())
    }
}
