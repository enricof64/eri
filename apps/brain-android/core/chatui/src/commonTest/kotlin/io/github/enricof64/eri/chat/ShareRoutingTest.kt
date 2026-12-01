// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.share.AgentShortcutIds
import io.github.enricof64.eri.chat.share.QuickPlan
import io.github.enricof64.eri.chat.share.ShareDestination
import io.github.enricof64.eri.chat.share.ShareRouter
import io.github.enricof64.eri.chat.share.ShareTopic
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.TurnShare
import io.github.enricof64.eri.shared.share.ShareInput
import io.github.enricof64.eri.shared.share.ShareParser
import io.github.enricof64.eri.shared.share.SharedItemInfo
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional agents and content only.
class ShareRoutingTest {
    private val chef = ChatAgent(id = "chef", name = "ERI Chef", description = "Ricette e menu della settimana", emoji = "👨‍🍳")
    private val finance = ChatAgent(id = "fin", name = "ERI Finance", description = "Spese e budget")
    private val health = ChatAgent(id = "health", name = "ERI Health", description = "Salute, esami e visite")
    private val writer = ChatAgent(id = "w", name = "Scrittore", description = "Testi", lastUsedAt = 300.0)
    private val coder = ChatAgent(id = "c", name = "Coder", description = "Codice", lastUsedAt = 200.0)
    private val hidden = ChatAgent(id = "h", name = "Nascosto", hidden = true, lastUsedAt = 999.0)
    private val archived = ChatAgent(id = "a", name = "Archiviato", archived = true, lastUsedAt = 998.0)
    private val all = listOf(chef, finance, health, writer, coder, hidden, archived)

    private fun text(t: String, subject: String? = null) =
        ShareParser.parse(ShareInput(ShareParser.ACTION_SEND, "text/plain", t, subject, emptyList()))

    private fun file(name: String, mime: String, size: Long = 1000) =
        ShareParser.parse(ShareInput(ShareParser.ACTION_SEND, mime, null, null, listOf(SharedItemInfo("content://x/$name", name, mime, size))))

    @Test fun aRecipeLinkOrReelHintsAtTheChef() {
        assertEquals(setOf(ShareTopic.FOOD), ShareRouter.topics(text("https://www.instagram.com/reel/AbC123/")))
        assertEquals(setOf(ShareTopic.FOOD), ShareRouter.topics(text("Guarda questa ricetta: https://ricette.example.org/pasta")))
        val s = ShareRouter.suggestions(all, text("https://www.giallozafferano.it/ricetta/risotto"))
        assertEquals("chef", s.first().agent.id)
        assertTrue(s.first().hinted)
    }

    @Test fun aReceiptHintsAtFinanceAndALabReportAtHealth() {
        assertEquals("fin", ShareRouter.suggestions(all, file("scontrino_supermercato.jpg", "image/jpeg")).first().agent.id)
        assertEquals("health", ShareRouter.suggestions(all, file("Referto analisi sangue.pdf", "application/pdf")).first().agent.id)
        // a medical prescription is not a recipe
        assertEquals(setOf(ShareTopic.HEALTH), ShareRouter.topics(text("Ricetta medica del dottore")))
    }

    @Test fun withoutHintsTheRecentAgentsComeFirstAndHiddenOrArchivedNever() {
        val s = ShareRouter.suggestions(all, text("ciao"))
        assertEquals(listOf("w", "c"), s.take(2).map { it.agent.id })
        assertTrue(s.none { it.hinted })
        assertTrue(s.none { it.agent.id == "h" || it.agent.id == "a" })
        assertEquals(ShareRouter.SUGGESTED_MAX, s.size)
    }

    @Test fun oneTapSendsTheShareRightAwayNoteOrNot() {
        val p = text("https://example.org/article", subject = "Un articolo")
        val att = listOf(PendingAttachment("1", "content://me/shared/a.pdf", "a.pdf", "application/pdf", 10))
        val ask = ShareRouter.chatRequest(ShareDestination.AskEri, "riassumilo", p, "prof1", att)!!
        assertTrue(ask.send)
        assertNull(ask.agentId)
        assertEquals("prof1", ask.profileId)
        assertTrue(ask.text.startsWith("riassumilo") && "https://example.org/article" in ask.text)
        assertEquals(att, ask.attachments)
        assertEquals(TurnShare(), ask.share, "SPEC §165: every share turn carries the mark")
        // SPEC §165: no note is still one tap (the server's share rule says what to do)
        val agent = ShareRouter.chatRequest(ShareDestination.Agent("chef"), "  ", p, "prof1", emptyList())!!
        assertTrue(agent.send)
        assertEquals("chef", agent.agentId)
        val bare = ShareRouter.chatRequest(ShareDestination.AskEri, "", file("Screenshot_1.png", "image/png"), "prof1", att)!!
        assertTrue(bare.send && bare.text.isEmpty(), "a screenshot alone goes without any text")
        assertNull(ShareRouter.chatRequest(ShareDestination.SaveToBrain, "", p, "prof1", emptyList()))
    }

