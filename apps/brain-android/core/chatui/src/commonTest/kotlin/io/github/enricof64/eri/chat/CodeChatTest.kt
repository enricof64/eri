// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeAttachment
import io.github.enricof64.eri.chat.code.CodeChat
import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodePage
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.CodeTurn
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.CodeLink
import io.github.enricof64.eri.shared.history.CodeSession
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// SPEC §91: ERI Code in ERI Chat's view. Fictional data only.
class CodeChatTest {
    private val session = CodeSession(id = "s1", path = "demo-app", title = "Add slugify", status = "idle")

    @Test fun aCodeConversationIsRecognisedByItsSession() {
        val code = conv("c1", channel = "code", category = "code").copy(code = CodeLink(sessionId = "s1", path = "demo-app"))
        assertEquals("s1", CodeChat.sessionOf(code))
        // a plain chat, or a Code conversation without its session link, is not one
        assertNull(CodeChat.sessionOf(conv("c2")))
        assertNull(CodeChat.sessionOf(conv("c3", channel = "code", category = "code")))
        assertNull(CodeChat.sessionOf(null))
    }

    @Test fun turnsBecomeTheChatsMessages() {
        val turns = listOf(
            CodeTurn(user = "Add slugify", attachments = listOf(CodeAttachment("plan.png", image = true, size = 2048)),
                steps = listOf(ChatStep(kind = ChatStep.TOOL, name = "bash", status = "done")), text = "Done.", outcome = "ok"),
            // a turn that ended badly with nothing written: its answer is still shown (for its outcome line)
            CodeTurn(user = "Run the tests", outcome = "timeout"),
            // finished, nothing to say: no empty answer
            CodeTurn(user = "Thanks", outcome = "ok"),
            CodeTurn(user = "Now the docs"),
        )
        val m = CodeChat.messages("s1", turns, active = true)
        assertEquals(listOf(Role.USER, Role.ASSISTANT, Role.USER, Role.ASSISTANT, Role.USER, Role.USER, Role.ASSISTANT), m.map { it.role })
        assertEquals("Done.", m[1].text)
        assertEquals(1, m[1].steps.size)
        assertEquals("image", m[0].attachments.single().kind)
        assertEquals("plan.png", m[0].attachments.single().name)
        // only the last turn of an active session is still being written
        assertTrue(m.last().streaming)
        assertFalse(m[1].streaming)
        assertEquals(listOf(0, 1, 3), m.filter { it.role == Role.ASSISTANT }.map { CodeChat.turnOf(it.id) })
        assertNull(CodeChat.turnOf(m[0].id))
        assertNull(CodeChat.turnOf("abc-a"))
        // the same turns of a stopped session: nothing streams, the last answer is not invented
        val idle = CodeChat.messages("s1", turns, active = false)
        assertEquals(Role.USER, idle.last().role)
    }

    @Test fun outcomesWorthALine() {
        assertFalse(CodeChat.outcomeShown(null))
        assertFalse(CodeChat.outcomeShown("ok"))
        assertFalse(CodeChat.outcomeShown(CodeReducer.CONTINUED))
        assertTrue(CodeChat.outcomeShown("error"))
        assertTrue(CodeChat.outcomeShown("aborted"))
    }

    @Test fun theComposerIsThereWhenTheSessionCanTakeAMessage() {
        val open = OpenSession(session, loading = false)
        assertTrue(CodeChat.canSend(open))
        assertFalse(CodeChat.canSend(null), "gone or not loaded: read only")
        assertFalse(CodeChat.canSend(open.copy(loading = true)))
        assertFalse(CodeChat.canSend(open.copy(loadFailed = true)))
        assertFalse(CodeChat.canSend(open.copy(session = session.copy(status = "finished"))))
        assertFalse(CodeChat.canSend(open.copy(session = session.copy(status = "pending_approval"))))
        // a stopped turn can be resumed; a running session cannot
        val stopped = open.copy(live = CodeLive(turns = listOf(CodeTurn(user = "x", outcome = "interrupted"))))
        assertTrue(CodeChat.canResume(stopped))
        assertFalse(CodeChat.canResume(open))
        assertFalse(CodeChat.canResume(stopped.copy(session = session.copy(status = "running"))))
    }

