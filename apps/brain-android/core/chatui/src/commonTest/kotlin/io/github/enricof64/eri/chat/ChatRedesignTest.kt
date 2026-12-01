// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.AgentDot
import io.github.enricof64.eri.chat.agents.AgentKind
import io.github.enricof64.eri.chat.agents.AgentLook
import io.github.enricof64.eri.chat.conversation.AskCards
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.ui.chatOrbMode
import io.github.enricof64.eri.chat.ui.messageOrbMode
import io.github.enricof64.eri.chat.voice.VoiceModeLabel
import io.github.enricof64.eri.chat.voice.VoiceModeText
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.history.AskOption
import io.github.enricof64.eri.shared.history.AskQuestion
import io.github.enricof64.eri.shared.history.AskRequest
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.ui.components.OrbMode
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** ERI Chat redesign v1: agent looks, the steps pill, reply chips, orb states, voice mode texts. Fictional data. */
class ChatRedesignTest {

    @Test fun agentKindsFollowTheFamilyNamesThenTheEmoji() {
        assertEquals(AgentKind.ERI, AgentLook.kind(null))
        assertEquals(AgentKind.AGENDA, AgentLook.kind(ChatAgent("a", name = "ERI Agenda")))
        assertEquals(AgentKind.CHEF, AgentLook.kind(ChatAgent("c", name = "ERI Chef")))
        assertEquals(AgentKind.FINANCE, AgentLook.kind(ChatAgent("f", name = "ERI Finance")))
        assertEquals(AgentKind.HEALTH, AgentLook.kind(ChatAgent("h", name = "ERI Health")))
        assertEquals(AgentKind.MEDIA, AgentLook.kind(ChatAgent("m", name = "ERI media")))
        assertEquals(AgentKind.TAROT, AgentLook.kind(ChatAgent("t", name = "ERI Tarot")))
        assertEquals(AgentKind.MEDIA, AgentLook.kind(ChatAgent("x", name = "Cinema", emoji = "🎬")))
        // a word inside another word is not a match: «Agendina» is the user's own agent
        assertEquals(AgentKind.CUSTOM, AgentLook.kind(ChatAgent("y", name = "Agendina", emoji = "✨")))
    }

    @Test fun onlyTheFamilyAgentsHaveAColourDot() {
        assertEquals(AgentDot.AQUA, AgentLook.dot(AgentKind.AGENDA))
        assertEquals(AgentDot.AMBER, AgentLook.dot(AgentKind.CHEF))
        assertEquals(AgentDot.LILAC, AgentLook.dot(AgentKind.FINANCE))
        assertEquals(AgentDot.ROSE, AgentLook.dot(AgentKind.HEALTH))
        assertEquals(AgentDot.T2, AgentLook.dot(AgentKind.MEDIA))
        assertEquals(AgentDot.LILAC, AgentLook.dot(AgentKind.TAROT))
        assertNull(AgentLook.dot(AgentKind.CUSTOM))
        assertNull(AgentLook.dot(AgentKind.ERI))
    }

    @Test fun theTopBarTileShowsTheInitialWithoutTheEriPrefix() {
        assertEquals("M", AgentLook.initial(ChatAgent("m", name = "ERI media"), "ERI"))
        assertEquals("E", AgentLook.initial(null, "ERI"))
        assertEquals("C", AgentLook.initial(ChatAgent("c", name = "cucina"), "ERI"))
    }

    @Test fun theStepsPillCountsEveryStepAndAddsTheirTime() {
        val steps = listOf(
            ChatStep(id = "r1", kind = ChatStep.REASONING, status = "ok", ms = 2000.0, text = "…"),
            ChatStep(id = "t1", kind = ChatStep.TOOL, name = "media_search", status = "ok", ms = 400.0),
            ChatStep(id = "t2", kind = ChatStep.TOOL, name = "media_search", status = "ok", ms = 600.0),
            ChatStep(id = "x", kind = ChatStep.TEXT, text = " "),
            ChatStep(id = "c", kind = ChatStep.COMPACTION, status = "ok"),
            ChatStep(id = "a", kind = ChatStep.TOOL, name = StepTimeline.ASK_USER, status = "ok", ms = 21_000.0),
        )
        val s = StepTimeline.summary(steps)
        assertEquals(4, s.count, "blank texts and the compaction divider are not steps")
        assertEquals("24 s", s.duration)
        assertTrue(s.reasoned)
        assertTrue(s.asked)
        assertFalse(s.running)
        val hidden = StepTimeline.summary(steps, reasoning = false)
        assertEquals(3, hidden.count, "hidden reasoning is not counted")
        assertTrue(StepTimeline.summary(listOf(ChatStep(id = "t", kind = ChatStep.TOOL, status = "running"))).running)
        assertEquals("", StepTimeline.summary(listOf(ChatStep(id = "t", kind = ChatStep.TOOL))).duration)
    }

    private val one = AskRequest("ask_1", listOf(
        AskQuestion("Release", "Which one?", listOf(AskOption("Go with 1"), AskOption("The 2"), AskOption("A, B")))))