    @Test fun continueTheLastConversationOnlyForAskEri() {
        val p = text("guarda")
        assertEquals("c1", ShareRouter.chatRequest(ShareDestination.AskEri, "", p, "prof1", emptyList(), continueId = "c1")!!.conversationId)
        assertNull(ShareRouter.chatRequest(ShareDestination.AskEri, "", p, "prof1", emptyList())!!.conversationId)
        assertNull(ShareRouter.chatRequest(ShareDestination.Agent("chef"), "", p, "prof1", emptyList(), continueId = "c1")!!.conversationId,
            "an agent always gets a new chat")
        val ro = HistoryConversation(id = "r", readOnly = true)
        val arch = HistoryConversation(id = "a", archived = true)
        val ok = HistoryConversation(id = "ok", title = "Ieri")
        assertEquals("ok", ShareRouter.lastWritable(listOf(ro, arch, ok))?.id)
        assertNull(ShareRouter.lastWritable(listOf(ro)))
    }

    @Test fun theSharingAppsLabelIsCleanedAndCarried() {
        val p = ShareParser.parse(ShareInput(ShareParser.ACTION_SEND, "image/png", null, null,
            listOf(SharedItemInfo("content://x/s.png", "s.png", "image/png", 10)), from = "  Aurral\n[x] " + "y".repeat(100)))
        assertEquals(("Aurral x " + "y".repeat(100)).take(ShareParser.FROM_MAX), p.from)
        assertEquals(p.from, ShareRouter.chatRequest(ShareDestination.AskEri, "", p, "prof1", emptyList())!!.share?.from)
        assertNull(ShareParser.cleanFrom("  \n "))
    }

    @Test fun quickActionsOnTextGoStraightToTheApi() {
        val p = text("Comprare il regalo per Bob\nentro venerdì", subject = null)
        val mem = ShareRouter.quickPlan(ShareDestination.SaveToBrain, "", p) as QuickPlan.Memory
        assertTrue(mem.text.startsWith("Comprare il regalo per Bob"))
        val task = ShareRouter.quickPlan(ShareDestination.AddTask, "", p) as QuickPlan.Task
        assertEquals("Comprare il regalo per Bob", task.title)
        assertEquals("Comprare il regalo per Bob\nentro venerdì", task.description)
        // the note wins as title; a link stays in the description
        val link = ShareRouter.quickPlan(ShareDestination.AddTask, "Leggere l'articolo", text("https://example.org/a")) as QuickPlan.Task
        assertEquals("Leggere l'articolo", link.title)
        assertEquals("https://example.org/a", link.description)
    }

    @Test fun quickActionsWithFilesBecomeAnAssistTurnWithTheFiles() {
        val plan = ShareRouter.quickPlan(ShareDestination.SaveToBrain, "è la bolletta", file("bolletta.pdf", "application/pdf"))
        assertTrue(plan is QuickPlan.Assist && plan.text.startsWith("è la bolletta") && "ERI Brain" in plan.text)
        assertEquals(QuickPlan.Nothing, ShareRouter.quickPlan(ShareDestination.AddTask, "", ShareParser.parse(ShareInput("x", null, null, null, emptyList()))))
    }

    @Test fun shortcutIdsCarryProfileAndAgent() {
        val id = AgentShortcutIds.encode("prof-1", "agent|odd")
        assertEquals("prof-1" to "agent|odd", AgentShortcutIds.decode(id))
        assertNull(AgentShortcutIds.decode("other"))
        assertNull(AgentShortcutIds.decode("agent|nope"))
        assertNull(AgentShortcutIds.decode(null))
    }

    @Test fun recentAgentsForShortcutsAndWidget() {
        assertEquals(listOf("w", "c", "chef"), ShareRouter.recent(all, 3).map { it.id })
    }
}
