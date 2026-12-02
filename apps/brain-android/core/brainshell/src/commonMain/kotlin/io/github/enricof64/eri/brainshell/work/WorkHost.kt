// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.runtime.Composable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import io.github.enricof64.eri.shared.work.TicketDraftSnapshot

/**
 * What only the platform can do for the Lavoro screens (SPEC 620): other apps, the pickers, the files on the phone, the locked
 * web view of the architecture diagram, the maps. Every default is «the platform has none», and the screen leaves that out
 * (no «Aggiungi» without a picker, no Architettura tab without a web view): Android's ERI Brain gives its own
 * (`AndroidWorkHost`), the app of iOS gives none yet.
 */
interface WorkHost {
    /** Opens [url] in the browser. [httpsOnly]: a plain `http://` address is not opened (the links the server sends for the settings). */
    fun openWeb(url: String?, httpsOnly: Boolean = false) {}

    /** A new ERI Chat in [projectId] of [spaceId], [visibility] `project` or `private`, with [draft] in the composer; false = no ERI Chat to open. */
    fun newChat(spaceId: String, projectId: String?, visibility: String, draft: String?): Boolean = false

    /** The conversation [conversationId] in ERI Chat. */
    fun openChat(conversationId: String): Boolean = false

    /** [openChat] when the chat's space is known (a project's chats): a platform whose chats are space-bound uses it; the default ignores it. */
    fun openChat(conversationId: String, spaceId: String?): Boolean = openChat(conversationId)

    /** ERI Code on the project, on [sessionId] when there is one. */
    fun openCode(spaceId: String, projectId: String, sessionId: String? = null): Boolean = false

    /** The «Nuovo ticket» drafts of [profileId] (ticket #46). */
    fun ticketDrafts(profileId: String): TicketDrafts = MemoryTicketDrafts

    /** The photo, camera and file pickers behind one small menu; null = the platform has none (the screens hide the buttons). */
    @Composable
    fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit, onTooBig: (String) -> Unit): FilePicker? = null

    /** Hands a ticket's file to another app (a copy in the cache, gone with [closeAttachments]); false = no app can open it. */
    suspend fun openAttachment(name: String, mime: String, bytes: ByteArray): Boolean = false

    /** The ticket was closed: forget the copies made by [openAttachment]. */
    fun closeAttachments() {}

    /** A raster picture decoded down to [maxSide] on its long side; null = it cannot be decoded. */
    fun decodeImage(bytes: ByteArray, maxSide: Int): ImageBitmap? = null

    /** «File» of a project (SPEC §147): the read-only browser of its local folder; null = no File tab. */
    val files: (@Composable (vm: WorkViewModel, projectId: String, rootName: String) -> Unit)? get() = null

    /** The locked web view that draws the architecture diagram (data/blob only); null = no Architettura tab. */
    val architecture: (@Composable (html: String, key: Any, modifier: Modifier) -> Unit)? get() = null

    /** The «Wiki» tab of a project (the native wiki, SPEC §806 W10): the section of [projectId]'s wiki; null = no tab (the platform does not host it). */
    val wiki: (@Composable (spaceId: String, projectId: String) -> Unit)? get() = null

    /** True while the platform hosts the wiki AND the server has it on (the flag is read once, the last answer is kept offline): only then the tab shows. */
    @Composable
    fun wikiAvailable(): Boolean = false

    /** The «Mappe» tab of a project (the pane of ERI Chat, its map in the locked web view); null = no tab. */
    val maps: (@Composable (spaceId: String, projectId: String) -> Unit)? get() = null

    /**
     * Sharing of ONE project with a person (the «Membri» tab's «Add member…»): the same host as the chat's shared folders
     * ([io.github.enricof64.eri.chat.ui.ProjectSharing], routes `/v1/history/projects/{id}/shares`, which take the Brain project
     * id and write the project's members). null = the platform offers no sharing.
     */
    val projectSharing: io.github.enricof64.eri.chat.ui.ProjectSharing? get() = null
}

/** The platform gives nothing (the default of [LocalWorkHost]). */
object NoWorkHost : WorkHost

val LocalWorkHost = staticCompositionLocalOf<WorkHost> { NoWorkHost }

/** The «Nuovo ticket» draft on the device (ticket #46): one entry per [io.github.enricof64.eri.shared.work.TicketDraftRules.key]. Never throws. */
interface TicketDrafts {
    fun load(key: String): TicketDraftSnapshot?

    /** A blank draft is removed rather than stored. */
    fun save(key: String, draft: TicketDraftSnapshot)

    fun clear(key: String)
}

/** Drafts kept while the app runs (a platform without storage of its own). */
object MemoryTicketDrafts : TicketDrafts {
    private val drafts = mutableMapOf<String, TicketDraftSnapshot>()
    override fun load(key: String): TicketDraftSnapshot? = drafts[key]
    override fun save(key: String, draft: TicketDraftSnapshot) {
        if (io.github.enricof64.eri.shared.work.TicketDraftRules.isBlank(draft)) drafts.remove(key) else drafts[key] = draft
    }
    override fun clear(key: String) { drafts.remove(key) }
}

/** The pickers behind one small menu: [choose] opens it, [Menu] draws it (put it once in the screen that picks). */
class FilePicker(private val show: () -> Unit, private val menu: @Composable () -> Unit) {
    fun choose() = show()

    @Composable
    fun Menu() = menu()
}
