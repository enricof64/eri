// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import kotlinx.serialization.Serializable

/**
 * «Dopo la chiamata» — the note left right after a call (SPEC «after-call note»). Pure and platform-free so the
 * state machine, the offline outbox and the timing rules are tested on the JVM and an iOS dialer-less app can
 * reuse the pieces later (iOS has no call popup: no CallKit UI to hook, so nothing here is wired there).
 *
 * Three ways to leave the note, one of them at a time:
 * - [NoteMode.TYPE]: the text field;
 * - [NoteMode.DICTATE]: the same text field filled by ERI's own streamed speech-to-text; the partial result is
 *   shown live (muted) and the final text lands in the field, editable before «Save»;
 * - [NoteMode.AUDIO]: record, then upload; the SERVER transcribes in the background.
 *
 * Saving never waits for the network: the note goes to the on-phone outbox ([NoteOutbox]) and uploads when it can.
 */
enum class NoteMode { TYPE, DICTATE, AUDIO }

/** The quick chips: a common outcome of a call. All but [NONE] also propose a task (server side, through the call summary's `tasks`). */
enum class Outcome(val code: String, val noteText: String) {
    CALLBACK("callback", "Follow-up: call back."),
    SEND_DOCUMENT("send_document", "Follow-up: send a document."),
    SET_APPOINTMENT("set_appointment", "Follow-up: set an appointment."),
    NONE("none", "");

    val proposesTask: Boolean get() = this != NONE
}

/** What the popup shows and holds. [partial] is tentative (muted, never in the field). */
data class PostCallState(
    val mode: NoteMode = NoteMode.TYPE,
    val text: String = "",
    val partial: String = "",
    val outcome: Outcome? = null,
    val dictating: Boolean = false,
    val recording: Boolean = false,
    /** Length of the audio recorded so far / kept. */
    val audioMs: Long = 0,
    val audioReady: Boolean = false,
    val closed: Closed? = null,
) {
    enum class Closed { SAVED, SKIPPED }
}

sealed interface PostCallEvent {
    data class SetMode(val mode: NoteMode) : PostCallEvent
    data class Type(val text: String) : PostCallEvent
    data object DictationStarted : PostCallEvent
    data class DictationPartial(val partial: String) : PostCallEvent
    /** A final piece of dictation: appended to what is already in the field. */
    data class DictationText(val text: String) : PostCallEvent
    data object DictationStopped : PostCallEvent
    data object RecordingStarted : PostCallEvent
    data class RecordingStopped(val ms: Long) : PostCallEvent
    data object DiscardAudio : PostCallEvent
    /** Tapping the chosen chip again clears it. */
    data class PickOutcome(val outcome: Outcome) : PostCallEvent
    data object Save : PostCallEvent
    data object Skip : PostCallEvent
}

object PostCall {
    /** A recording shorter than this is a mistap, not a note. */
    const val MIN_AUDIO_MS = 800L

    /** What saving would send, or null when there is nothing to save (Save is disabled). */
    fun payload(s: PostCallState): NotePayload? {
        if (s.recording || s.dictating) return null          // finish (or stop) the input first
        val outcome = s.outcome?.takeIf { it.proposesTask }
        return when (s.mode) {
            NoteMode.AUDIO -> when {
                s.audioReady -> NotePayload(NoteMode.AUDIO, null, true, outcome)
                outcome != null -> NotePayload(NoteMode.TYPE, outcome.noteText, false, outcome)
                else -> null
            }
            else -> {
                val t = s.text.trim()
                when {
                    t.isNotEmpty() -> NotePayload(s.mode, t, false, outcome)
                    outcome != null -> NotePayload(NoteMode.TYPE, outcome.noteText, false, outcome)
                    else -> null
                }
            }
        }
    }

    fun canSave(s: PostCallState): Boolean = s.closed == null && payload(s) != null

