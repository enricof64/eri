// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.ModelThinking
import io.github.enricof64.eri.shared.history.Snippet
import io.github.enricof64.eri.shared.history.SnippetPart
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.parseChatMarkdown
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class HistoryModelsTest {

    @Test fun questionCardOnMessagesAndInDoneAndTheAnswerOnText() {
        val m = BrainJson.decodeFromString(io.github.enricof64.eri.shared.history.HistoryMessage.serializer(),
            """{"id":"m2","role":"assistant","content":"Two questions","ask":{"id":"ask_1","questions":[
               {"title":"Size","question":"Which size?","options":[{"label":"S","description":"small"},{"label":"L"}],
                "allow_other":false,"multi":false,"future":true}]}}""")
        val q = m.ask!!.questions.single()
        assertEquals("ask_1", m.ask!!.id)
        assertEquals(listOf("S", "L"), q.options.map { it.label })
        assertFalse(q.allowOther)
        val done = WsCodec.decodeServer("""{"type":"done","turn_id":"t","ask":{"id":"ask_1","questions":[]}}""") as ServerMessage.Done
        assertEquals("ask_1", done.ask?.id)
        val sent = WsCodec.encode(ClientMessage.Text("t2", "Size: S", "c1",
            askAnswer = io.github.enricof64.eri.shared.history.AskAnswer("ask_1", listOf(io.github.enricof64.eri.shared.history.AskAnswerItem("Size", listOf("S"))))))
        assertTrue("\"ask_answer\":{\"ask_id\":\"ask_1\"" in sent, sent)
        // a plain text turn sends no ask_answer at all
        assertFalse("ask_answer" in WsCodec.encode(ClientMessage.Text("t3", "hi")))
    }

    @Test fun categoryFromServerOrFromChannelOnOlderServers() {
        val newer = BrainJson.decodeFromString(HistoryConversation.serializer(), """{"id":"c","channel":"assist","category":"chat"}""")
        assertEquals(ChatCategory.CHAT, newer.effectiveCategory)
        fun cat(json: String) = BrainJson.decodeFromString(HistoryConversation.serializer(), json).effectiveCategory
        assertEquals(ChatCategory.CHAT, cat("""{"id":"c","channel":"app"}"""))
        assertEquals(ChatCategory.CHAT, cat("""{"id":"c","channel":"chat"}"""))
        assertEquals(ChatCategory.ASSISTANT, cat("""{"id":"c","channel":"assist"}"""))
        assertEquals(ChatCategory.ASSISTANT, cat("""{"id":"c","channel":"voice"}"""))
        assertEquals(ChatCategory.WHATSAPP, cat("""{"id":"c","channel":"whatsapp"}"""))
        assertEquals(ChatCategory.API, cat("""{"id":"c","channel":"api"}"""))
        assertEquals(ChatCategory.CODE, cat("""{"id":"c","channel":"code"}"""))
        val code = BrainJson.decodeFromString(HistoryConversation.serializer(),
            """{"id":"c","channel":"code","category":"code","code":{"session_id":"s","path":"/srv/repos/acme-care/","mode":"worktree"}}""")
        assertEquals(ChatCategory.CODE, code.effectiveCategory)
        assertEquals("acme-care", code.code?.project)
        assertEquals("acme-care", io.github.enricof64.eri.shared.history.CodeLink(path = "example-user/acme-care").project)
        assertEquals(null, io.github.enricof64.eri.shared.history.CodeLink(path = " ").project)
        assertEquals(ChatCategory.SECRETARY, cat("""{"id":"c","channel":"whatsapp","contact":{"name":"Bob"}}"""))
    }

    @Test fun pageWithSiblingsAndUnknownFieldsDecodes() {
        val json = """{"conversation":{"id":"c1","title":"Trip","channel":"chat","owner":"family","shared":true,"future":1},
            "messages":[{"id":"m1","role":"user","content":"hi","seq":1},
                        {"id":"m3","parent_id":"m1","role":"assistant","content":"yo","seq":3,"tools":["ask_brain"],
                         "siblings":{"ids":["m2","m3"],"index":1}}],"has_more":true,"next_before_seq":1}"""
        val p = BrainJson.decodeFromString(ConversationPage.serializer(), json)
        assertTrue(p.conversation.shared)
        assertEquals("2/2", p.messages[1].siblings?.label)
        assertEquals("m2", p.messages[1].siblings?.previous)
        assertEquals(null, p.messages[1].siblings?.next)
        assertEquals(listOf("ask_brain"), p.messages[1].tools)
    }

    @Test fun snippetKeepsOnlyMarkAndUnescapes() {
        val parts = Snippet.parse("we &lt;b&gt;planted&lt;/b&gt; <mark>tomatoes</mark> &amp; <mark>basil</mark>")
        assertEquals(
            listOf(SnippetPart("we <b>planted</b> ", false), SnippetPart("tomatoes", true), SnippetPart(" & ", false), SnippetPart("basil", true)),
            parts,
        )
        assertEquals("a 'b' é", Snippet.plain("a &#39;b&#x27; &#233;"))
    }

    @Test fun helloAndTextCarryHistoryFieldsOnlyWhenSet() {
        val hello = WsCodec.encode(ClientMessage.Hello(deviceId = "d", appVersion = "1", client = "chat"))
        assertTrue("\"client\":\"chat\"" in hello, hello)
        assertFalse("conversation_id" in hello, "null fields are omitted: $hello")
        val text = WsCodec.encode(ClientMessage.Text("t", "q", conversationId = "c1", parentId = "root", model = "m"))
        assertTrue("\"conversation_id\":\"c1\"" in text && "\"parent_id\":\"root\"" in text && "\"model\":\"m\"" in text, text)
        val plain = WsCodec.encode(ClientMessage.Text("t", "q"))
        assertFalse("parent_id" in plain || "model" in plain, plain)
        assertEquals("""{"type":"end_session"}""", WsCodec.encode(ClientMessage.EndSession))
    }

    @Test fun doneAndReadyCarryConversationIds() {
        val done = WsCodec.decodeServer("""{"type":"done","turn_id":"t","conversation_id":"c1","message_id":"m1","timings":{}}""")
        assertEquals(ServerMessage.Done("t", conversationId = "c1", messageId = "m1", timings = io.github.enricof64.eri.shared.model.Timings()), done)
        val ready = WsCodec.decodeServer("""{"type":"ready","session_id":"s","conversation_id":"c1"}""") as ServerMessage.Ready
        assertEquals("c1", ready.conversationId)
        assertEquals(ServerMessage.SessionEnded(true), WsCodec.decodeServer("""{"type":"session_ended","memory_queued":true}"""))
    }

    @Test fun chatMarkdownHasTablesCodeLanguageAndLineBreaks() {
        val b = parseChatMarkdown(
            """
            First line
            second line

            ```kotlin
            val x = 1
            ```
            | Plant | Water |
            |:--|--:|
            | Basil | daily |
            | Sage \| thyme | weekly |
            """.trimIndent(),
        )
        assertEquals(MdBlock.Para("First line\nsecond line"), b[0])
        assertEquals(MdBlock.Code("val x = 1", "kotlin"), b[1])
        assertEquals(MdBlock.Table(listOf("Plant", "Water"), listOf(listOf("Basil", "daily"), listOf("Sage | thyme", "weekly"))), b[2])
    }

    @Test fun codeModelListWithAutoCapabilities() {
        val json = """{"results":[],"defaults":{},"auto":{"supports_thinking":true,"reasoning_levels":["low","high"],"default_reasoning_level":"high"}}"""
        val list = BrainJson.decodeFromString(CodeModelList.serializer(), json)
        assertEquals(true, list.auto?.supportsThinking)
        assertEquals(listOf("low", "high"), list.auto?.reasoningLevels)
        assertEquals("high", list.auto?.defaultReasoningLevel)

        val oldJson = """{"results":[],"defaults":{}}"""
        val oldList = BrainJson.decodeFromString(CodeModelList.serializer(), oldJson)
        assertEquals(null, oldList.auto, "older server: no auto")
    }

    @Test fun chatPrefsWithIronicTone() {
        val json = """{"show_thinking":true,"ironic_tone":true}"""
        val prefs = BrainJson.decodeFromString(ChatPrefs.serializer(), json)
        assertEquals(true, prefs.showThinking)
        assertEquals(true, prefs.ironicTone)

        val oldJson = """{"show_thinking":true}"""
        val oldPrefs = BrainJson.decodeFromString(ChatPrefs.serializer(), oldJson)
        assertEquals(null, oldPrefs.ironicTone, "older server: no ironic_tone")
    }

    @Test fun replyToIsReadFromHistoryAndSentOnlyWhenSet() {
        val json = BrainJson
        val m = json.decodeFromString(io.github.enricof64.eri.shared.history.HistoryMessage.serializer(),
            """{"id":"m1","role":"user","content":"yes","reply_to":{"id":"m0","role":"assistant","name":"","excerpt":"Shall I?"}}""")
        assertEquals(io.github.enricof64.eri.shared.history.ReplyRef(id = "m0", role = "assistant", excerpt = "Shall I?"), m.replyTo)
        val ext = json.decodeFromString(io.github.enricof64.eri.shared.history.HistoryMessage.serializer(),
            """{"id":"m2","role":"user","content":"ok","reply_to":{"role":"user","excerpt":"see you at 8","external":true}}""")
        assertEquals(true, ext.replyTo?.external)
        assertEquals(null, ext.replyTo?.id)
        assertEquals(null, json.decodeFromString(io.github.enricof64.eri.shared.history.HistoryMessage.serializer(), """{"id":"m3","role":"user"}""").replyTo)
        assertTrue("\"reply_to\":\"m0\"" in WsCodec.encode(ClientMessage.Text("t", "yes", conversationId = "c1", replyTo = "m0")))
        assertFalse("reply_to" in WsCodec.encode(ClientMessage.Text("t", "yes", conversationId = "c1")))
    }
}
