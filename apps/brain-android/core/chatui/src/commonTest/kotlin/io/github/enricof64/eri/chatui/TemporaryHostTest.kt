package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chatui.composer.ComposerTools
import io.github.enricof64.eri.chatui.composer.PickKind
import io.github.enricof64.eri.chatui.composer.PickResult
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §713, plan B6: on the shared pane's host, what the pane calls goes to the temporary view model while it is up. Invented data. */
@OptIn(ExperimentalCoroutinesApi::class)
class TemporaryHostTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private fun att(id: String) = PendingAttachment(id, "path-$id", "$id.txt", "text/plain", 5)

    private inner class Tools : ComposerTools {
        override val canPickPhotos = true
        override val canTakePhoto = true
        override val canPickFiles = true
        override fun pickPhotos(max: Int, onResult: (PickResult) -> Unit) = onResult(PickResult.Picked(listOf(att("p"))))
        override fun takePhoto(onResult: (PickResult) -> Unit) = onResult(PickResult.Cancelled)
        override fun pickFiles(max: Int, onResult: (PickResult) -> Unit) = onResult(PickResult.Picked(listOf(att("f"))))
        override suspend fun read(a: PendingAttachment) = AttachmentBytes(a.name, a.mime, ByteArray(0))
        override fun release(items: List<PendingAttachment>) = Unit
    }

    private fun TestScope.host() = ChatHost(
        backend = FixtureChatBackend(pieceDelayMs = 0), scope = scope, hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost", tools = Tools(), newTurnId = { "t1" })

    @Test fun the_pane_acts_on_the_temporary_view_model_while_it_is_up_and_the_normal_one_after() = runTest {
        val h = host()
        h.pick(PickKind.FILES)
        assertEquals(listOf("f"), h.conv.attachments.value.map { it.id })       // a normal chat: the person's
        h.conv._attachments.value = emptyList()
        h.startTemporaryChat()
        val t = h.conv.temporaryVm.value!!
        assertTrue(t.temporaryMode)
        h.pick(PickKind.PHOTOS)
        assertEquals(listOf("p"), t.attachments.value.map { it.id }, "the picked photo went to the temporary chat")
        assertTrue(h.conv.attachments.value.isEmpty(), "and not to the person's chat")
        h.removeAttachment("p")
        assertTrue(t.attachments.value.isEmpty())
        h.closeTemporaryChat()
        assertNull(h.conv.temporaryVm.value)
        h.pick(PickKind.FILES)                                                   // back on the person's chat
        assertEquals(listOf("f"), h.conv.attachments.value.map { it.id })
    }

    @Test fun starting_a_temporary_chat_does_not_start_the_old_module() = runTest {
        val h = host()
        h.startTemporaryChat()
        assertNull(h.temporary.value, "the old chat/temporary controller must not be used any more (dismissed in B9)")
    }
}
