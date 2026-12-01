// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.CodeTask
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.chat.ui.codeTaskMode
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.code_task_failed
import io.github.enricof64.eri.chatui.resources.code_task_mode_semi_auto
import io.github.enricof64.eri.chat.ui.codeTaskTitle
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// SPEC §144: the card of an ERI Code session started from the chat (parity with the web,
// tests/code-task.test.mjs). Fictional data only.
class CodeTaskCardTest {
    private val sid = "c0ffee00c0ffee00c0ffee00c0ffee00"
    private fun card(state: String = "approval", tid: String = "0123456789ab", session: String? = null, url: String? = null) =
        ChatStep(id = "codetask-$tid", kind = ChatStep.CODE_TASK, taskId = tid, state = state, name = "Acme",
            text = "Aggiorna le dipendenze", mode = "semi_auto", session = session, url = url, status = "ok")

    @Test fun theStepParsesFromTheServersJson() {
        val s = BrainJson.decodeFromString(ChatStep.serializer(), """{"id":"codetask-0123456789ab","kind":"code_task",
            "task_id":"0123456789ab","state":"done","name":"Acme","text":"Fix","mode":"plan","session":"$sid",
            "url":"https://github.test/acme/app/pull/9","space":"ws_01JABCDEFGHJKMNPQRSTVWXYZ0","status":"ok","live":true}""")
        assertEquals(listOf(CodeTask("0123456789ab", "done", "Acme", "Fix", "plan", sid, "https://github.test/acme/app/pull/9")),
            StepTimeline.codeTasks(listOf(s)))
        assertEquals("ws_01JABCDEFGHJKMNPQRSTVWXYZ0", s.space)
    }

    @Test fun theCardIsKeptLiveAndIsNotAStep() {
        var steps = StepTimeline.apply(listOf(ChatStep(id = "t", kind = ChatStep.TOOL, name = "code_task", status = "ok")), card())
        steps = StepTimeline.apply(steps, card(state = "running", session = sid))   // same id: replaced
        assertEquals(2, steps.size)
        assertEquals(listOf<kotlin.reflect.KClass<*>>(TimelineRow.Tool::class), StepTimeline.rows(steps).map { it::class })
        assertEquals(1, StepTimeline.summary(steps).count)
        val t = StepTimeline.codeTasks(steps).single()
        assertEquals("running", t.state)
        assertTrue(t.canOpen)
    }

    @Test fun malformedPartsAreLeftOut() {
        val out = StepTimeline.codeTasks(listOf(card(state = "weird"), card(tid = "../x"),
            card(state = "done", session = "../s", url = "javascript:alert(1)"), card(state = "done")))
        val t = out.single()
        assertEquals("", t.session)
        assertEquals("", t.url)
        assertFalse(t.canOpen)
    }

    @Test fun everyStateHasATitleAndModesTheirLabel() {
        for (st in StepTimeline.CODE_TASK_STATES) codeTaskTitle(st)
        assertEquals(Res.string.code_task_failed, codeTaskTitle("other"))
        assertEquals(Res.string.code_task_mode_semi_auto, codeTaskMode("semi_auto"))
        assertNull(codeTaskMode("full_auto"))
    }
}