    @Test fun aSingleSimpleQuestionIsAnsweredWithOneChip() {
        assertTrue(AskCards.quickReply(one))
        val d = AskCards.pick(one, 0, "The 2")
        assertEquals("Release: The 2", AskCards.text(AskCards.answer(one, d)))
        val multi = AskRequest("ask_2", listOf(AskQuestion("Q", "?", listOf(AskOption("x")), multi = true)))
        assertFalse(AskCards.quickReply(multi))
        val other = AskRequest("ask_3", listOf(AskQuestion("Q", "?", listOf(AskOption("x")), allowOther = true)))
        assertTrue(AskCards.quickReply(other), "«Altro» is one more chip")
        val two = AskRequest("ask_4", listOf(AskQuestion("A", "?", listOf(AskOption("x"))), AskQuestion("B", "?", listOf(AskOption("y")))))
        assertFalse(AskCards.quickReply(two))
    }

    @Test fun theChosenChipIsReadBackFromTheReply() {
        assertEquals(mapOf(0 to setOf("The 2")), AskCards.picked(one, "Release: The 2"))
        assertEquals(mapOf(0 to setOf("A, B")), AskCards.picked(one, "Release: A, B"), "a label with a comma stays whole")
        assertEquals(emptyMap(), AskCards.picked(one, "something typed instead"))
        assertEquals(emptyMap(), AskCards.picked(one, null))
    }

    @Test fun theOrbFollowsTheTurn() {
        val q = UiMessage("u", Role.USER, "hi")
        assertEquals(OrbMode.IDLE, chatOrbMode(ConversationState(messages = listOf(q))))
        assertEquals(OrbMode.THINKING, chatOrbMode(ConversationState(messages = listOf(q, UiMessage("a", Role.ASSISTANT, "", streaming = true)), busy = true)))
        assertEquals(OrbMode.SPEAKING, chatOrbMode(ConversationState(messages = listOf(q, UiMessage("a", Role.ASSISTANT, "Hel", streaming = true)), busy = true)))
        assertEquals(OrbMode.ERROR, messageOrbMode(UiMessage("e", Role.ASSISTANT, "boom", isError = true)))
        assertEquals(OrbMode.IDLE, messageOrbMode(UiMessage("d", Role.ASSISTANT, "done")))
    }

    @Test fun theVoiceModeSaysWhatIsGoingOn() {
        assertEquals(VoiceModeLabel.CONNECTING, VoiceModeText.label(VoicePhase.IDLE, muted = false, starting = true))
        assertEquals(VoiceModeLabel.LISTENING, VoiceModeText.label(VoicePhase.LISTENING, muted = false, starting = false))
        assertEquals(VoiceModeLabel.MUTED, VoiceModeText.label(VoicePhase.LISTENING, muted = true, starting = false))
        assertEquals(VoiceModeLabel.SPEAKING, VoiceModeText.label(VoicePhase.SPEAKING, muted = true, starting = false), "ERI may speak while muted")
        assertEquals(VoiceModeLabel.THINKING, VoiceModeText.label(VoicePhase.CONFIRMING, muted = false, starting = false))
        assertEquals(VoiceModeLabel.READY, VoiceModeText.label(VoicePhase.IDLE, muted = false, starting = false))
        assertEquals("0:00", VoiceModeText.clock(400))
        assertEquals("1:07", VoiceModeText.clock(67_000))
        assertEquals("“What's on tomorrow?”", VoiceModeText.caption(VoiceModeLabel.LISTENING, "What's on tomorrow?", "", null, null))
        assertEquals("Searching…", VoiceModeText.caption(VoiceModeLabel.THINKING, "q", "", "Searching…", null))
        assertNull(VoiceModeText.caption(VoiceModeLabel.READY, "", "", null, null))
        val long = "word ".repeat(80).trim()
        val tail = VoiceModeText.caption(VoiceModeLabel.SPEAKING, "", long, null, null)!!
        assertTrue(tail.startsWith("…") && tail.length <= 182, "a long answer shows its latest words")
    }

    @Test fun theDrawerSegmentsMapOnTheCategories() {
        assertEquals(io.github.enricof64.eri.chat.ui.RecentsFilter.ALL, io.github.enricof64.eri.chat.ui.RecentsFilter.of(null))
        assertEquals(io.github.enricof64.eri.chat.ui.RecentsFilter.CHAT, io.github.enricof64.eri.chat.ui.RecentsFilter.of(io.github.enricof64.eri.shared.history.ChatCategory.CHAT))
        assertEquals(io.github.enricof64.eri.chat.ui.RecentsFilter.VOICE, io.github.enricof64.eri.chat.ui.RecentsFilter.of(io.github.enricof64.eri.shared.history.ChatCategory.ASSISTANT))
        assertEquals(io.github.enricof64.eri.chat.ui.RecentsFilter.CODE, io.github.enricof64.eri.chat.ui.RecentsFilter.of(io.github.enricof64.eri.shared.history.ChatCategory.CODE))
        assertNull(io.github.enricof64.eri.chat.ui.RecentsFilter.of(io.github.enricof64.eri.shared.history.ChatCategory.WHATSAPP), "other categories stay in the search filters")
        val r = io.github.enricof64.eri.chat.ui.RecentsFilter.Companion
        assertEquals(io.github.enricof64.eri.chat.ui.RecentsFilter.AGENTS, r.of(null, setOf("ag_chef")), "Agenti is lit while an agent filter is on")
        assertEquals(io.github.enricof64.eri.chat.ui.RecentsFilter.AGENTS, r.of(io.github.enricof64.eri.shared.history.ChatCategory.CHAT, setOf("ag_chef")))
        assertEquals(io.github.enricof64.eri.chat.ui.RecentsFilter.ALL, r.of(null, emptySet()))
        assertNull(io.github.enricof64.eri.chat.ui.RecentsFilter.AGENTS.category)
    }
}
