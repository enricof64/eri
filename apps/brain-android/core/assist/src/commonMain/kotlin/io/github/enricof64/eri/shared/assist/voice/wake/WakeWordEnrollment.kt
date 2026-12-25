// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.wake

/** Verdict on one recorded sample of the wake phrase. */
enum class SampleProblem { TOO_SHORT, TOO_LONG, CLIPPING, NO_VOICE }

object WakeSampleQuality {
    const val MIN_VOICED_MS = 400
    /** A wake phrase is ~1 s; much more means a sentence, not the phrase. */
    const val MAX_VOICED_MS = 4_000
    const val MAX_CLIP_FRACTION = 0.02f

    fun evaluate(voicedMs: Int, clipFraction: Float): SampleProblem? = when {
        voicedMs <= 0 -> SampleProblem.NO_VOICE
        voicedMs < MIN_VOICED_MS -> SampleProblem.TOO_SHORT
        voicedMs > MAX_VOICED_MS -> SampleProblem.TOO_LONG
        clipFraction > MAX_CLIP_FRACTION -> SampleProblem.CLIPPING
        else -> null
    }
}

sealed interface EnrollState {
    data object Idle : EnrollState
    /** The person must accept the privacy text before anything is recorded. */
    data class NeedsConsent(val word: GeneratedWakeWord) : EnrollState
    /** Recording sample [index] (0-based) of [total]; [problem] = why the previous take was rejected. */
    data class Recording(val word: GeneratedWakeWord, val index: Int, val total: Int, val problem: SampleProblem? = null) : EnrollState
    data class Analysing(val word: GeneratedWakeWord, val total: Int) : EnrollState
    data class Finished(val word: GeneratedWakeWord, val result: TuneResult) : EnrollState
    data class Rejected(val reason: WakeWordReject) : EnrollState
}

sealed interface EnrollEvent {
    data class Start(val name: String, val tokenizer: KwsTokenizer) : EnrollEvent
    data object ConsentGiven : EnrollEvent
    /** A take was recorded; [problem] null = good. */
    data class TakeRecorded(val problem: SampleProblem?) : EnrollEvent
    data class Analysed(val result: TuneResult) : EnrollEvent
    data object Restart : EnrollEvent
    data object Cancel : EnrollEvent
}

/**
 * The enrolment flow, as a pure reducer: Start (name -> keyword) -> consent -> three good takes -> offline
 * analysis -> verdict. A bad take is asked again without losing the good ones; Cancel at any point drops
 * everything (nothing is kept until the caller saves a [WakeWordProfile] from a non-FAILED [EnrollState.Finished]).
 */
object WakeWordEnrollment {
    const val SAMPLES = 3

    fun reduce(s: EnrollState, e: EnrollEvent): EnrollState = when (e) {
        EnrollEvent.Cancel -> EnrollState.Idle
        EnrollEvent.Restart -> if (s is EnrollState.Finished) EnrollState.NeedsConsent(s.word) else s
        is EnrollEvent.Start -> when (val g = WakeWordGenerator.generate(e.name, e.tokenizer)) {
            is WakeWordGeneration.Rejected -> EnrollState.Rejected(g.reason)
            is WakeWordGeneration.Ok -> EnrollState.NeedsConsent(g.word)
        }
        EnrollEvent.ConsentGiven ->
            if (s is EnrollState.NeedsConsent) EnrollState.Recording(s.word, 0, SAMPLES) else s
        is EnrollEvent.TakeRecorded -> if (s !is EnrollState.Recording) s else when {
            e.problem != null -> s.copy(problem = e.problem)
            s.index + 1 >= s.total -> EnrollState.Analysing(s.word, s.total)
            else -> s.copy(index = s.index + 1, problem = null)
        }
        is EnrollEvent.Analysed -> if (s is EnrollState.Analysing) EnrollState.Finished(s.word, e.result) else s
    }

    /** True when the finished result may be stored and used. */
    fun adoptable(s: EnrollState): Boolean = s is EnrollState.Finished && s.result.status != TuneStatus.FAILED
}

sealed interface TestState {
    data object Idle : TestState
    data class Listening(val elapsedMs: Long = 0) : TestState
    data class Heard(val afterMs: Long) : TestState
    data object TimedOut : TestState
}

/** The «say it now» button: listens up to [TIMEOUT_MS] and reports the first hit. Pure, driven by ticks. */
object WakeWordTest {
    const val TIMEOUT_MS = 10_000L

    fun start(): TestState = TestState.Listening(0)

    fun tick(s: TestState, deltaMs: Long, heard: Boolean): TestState {
        if (s !is TestState.Listening) return s
        val t = s.elapsedMs + deltaMs
        return when {
            heard -> TestState.Heard(t)
            t >= TIMEOUT_MS -> TestState.TimedOut
            else -> TestState.Listening(t)
        }
    }
}