    fun reduce(s: PostCallState, e: PostCallEvent): PostCallState {
        if (s.closed != null) return s                         // closed is final: a late partial never reopens it
        return when (e) {
            is PostCallEvent.SetMode ->
                // one input at a time: leaving dictation ends it; a recording must be stopped first (the segments are
                // disabled while it runs); text and a kept recording survive the switch
                if (e.mode == s.mode || s.recording) s else s.copy(mode = e.mode, dictating = false, partial = "")
            is PostCallEvent.Type -> s.copy(text = e.text)
            PostCallEvent.DictationStarted -> s.copy(mode = NoteMode.DICTATE, dictating = true, partial = "", recording = false)
            is PostCallEvent.DictationPartial -> if (s.dictating) s.copy(partial = e.partial) else s
            is PostCallEvent.DictationText -> {
                val piece = e.text.trim()
                if (piece.isEmpty()) s.copy(partial = "")
                else s.copy(text = if (s.text.isBlank()) piece else s.text.trimEnd() + " " + piece, partial = "")
            }
            PostCallEvent.DictationStopped -> s.copy(dictating = false)
            PostCallEvent.RecordingStarted -> s.copy(mode = NoteMode.AUDIO, recording = true, dictating = false, partial = "",
                audioMs = 0, audioReady = false)
            is PostCallEvent.RecordingStopped ->
                if (!s.recording) s else s.copy(recording = false, audioMs = e.ms, audioReady = e.ms >= MIN_AUDIO_MS)
            PostCallEvent.DiscardAudio -> s.copy(recording = false, audioMs = 0, audioReady = false)
            is PostCallEvent.PickOutcome -> s.copy(outcome = if (s.outcome == e.outcome) null else e.outcome)
            PostCallEvent.Save -> if (canSave(s)) s.copy(closed = PostCallState.Closed.SAVED) else s
            PostCallEvent.Skip -> s.copy(closed = PostCallState.Closed.SKIPPED, dictating = false, recording = false, partial = "")
        }
    }

    /**
     * How long «Chiamata terminata» stays up before the popup. The sheet is only offered for a call that CONNECTED,
     * and for that call the popup is where the person is going: waiting for the cause to be read (the 2 s / 5 s of
     * [CallModel.endDelayMs], meant for busy / rejected / error) was a freeze. A cause that was not observed (the
     * disconnect state is conflated away when Telecom removes the call in the same frame) is [CAUSE_UNKNOWN] and
     * must never fall into the 5 s bucket.
     */
    const val CAUSE_UNKNOWN = -1

    fun sheetDelayMs(connected: Boolean, disconnectCode: Int): Long =
        if (!connected) CallModel.endDelayMs(disconnectCode) else if (disconnectCode == 2) 150L else 400L
}

/** What goes to the outbox once saved. [text] is null for an audio note. */
data class NotePayload(val mode: NoteMode, val text: String?, val hasAudio: Boolean, val outcome: Outcome?)

enum class ItemState { PENDING, SENT, GAVE_UP }

/** One note waiting to reach the server. The id is the phone's own and is what makes retries harmless. */
@Serializable
data class OutboxItem(
    val clientId: String,
    val number: String,
    val name: String? = null,
    val direction: String = "out",
    val startedAtMillis: Long,
    val durationS: Double? = null,
    val mode: String,
    val outcome: String? = null,
    val text: String? = null,
    /** File name inside the outbox folder (audio notes). */
    val audioFile: String? = null,
    val createdAtMillis: Long,
    val attempts: Int = 0,
    val nextAtMillis: Long = 0,
    val state: ItemState = ItemState.PENDING,
    val lastError: String? = null,
    val serverId: String? = null,
)

/**
 * The offline-first queue of notes: pure functions over an immutable list, so the Android store only persists the result.
 * - no duplicates: the same client id, or the same call + same content queued twice within [DOUBLE_TAP_MS] (a double tap on
 *   «Save»), is one item;
 * - retry with exponential back-off (30 s … 1 h), forever for a network or server error, never for a request the server will
 *   always refuse ([permanent]);
 * - sent items are kept a day (so «in elaborazione» can be shown) and then pruned together with their audio file.
 */