    @Test fun directExecCommandIsLeadingOnly() {
        // a leading `!` with something after it (once trimmed) is a command
        assertEquals("ls -la", CodeChat.directExecCommand("!ls -la"))
        assertEquals("git status", CodeChat.directExecCommand("!   git status"))
        assertEquals("a\nb", CodeChat.directExecCommand("!a\nb"))
        // NOT leading: an ordinary message, same rule as code.js's own test
        assertNull(CodeChat.directExecCommand("deploy! ship it"))
        assertNull(CodeChat.directExecCommand("ls !"))
        assertNull(CodeChat.directExecCommand(""))
        // a bare `!` (or only whitespace after it) is also an ordinary, empty message
        assertNull(CodeChat.directExecCommand("!"))
        assertNull(CodeChat.directExecCommand("!   "))
    }

    @Test fun directExecAllowedOnlyInThePersonalSpace() {
        assertTrue(CodeChat.directExecAllowed(session))
        assertTrue(CodeChat.directExecAllowed(session.copy(spaceId = "")), "an empty space_id is also personal, same as the server's own check")
        assertFalse(CodeChat.directExecAllowed(session.copy(spaceId = "sp1")), "a work-space session never offers the bypass")
        assertFalse(CodeChat.directExecAllowed(null))
    }

    @Test fun theArchiveShowsUntilTheSessionLoads() {
        val archive = listOf(UiMessage("m1", Role.USER, "Add slugify"), UiMessage("m2", Role.ASSISTANT, "Done."))
        val cs = ConversationState(conversation = conv("c1", channel = "code", category = "code"), messages = archive, hasMore = true)
        // loading (or failed, or gone): the conversation's own messages, never an empty screen
        assertEquals(archive, CodeChat.chatState(cs, OpenSession(session)).messages)
        assertEquals(archive, CodeChat.chatState(cs, OpenSession(session, loading = false, loadFailed = true)).messages)
        assertEquals(archive, CodeChat.chatState(cs, null).messages)
        // loaded: the session's turns, live
        val live = OpenSession(session.copy(status = "running"), loading = false,
            live = CodeLive(turns = listOf(CodeTurn(user = "Add slugify", text = "Wor"))))
        val st = CodeChat.chatState(cs, live)
        assertEquals(listOf("Add slugify", "Wor"), st.messages.map { it.text })
        assertTrue(st.busy)
        assertFalse(st.hasMore)
        assertTrue(st.messages.last().streaming)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class CodeChatOpenTest {
    @BeforeTest fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun tearDown() = Dispatchers.resetMain()

    @Test fun aRunnerThatDoesNotAnswerEndsTheSpinner() = runTest {
        val f = FakeCode().apply { sessionDelayMs = 10 * 60_000L }
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        assertTrue(vm.state.value.open!!.loading)
        advanceTimeBy(CodeViewModel.OPEN_TIMEOUT_MS + 1_000)
        runCurrent()
        val o = vm.state.value.open!!
        assertFalse(o.loading, "no spinner forever")
        assertTrue(o.loadFailed)
        assertFalse(CodeChat.canSend(o))
        // «Riprova»: the runner answers again
        f.sessionDelayMs = 0
        vm.open("s1")
        runCurrent()
        assertFalse(vm.state.value.open!!.loadFailed)
        vm.closeSession()
    }

    @Test fun leavingTheConversationStopsFollowingTheSession() = runTest {
        val f = FakeCode()
        val vm = CodeViewModel(f, { it.message ?: "?" })
        vm.open("s1")
        runCurrent()
        assertEquals(CodePage.SESSION, vm.state.value.page)
        vm.closeSession()
        assertNull(vm.state.value.open)
        assertEquals(CodePage.HOME, vm.state.value.page)
    }
}
