// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.EarconFile
import io.github.enricof64.eri.shared.assist.ExecutedAction
import io.github.enricof64.eri.shared.assist.voice.DayPart
import io.github.enricof64.eri.shared.assist.voice.Earcon
import io.github.enricof64.eri.shared.assist.voice.EarconDnd
import io.github.enricof64.eri.shared.assist.voice.EarconPicker
import io.github.enricof64.eri.shared.assist.voice.EarconPolicy
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.model.DeviceAction
import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class EarconPolicyTest {
    private var now = 0L
    private val policy = EarconPolicy(clock = { now })

    private fun state(phase: VoicePhase, turn: String? = null, active: Boolean = false, answer: String = "",
                      error: String? = null, actions: Int = 0, lastOk: Boolean? = null, status: String? = null) = VoiceState(
        phase = phase, turnId = turn, turnActive = active, answer = answer, error = error, actionsDone = actions, status = status,
        lastAction = lastOk?.let { ExecutedAction(DeviceAction(id = "a", name = "set_timer"), it, null) },
    )

    private fun feed(s: VoiceState): Earcon? {
        policy.onState(s)
        return policy.next(s)
    }

    private fun completed(turn: String, answer: String = "ok", error: String? = null, cancelled: Boolean = false,
                          actionOk: Boolean? = null) = VoiceEvent.TurnCompleted(
        turn, "domanda", answer, null, null,
        actionOk?.let { listOf(ExecutedAction(DeviceAction(id = "a", name = "set_timer"), it, null)) } ?: emptyList(),
        cancelled, error,
    )

    @Test fun greetOnOpenButNotOverTheUser() {
        policy.onOpen()
        assertEquals(Earcon.GREET, feed(state(VoicePhase.LISTENING)))
        assertNull(feed(state(VoicePhase.LISTENING)))          // once
        policy.onOpen()
        assertNull(feed(state(VoicePhase.HEARING)))            // the user talks first: dropped
        assertNull(feed(state(VoicePhase.LISTENING)))
    }

    @Test fun greetWaitsForTheMicrophone() {
        // still connecting: the call audio mode (and its echo canceller) is not on yet
        policy.onOpen()
        assertNull(feed(state(VoicePhase.CONNECTING)))
        now = 600
        assertEquals(Earcon.GREET, feed(state(VoicePhase.LISTENING)))
        // no microphone (permission denied): the pill stays IDLE and still greets
        policy.onOpen()
        assertEquals(Earcon.GREET, feed(state(VoicePhase.IDLE)))
    }

    @Test fun lateGreetingExpires() {
        policy.onOpen()
        now = 3_000
        assertNull(feed(state(VoicePhase.LISTENING)))
    }

    @Test fun ackOncePerTurnAndOnlyBeforeTheAnswer() {
        assertEquals(Earcon.ACK, feed(state(VoicePhase.THINKING, "t1", active = true, status = "Cerco sul web…")))
        assertNull(feed(state(VoicePhase.THINKING, "t1", active = true, status = "Cerco sul web…")))
        // the answer already streams: no "one moment"
        assertNull(feed(state(VoicePhase.THINKING, "t2", active = true, answer = "Ecco", status = "x")))
        assertEquals(Earcon.ACK, feed(state(VoicePhase.THINKING, "t3", active = true, status = "Leggo la posta…")))
    }

    @Test fun ackOnlyWhenTheAnswerTakesLong() {
        // SPEC §161: a quick answer gets no cue on top of its first words
        assertNull(feed(state(VoicePhase.THINKING, "t1", active = true)))
        now = 900
        assertNull(feed(state(VoicePhase.THINKING, "t1", active = true)))
        assertNull(feed(state(VoicePhase.SPEAKING, "t1", active = true, answer = "Cinquantasei.")))
        // nothing arrived for 1,5 s: «one moment»
        now = 2_000
        assertNull(feed(state(VoicePhase.THINKING, "t2", active = true)))
        now = 3_500
        assertEquals(Earcon.ACK, feed(state(VoicePhase.THINKING, "t2", active = true)))
        // a tool started (status): at once
        assertEquals(Earcon.ACK, feed(state(VoicePhase.THINKING, "t3", active = true, status = "Controllo la casa…")))
    }

    @Test fun spokenAnswerHasNoDoneButSilentOneHas() {
        feed(state(VoicePhase.THINKING, "t1", active = true))
        feed(state(VoicePhase.SPEAKING, "t1", active = true, answer = "Ciao"))
        policy.onEvent(completed("t1"))
        assertNull(policy.next(state(VoicePhase.LISTENING, "t1")))
        // text mode: nothing is spoken
        feed(state(VoicePhase.THINKING, "t2", active = true))
        policy.onEvent(completed("t2"))
        assertEquals(Earcon.DONE, policy.next(state(VoicePhase.IDLE, "t2")))
    }

    @Test fun actionSuccessIsDoneAndWaitsForErisVoice() {
        feed(state(VoicePhase.THINKING, "t1", active = true))
        policy.onState(state(VoicePhase.SPEAKING, "t1", active = true, actions = 1, lastOk = true))
        assertNull(policy.next(state(VoicePhase.SPEAKING, "t1", active = true, actions = 1, lastOk = true)))
        policy.onEvent(completed("t1", actionOk = true))
        now = 1_000
        assertEquals(Earcon.DONE, policy.next(state(VoicePhase.LISTENING, "t1", actions = 1, lastOk = true)))
        // a failed action is not "done"
        policy.onState(state(VoicePhase.THINKING, "t2", active = true, actions = 2, lastOk = false, status = "…"))
        assertEquals(Earcon.ACK, policy.next(state(VoicePhase.THINKING, "t2", active = true, actions = 2, lastOk = false, status = "…")))
    }

    @Test fun errorsOncePerTurnAndCancelIsSilent() {
        feed(state(VoicePhase.THINKING, "t1", active = true))
        policy.onEvent(completed("t1", answer = "", error = "boom"))
        assertEquals(Earcon.ERROR, policy.next(state(VoicePhase.IDLE, "t1", error = "boom")))
        policy.onState(state(VoicePhase.IDLE, "t1", error = "boom"))
        assertNull(policy.next(state(VoicePhase.IDLE, "t1", error = "boom")))
        // the connection drops: ERROR phase
        assertEquals(Earcon.ERROR, feed(state(VoicePhase.ERROR, null, error = "offline")))
        // cancelled turn: its pending ack goes away, nothing else plays
        policy.onState(state(VoicePhase.THINKING, "t3", active = true))
        policy.onEvent(completed("t3", cancelled = true))
        assertNull(policy.next(state(VoicePhase.LISTENING, "t3")))
    }

    @Test fun neverWhileSomeoneTalks() {
        policy.onOpen()
        assertNull(policy.next(state(VoicePhase.SPEAKING)))
        assertEquals(false, EarconPolicy.canPlay(state(VoicePhase.HEARING)))
        assertEquals(true, EarconPolicy.canPlay(state(VoicePhase.THINKING)))
    }

    @Test fun pickerVariesWhenItCan() {
        val p = EarconPicker(Random(7))
        val files = listOf(EarconFile("a.mp3"), EarconFile("b.mp3"), EarconFile("c.mp3"))
        var last = p.pick(Earcon.GREET, files)!!.file
        repeat(20) {
            val f = p.pick(Earcon.GREET, files)!!.file
            assertNotEquals(last, f)
            last = f
        }
        assertEquals("a.mp3", p.pick(Earcon.ACK, files.take(1))!!.file)
        assertEquals("a.mp3", p.pick(Earcon.ACK, files.take(1))!!.file)
        assertNull(p.pick(Earcon.DONE, emptyList()))
    }

    @Test fun dayParts() {
        assertEquals(DayPart.NIGHT, DayPart.of(4))
        assertEquals(DayPart.MORNING, DayPart.of(5))
        assertEquals(DayPart.MORNING, DayPart.of(13))
        assertEquals(DayPart.AFTERNOON, DayPart.of(14))
        assertEquals(DayPart.AFTERNOON, DayPart.of(17))
        assertEquals(DayPart.EVENING, DayPart.of(18))
        assertEquals(DayPart.EVENING, DayPart.of(22))
        assertEquals(DayPart.NIGHT, DayPart.of(23))
        assertEquals(DayPart.NIGHT, DayPart.of(0))
    }

    @Test fun greetingFitsTheTimeOfDay() {
        val files = listOf(
            EarconFile("greet_buongiorno.mp3", dayParts = listOf("morning")),
            EarconFile("greet_buonasera.mp3", dayParts = listOf("evening", "night")),
            EarconFile("greet_si_signore.mp3"),
            EarconFile("greet_odd.mp3", dayParts = listOf("brunch")),   // unknown tag = any time
        )
        fun seen(hour: Int): Set<String> {
            val p = EarconPicker(Random(hour))
            return (1..60).map { p.pick(Earcon.GREET, files, hour)!!.file }.toSet()
        }
        assertEquals(setOf("greet_buongiorno.mp3", "greet_si_signore.mp3", "greet_odd.mp3"), seen(8))
        assertEquals(setOf("greet_si_signore.mp3", "greet_odd.mp3"), seen(15))
        assertEquals(setOf("greet_buonasera.mp3", "greet_si_signore.mp3", "greet_odd.mp3"), seen(21))
        assertEquals(setOf("greet_buonasera.mp3", "greet_si_signore.mp3", "greet_odd.mp3"), seen(2))
        // no hour: every file (older callers, the old behaviour)
        assertEquals(files.map { it.file }.toSet(), (1..80).map { EarconPicker(Random(it)).pick(Earcon.GREET, files)!!.file }.toSet())
        // only tagged files and none fits: silence rather than the wrong greeting
        assertNull(EarconPicker().pick(Earcon.GREET, files.take(2), 15))
    }

    @Test fun doNotDisturbSilencesTheCuesUnlessTurnedOff() {
        // 1 = all (DND off), 2 = priority, 3 = none, 4 = alarms, 0 = unknown
        assertTrue(EarconDnd.allowed(1, muteInDnd = true))
        assertTrue(EarconDnd.allowed(0, muteInDnd = true))
        for (f in 2..4) {
            assertTrue(!EarconDnd.allowed(f, muteInDnd = true), "filter $f")
            assertTrue(EarconDnd.allowed(f, muteInDnd = false), "filter $f, setting off")
        }
        assertTrue(!EarconDnd.active(EarconDnd.FILTER_ALL))
    }

    // ── SPEC §224.5: ack_hint ───────────────────────────────────────────────

    @Test fun aHintLowersThisTurnsWaitAndOnlyThisTurns() {
        val t1 = state(VoicePhase.THINKING, "t1", active = true)
        assertNull(feed(t1))
        policy.onEvent(VoiceEvent.AckHint("t1", 600, "web_search"))
        now = 500
        assertNull(feed(t1))                               // not yet
        now = 650
        assertEquals(Earcon.ACK, feed(t1))                 // 650 ms instead of 1500
        // the next turn is back to the default wait
        now = 1_000
        val t2 = state(VoicePhase.THINKING, "t2", active = true)
        assertNull(feed(t2))
        now = 1_700
        assertNull(feed(t2))
        now = 2_600
        assertEquals(Earcon.ACK, feed(t2))
    }

    @Test fun withoutAHintNothingChanges() {
        val t1 = state(VoicePhase.THINKING, "t1", active = true)
        assertNull(feed(t1))
        assertNull(policy.hintDueInMs(t1))
        now = 1_400
        assertNull(feed(t1))
        now = 1_500
        assertEquals(Earcon.ACK, feed(t1))
    }

    @Test fun aHintNeverRaisesTheWaitAndIsTakenOnce() {
        val t1 = state(VoicePhase.THINKING, "t1", active = true)
        assertNull(feed(t1))
        policy.onEvent(VoiceEvent.AckHint("t1", 9_000, "camera_look"))
        now = 1_500
        assertEquals(Earcon.ACK, feed(t1))                 // the default is the ceiling
        // a second hint, or one after the cue, changes nothing and never repeats the cue
        policy.onEvent(VoiceEvent.AckHint("t1", 100, "camera_look"))
        now = 1_700
        assertNull(feed(t1))
        // two hints before the cue: the first one counts
        val t2 = state(VoicePhase.THINKING, "t2", active = true)
        now = 2_000
        assertNull(feed(t2))
        policy.onEvent(VoiceEvent.AckHint("t2", 800, null))
        policy.onEvent(VoiceEvent.AckHint("t2", 100, null))
        now = 2_300
        assertNull(feed(t2))
        now = 2_800
        assertEquals(Earcon.ACK, feed(t2))
    }

    @Test fun aHintNeverPlaysTheCueOverRealAudioOrTheAnswer() {
        val t1 = state(VoicePhase.THINKING, "t1", active = true)
        assertNull(feed(t1))
        policy.onEvent(VoiceEvent.AckHint("t1", 400, "web_search"))
        now = 500
        // the first real audio started: the orb is SPEAKING, no cue
        assertNull(feed(state(VoicePhase.SPEAKING, "t1", active = true, answer = "Allora")))
        // the words arrived first (text mode / silent answer): no cue either
        val t2 = state(VoicePhase.THINKING, "t2", active = true, answer = "Ecco")
        assertNull(feed(t2))
        assertNull(policy.hintDueInMs(t2))
    }

    @Test fun hintDueTellsThePlatformWhenToLookAgain() {
        val t1 = state(VoicePhase.THINKING, "t1", active = true)
        assertNull(feed(t1))
        policy.onEvent(VoiceEvent.AckHint("t1", 600, "set_timer"))
        now = 100
        assertEquals(500L, policy.hintDueInMs(t1))
        now = 700
        assertEquals(0L, policy.hintDueInMs(t1))
        assertEquals(Earcon.ACK, feed(t1))
        assertNull(policy.hintDueInMs(t1))                 // cued: nothing left to wait for
    }
}
