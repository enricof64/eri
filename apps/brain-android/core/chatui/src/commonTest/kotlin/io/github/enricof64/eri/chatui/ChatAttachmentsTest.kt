// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.AttachmentRules
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chatui.composer.AttachmentNotice
import io.github.enricof64.eri.chatui.composer.ComposerTools
import io.github.enricof64.eri.chatui.composer.PickKind
import io.github.enricof64.eri.chatui.composer.PickResult
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class ChatAttachmentsTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private class Tools(val next: PickResult = PickResult.Cancelled) : ComposerTools {
        val released = mutableListOf<String>()
        var asked: PickKind? = null
        var room = -1
        override val canPickPhotos = true
        override val canTakePhoto = true
        override val canPickFiles = true
        override fun pickPhotos(max: Int, onResult: (PickResult) -> Unit) { asked = PickKind.PHOTOS; room = max; onResult(next) }
        override fun takePhoto(onResult: (PickResult) -> Unit) { asked = PickKind.CAMERA; onResult(next) }
        override fun pickFiles(max: Int, onResult: (PickResult) -> Unit) { asked = PickKind.FILES; room = max; onResult(next) }
        override suspend fun read(a: PendingAttachment) = AttachmentBytes(a.name, a.mime, a.uri.encodeToByteArray())
        override fun release(items: List<PendingAttachment>) { released += items.map { it.id } }
    }

    private class Recording(val sent: MutableList<ClientMessage>) : ChatBackend by FixtureChatBackend(pieceDelayMs = 0) {
        private val inner = FixtureChatBackend(pieceDelayMs = 0)
        override suspend fun connect(hello: ClientMessage.Hello): AssistTransport {
            val t = inner.connect(hello)
            return object : AssistTransport by t { override suspend fun send(message: ClientMessage) { sent += message; t.send(message) } }
        }
    }

    private fun att(id: String, mime: String = "text/plain", size: Long = 5) = PendingAttachment(id, "path-$id", "$id.txt", mime, size)

    private fun TestScope.controller(tools: ComposerTools, sent: MutableList<ClientMessage>) = ChatHost(
        backend = Recording(sent), scope = scope, hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost", tools = tools, newTurnId = { "t1" },
    )

    @Test fun pickedItemsBecomeChipsAndAreRemovable() = runTest {
        val tools = Tools(PickResult.Picked(listOf(att("a"), att("b"))))
        val c = controller(tools, mutableListOf())
        c.pick(PickKind.FILES)
        assertEquals(listOf("a", "b"), c.attachments.value.map { it.id })
        assertEquals(PickKind.FILES, tools.asked)
        assertEquals(5, tools.room)
        c.removeAttachment("a")
        assertEquals(listOf("b"), c.attachments.value.map { it.id })
        assertEquals(listOf("a"), tools.released)
    }

    @Test fun theRoomLeftShrinksAsItemsAreAdded() = runTest {
        val tools = Tools(PickResult.Picked(listOf(att("a"), att("b"))))
        val c = controller(tools, mutableListOf())
        c.pick(PickKind.PHOTOS)
        c.pick(PickKind.PHOTOS)
        assertEquals(3, tools.room)
    }

    @Test fun aSixthFileIsRefusedWithANoticeAndItsCopyReleased() = runTest {
        val tools = Tools(PickResult.Picked((1..4).map { att("n$it") }))
        val c = controller(tools, mutableListOf())
        val notices = mutableListOf<AttachmentNotice>()
        scope.launch { c.attachmentNotices.toList(notices) }
        advanceUntilIdle()
        c.addAttachments((1..3).map { att("o$it") })
        c.addAttachments(listOf(att("x"), att("y"), att("z")))
        advanceUntilIdle()
        assertEquals(5, c.attachments.value.size)
        assertEquals(listOf(AttachmentNotice.TOO_MANY), notices)
        assertEquals(listOf("z"), tools.released)
    }

    @Test fun anOversizeFileGetsTheTooBigNotice() = runTest {
        val c = controller(Tools(), mutableListOf())
        val notices = mutableListOf<AttachmentNotice>()
        scope.launch { c.attachmentNotices.toList(notices) }
        advanceUntilIdle()
        c.addAttachments(listOf(att("huge", size = AttachmentRules.MAX_BYTES + 1)))
        advanceUntilIdle()
        assertTrue(c.attachments.value.isEmpty())
        assertEquals(listOf(AttachmentNotice.TOO_BIG), notices)
    }

    @Test fun cameraDeniedAndFailedHaveTheirNotices() = runTest {
        val notices = mutableListOf<AttachmentNotice>()
        val denied = controller(Tools(PickResult.CameraDenied), mutableListOf())
        val failed = controller(Tools(PickResult.Failed), mutableListOf())
        scope.launch { denied.attachmentNotices.toList(notices) }
        scope.launch { failed.attachmentNotices.toList(notices) }
        advanceUntilIdle()
        denied.pick(PickKind.CAMERA); failed.pick(PickKind.FILES)
        advanceUntilIdle()
        assertEquals(listOf(AttachmentNotice.CAMERA_DENIED, AttachmentNotice.FAILED), notices)
    }

    @Test fun sendingPutsTheFilesBeforeTheTextAndShowsThemInTheBubble() = runTest {
        val sent = mutableListOf<ClientMessage>()
        val c = controller(Tools(), sent)
        c.newChat()
        c.addAttachments(listOf(att("a"), att("b", mime = "image/jpeg")))
        assertTrue(c.send("look at these"))
        // the bubble shows them at once (the stored page that replaces it later carries them from the server)
        val user = c.state.value.conversation.messages.first()
        assertEquals(listOf("a.txt", "b.txt"), user.attachments.map { it.name })
        assertEquals(listOf("file", "image"), user.attachments.map { it.kind })
        advanceUntilIdle()
        assertEquals(listOf("file", "file", "text"), sent.map { when (it) { is ClientMessage.File -> "file"; is ClientMessage.Text -> "text"; else -> "other" } })
        assertEquals("a.txt", (sent[0] as ClientMessage.File).name)
        assertEquals("t1", (sent[2] as ClientMessage.Text).turnId)
        assertTrue(c.attachments.value.isEmpty(), "cleared once sent")
        assertEquals(listOf("a", "b"), (c.tools as Tools).released)
    }

    @Test fun aMessageWithOnlyFilesCanBeSent() = runTest {
        val sent = mutableListOf<ClientMessage>()
        val c = controller(Tools(), sent)
        c.newChat()
        assertFalse(c.send("  "), "nothing to send")
        c.addAttachments(listOf(att("a")))
        assertTrue(c.send("  "))
        advanceUntilIdle()
        assertIs<ClientMessage.Text>(sent.last())
        assertEquals("", (sent.last() as ClientMessage.Text).text)
    }
}
