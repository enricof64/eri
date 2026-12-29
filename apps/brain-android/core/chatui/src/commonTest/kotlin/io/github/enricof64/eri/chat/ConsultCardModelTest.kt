// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ConsultCardModel
import io.github.enricof64.eri.chat.conversation.ConsultGroupModel
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ConsultCardModelTest {
    private fun step(json: String): ChatStep = BrainJson.decodeFromString(ChatStep.serializer(), json)

    @Test fun runningConsultShowsTheCurrentCallAndElapsedFromTheStartTime() {
        val s = step("""{"id":"c1","kind":"tool","name":"consult_agent","status":"running","agent":"ERI Fiscale","at":1000000,
            "sub":[{"id":"a","name":"fisco_cerca_norma","args":"testo=TVA","status":"ok","ms":900},
                   {"id":"b","name":"fisco_leggi","args":"id=12","status":"running"}]}""")
        val m = ConsultCardModel.of(s, nowMs = 1_007_000)
        assertEquals(ConsultCardModel.State.RUNNING, m.state)
        assertEquals("ERI Fiscale", m.agent)
        assertEquals(7000.0, m.elapsedMs)
        assertEquals("fisco_leggi id=12", m.current)
        assertEquals(2, m.recent().size)
        assertTrue(m.canOpen)
    }

    @Test fun finishedConsultUsesItsOwnDurationAndKeepsTheThought() {
        val s = step("""{"id":"c1","kind":"tool","name":"consult_agent","status":"ok","ms":12500,"agent":"ERI Fiscale",
            "think":" I look the threshold up first. ","sub":[{"id":"a","name":"x","status":"ok"}]}""")
        val m = ConsultCardModel.of(s, nowMs = 9)
        assertEquals(ConsultCardModel.State.DONE, m.state)
        assertEquals(12500.0, m.elapsedMs)
        assertEquals("I look the threshold up first.", m.think)
    }

    @Test fun failedConsultAndOldServersWithoutNewFields() {
        val m = ConsultCardModel.of(step("""{"id":"c1","kind":"tool","name":"consult_agent","status":"error","error":"boom"}"""), 0)
        assertEquals(ConsultCardModel.State.FAILED, m.state)
        assertEquals("?", m.agent)
        assertFalse(m.canOpen)
        assertEquals("", m.current)
        assertEquals(null, ConsultCardModel.of(step("""{"id":"c","kind":"tool","status":"running","agent":"A"}"""), 5).elapsedMs)
    }

    @Test fun aSpecialistThatAskedBackWaitsAndAResumedConsultSaysSo() {
        val w = ConsultCardModel.of(step("""{"id":"c1","kind":"tool","name":"consult_agent","status":"ok","agent":"A","waiting":" Which year? "}"""), 0)
        assertEquals(ConsultCardModel.State.WAITING, w.state)
        assertEquals("Which year?", w.question)
        val r = ConsultCardModel.of(step("""{"id":"c2","kind":"tool","name":"consult_agent","status":"running","agent":"A","resumed":true}"""), 0)
        assertEquals(ConsultCardModel.State.RUNNING, r.state)
        assertTrue(r.resumed)
        assertEquals("", r.question)
    }

    @Test fun recentKeepsOnlyTheLastCalls() {
        val sub = (1..9).joinToString(",") { """{"id":"$it","name":"t$it","status":"ok"}""" }
        val m = ConsultCardModel.of(step("""{"id":"c","kind":"tool","status":"ok","agent":"A","sub":[$sub]}"""), 0)
        assertEquals(listOf("t6", "t7", "t8", "t9"), m.recent(4).map { it.name })
    }

    @Test fun parallelConsultsAreSummarisedAndTheGroupFollowsTheMostUrgentState() {
        val steps = listOf(
            step("""{"id":"a","kind":"tool","name":"consult_agent","status":"running","agent":"ERI Fiscale","at":1000}"""),
            step("""{"id":"b","kind":"tool","name":"consult_agent","status":"ok","ms":900,"agent":"ERI Casa"}"""),
            step("""{"id":"c","kind":"tool","name":"consult_agent","status":"error","agent":"ERI Ops"}"""),
        )
        val g = ConsultGroupModel.of(steps, nowMs = 2000)
        assertEquals(3, g.count)
        assertEquals(listOf(1, 0, 1, 1), listOf(g.running, g.waiting, g.failed, g.done))
        assertEquals(ConsultCardModel.State.RUNNING, g.state)
        assertEquals(ConsultCardModel.State.FAILED, ConsultGroupModel.of(steps.drop(1), 0).state)
        assertEquals(ConsultCardModel.State.DONE, ConsultGroupModel.of(listOf(steps[1]), 0).state)
    }

    @Test fun finishedConsultCarriesThePreviewAndTheReasonOnlyWhenKnown() {
        val done = step("""{"id":"c1","kind":"tool","name":"consult_agent","status":"ok","agent":"ERI Fiscale",
            "answer_head":"  The threshold is 100 EUR. ","why":"keyword"}""")
        val m = ConsultCardModel.of(done, 0)
        assertEquals("The threshold is 100 EUR.", m.answerHead)
        assertEquals(ConsultCardModel.Why.KEYWORD, m.why)
        // not finished: no preview; a reason this app does not know: hidden; an old server: neither
        val running = step("""{"id":"c1","kind":"tool","name":"consult_agent","status":"running","answer_head":"x","why":"guess"}""")
        assertEquals("", ConsultCardModel.of(running, 0).answerHead)
        assertEquals(null, ConsultCardModel.of(running, 0).why)
        val old = ConsultCardModel.of(step("""{"id":"c1","kind":"tool","name":"consult_agent","status":"ok"}"""), 0)
        assertEquals("", old.answerHead)
        assertEquals(null, old.why)
    }
}
