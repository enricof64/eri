// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

/**
 * What Work asks of ERI Chat when it lives in the same app (iOS: the chat tab of ERI Brain, SPEC 681.11; Android hands these to the
 * ERI Chat app with an Intent). Each call returns whether the request was taken; nothing here knows how the chat is drawn.
 */
interface WorkChatBridge {
    /** A new chat in project [projectId] (named [projectName]) of [spaceId], `project` (shared) or `private`, [draft] in its composer. */
    fun newChat(spaceId: String, projectId: String?, visibility: String, draft: String?): Boolean

    /** The conversation [conversationId], in [spaceId] when the screen knows it. */
    fun openChat(conversationId: String, spaceId: String?): Boolean

    /** ERI Code on a session; no session = the project's Code page, which the bridge may not have yet (false). */
    fun openCode(spaceId: String, projectId: String, sessionId: String?): Boolean
}

/**
 * [base] for everything but the chat requests, which go to [bridge] (null = none: the defaults answer «no app»). Written out member by
 * member (not `by base`): a delegated `@Composable` member is not something to rely on.
 */
class BridgedWorkHost(private val base: WorkHost, private val bridge: WorkChatBridge?) : WorkHost {
    override fun openWeb(url: String?, httpsOnly: Boolean) = base.openWeb(url, httpsOnly)

    override fun newChat(spaceId: String, projectId: String?, visibility: String, draft: String?): Boolean =
        bridge?.newChat(spaceId, projectId, visibility, draft) ?: base.newChat(spaceId, projectId, visibility, draft)

    override fun openChat(conversationId: String): Boolean = bridge?.openChat(conversationId, null) ?: base.openChat(conversationId)

    override fun openChat(conversationId: String, spaceId: String?): Boolean =
        bridge?.openChat(conversationId, spaceId) ?: base.openChat(conversationId, spaceId)

    override fun openCode(spaceId: String, projectId: String, sessionId: String?): Boolean =
        bridge?.openCode(spaceId, projectId, sessionId) ?: base.openCode(spaceId, projectId, sessionId)

    override fun ticketDrafts(profileId: String): TicketDrafts = base.ticketDrafts(profileId)

    @androidx.compose.runtime.Composable
    override fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit, onTooBig: (String) -> Unit): FilePicker? = base.rememberFilePicker(onPicked, onTooBig)

    override suspend fun openAttachment(name: String, mime: String, bytes: ByteArray): Boolean = base.openAttachment(name, mime, bytes)

    override fun closeAttachments() = base.closeAttachments()

    override fun decodeImage(bytes: ByteArray, maxSide: Int): androidx.compose.ui.graphics.ImageBitmap? = base.decodeImage(bytes, maxSide)

    override val files: (@androidx.compose.runtime.Composable (vm: WorkViewModel, projectId: String, rootName: String) -> Unit)? get() = base.files

    override val architecture: (@androidx.compose.runtime.Composable (html: String, key: Any, modifier: androidx.compose.ui.Modifier) -> Unit)? get() = base.architecture

    override val maps: (@androidx.compose.runtime.Composable (spaceId: String, projectId: String) -> Unit)? get() = base.maps
}
