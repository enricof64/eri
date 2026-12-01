// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatModelSource
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.shared.history.ImageModelInfo
import io.github.enricof64.eri.shared.history.ImageModelOffer
import io.github.enricof64.eri.shared.history.PaidUsage
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The composer's «Generate image» mode (SPEC §712): offered by the server, one message, an explicit parameter, a model from the list. */
@OptIn(ExperimentalCoroutinesApi::class)
class ImageModeTest {
    private val history = FakeHistory()
    private val sockets = mutableListOf<FakeSocket>()
    private var offer: () -> ImageModelOffer = { OFFER }

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private val source = object : ChatModelSource {
        override suspend fun chatModels() = emptyList<io.github.enricof64.eri.shared.history.CodeModelInfo>()
        override suspend fun imageModels() = offer()
        override suspend fun paidUsage(conversationId: String) = PaidUsage()
    }

    private fun vm(models: ChatModelSource? = source) = ConversationViewModel(
        source = history,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> FakeSocket().also { sockets += it; it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" },
        models = models,
    )

    private fun texts() = sockets.flatMap { it.sent }.filterIsInstance<ClientMessage.Text>()

    @Test fun theModeIsOffAndNotOfferedUntilTheServerSaysSo() = runTest {
        offer = { ImageModelOffer() }
        val v = vm()
        assertFalse(v.imageMode.value.offered)
        v.setImageMode(true)
        assertFalse(v.imageMode.value.on, "cannot be turned on when not offered")
        v.send("a lighthouse")
        assertNull(texts().single().mode)
        assertNull(vm(models = null).imageMode.value.offer.models.firstOrNull(), "no source: nothing offered")
    }

    @Test fun anErrorOrAnOldServerOffersNothing() = runTest {
        offer = { throw IllegalStateException("404") }
        assertFalse(vm().imageMode.value.offered)
    }

    @Test fun theMessageGoesOutWithTheExplicitModeAndModelThenTheModeTurnsOff() = runTest {
        val v = vm()
        assertTrue(v.imageMode.value.offered)
        v.setImageMode(true)
        v.selectImageModel("cloud-img")
        assertTrue(v.send("a purple lighthouse"))
        val m = texts().single()
        assertEquals(ClientMessage.Text.MODE_IMAGE, m.mode)
        assertEquals("cloud-img", m.imageModel)
        assertFalse(v.imageMode.value.active, "one message only: the «yes» to a paid model is an ordinary message")
        assertEquals("cloud-img", v.imageMode.value.picked, "the model picked is remembered")
        v.send("sì")
        assertNull(texts().last().mode); assertNull(texts().last().imageModel)
    }

    @Test fun withoutAPickTheDefaultModelIsNamed() = runTest {
        val v = vm()
        v.setImageMode(true)
        v.send("a lighthouse")
        assertEquals("local-image", texts().single().imageModel)
    }

    @Test fun aPickTheServerNoLongerListsIsIgnored() = runTest {
        val v = vm()
        v.selectImageModel("gpt-whatever")
        assertNull(v.imageMode.value.picked)
        assertEquals("local-image", v.imageMode.value.model?.id)
    }

    @Test fun aCardAnswerAndAnEditAreNeverAPicturePrompt() = runTest {
        val v = vm()
        v.setImageMode(true)
        v.send("") // nothing to send
        assertTrue(texts().isEmpty())
        assertTrue(v.imageMode.value.active, "an empty field does not consume the mode")
    }

    @Test fun attachmentsAndTheModeExcludeEachOther() = runTest {
        val v = vm()
        v.addAttachments(listOf(PendingAttachment("a1", "file:///x.png", "x.png", "image/png", 3)))
        v.setImageMode(true)
        assertFalse(v.imageMode.value.on, "not with a file in the composer")
        v.removeAttachment("a1")
        v.setImageMode(true)
        assertTrue(v.imageMode.value.on)
        v.addAttachments(listOf(PendingAttachment("a2", "file:///y.png", "y.png", "image/png", 3)))
        assertFalse(v.imageMode.value.active, "adding a file leaves the mode")
    }

    @Test fun deepSearchAndTheImageModeExcludeEachOther() = runTest {
        val v = vm()
        v.setDeepSearch(true)
        v.setImageMode(true)
        assertFalse(v.deepSearch.value)
        v.setDeepSearch(true)
        assertFalse(v.imageMode.value.active)
    }

    @Test fun anotherChatStartsWithTheModeOff() = runTest {
        val v = vm()
        v.setImageMode(true)
        v.newChat()
        assertFalse(v.imageMode.value.active)
    }

    @Test fun theOfferParsesFromTheServersJson() {
        val o = BrainJson.decodeFromString(ImageModelOffer.serializer(),
            """{"enabled":true,"default":"local-image","models":[{"id":"local-image","label":"local-image","paid":false,"default":true},{"id":"c","label":"c","paid":true,"default":false}],"x":1}""")
        assertTrue(o.offered)
        assertEquals(listOf(false, true), o.models.map { it.paid })
        assertTrue(o.models[0].isDefault)
        assertFalse(BrainJson.decodeFromString(ImageModelOffer.serializer(), """{"enabled":false,"default":"","models":[]}""").offered)
    }

    private companion object {
        val OFFER = ImageModelOffer(true, "local-image", listOf(
            ImageModelInfo("local-image", "local-image", paid = false, isDefault = true),
            ImageModelInfo("cloud-img", "cloud-img", paid = true)))
    }
}