object NoteOutbox {
    const val DOUBLE_TAP_MS = 60_000L
    const val BASE_BACKOFF_MS = 30_000L
    const val MAX_BACKOFF_MS = 3_600_000L
    const val MAX_ATTEMPTS = 40
    const val KEEP_SENT_MS = 24 * 3_600_000L
    const val KEEP_GAVE_UP_MS = 7 * 24 * 3_600_000L

    fun enqueue(list: List<OutboxItem>, item: OutboxItem): List<OutboxItem> {
        if (list.any { it.clientId == item.clientId }) return list
        val twin = list.any {
            it.state != ItemState.GAVE_UP && it.number == item.number && it.startedAtMillis == item.startedAtMillis &&
                it.mode == item.mode && it.text == item.text && it.audioFile == item.audioFile && it.outcome == item.outcome &&
                item.createdAtMillis - it.createdAtMillis in 0..DOUBLE_TAP_MS
        }
        return if (twin) list else list + item
    }

    /** What to try now, oldest first. */
    fun due(list: List<OutboxItem>, now: Long): List<OutboxItem> =
        list.filter { it.state == ItemState.PENDING && it.nextAtMillis <= now }.sortedBy { it.createdAtMillis }

    /** When to wake up next (null = nothing pending). */
    fun nextWake(list: List<OutboxItem>): Long? = list.filter { it.state == ItemState.PENDING }.minOfOrNull { it.nextAtMillis }

    fun backoffMs(attempts: Int): Long {
        if (attempts <= 0) return 0
        var d = BASE_BACKOFF_MS
        repeat(attempts - 1) { d = (d * 2).coerceAtMost(MAX_BACKOFF_MS) }
        return d.coerceAtMost(MAX_BACKOFF_MS)
    }

    /** The server will always answer the same: bad request, too large, unsupported, unprocessable. 401/408/429/5xx/network are not. */
    fun permanent(httpStatus: Int): Boolean = httpStatus in setOf(400, 413, 415, 422)

    fun failed(list: List<OutboxItem>, clientId: String, now: Long, error: String?, httpStatus: Int = 0): List<OutboxItem> =
        list.map {
            if (it.clientId != clientId || it.state != ItemState.PENDING) it else {
                val n = it.attempts + 1
                if (permanent(httpStatus) || n >= MAX_ATTEMPTS) it.copy(attempts = n, state = ItemState.GAVE_UP, lastError = error,
                    nextAtMillis = Long.MAX_VALUE)
                else it.copy(attempts = n, lastError = error, nextAtMillis = now + backoffMs(n))
            }
        }

    /** Delivered (200 duplicate counts: the server already had it). */
    fun sent(list: List<OutboxItem>, clientId: String, serverId: String?, now: Long): List<OutboxItem> =
        list.map {
            if (it.clientId != clientId) it
            else it.copy(state = ItemState.SENT, serverId = serverId, lastError = null, nextAtMillis = now)
        }

    /** The list without what is old, and the audio files nobody needs any more. */
    fun prune(list: List<OutboxItem>, now: Long): Pair<List<OutboxItem>, List<String>> {
        val (keep, drop) = list.partition {
            when (it.state) {
                ItemState.PENDING -> true
                ItemState.SENT -> now - it.nextAtMillis < KEEP_SENT_MS
                ItemState.GAVE_UP -> now - it.createdAtMillis < KEEP_GAVE_UP_MS
            }
        }
        // a sent item's audio is useless at once; keep only the record
        val files = (drop + keep.filter { it.state == ItemState.SENT }).mapNotNull { it.audioFile }
        return keep.map { if (it.state == ItemState.SENT) it.copy(audioFile = null) else it } to files
    }

    /** Waiting items for one call number: the popup shows «in elaborazione» until the server has them. */
    fun waiting(list: List<OutboxItem>, matchKey: (String) -> String?, number: String): List<OutboxItem> {
        val k = matchKey(number) ?: return emptyList()
        return list.filter { it.state != ItemState.GAVE_UP && matchKey(it.number) == k }
    }
}
