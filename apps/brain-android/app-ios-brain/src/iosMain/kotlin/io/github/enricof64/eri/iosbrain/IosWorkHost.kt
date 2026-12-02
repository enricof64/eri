// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosbrain

import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.brainshell.work.WorkFilesTab
import io.github.enricof64.eri.brainshell.work.WorkHost
import io.github.enricof64.eri.brainshell.work.WorkViewModel
import io.github.enricof64.eri.chatui.artifacts.ArtifactSurfaceSpec
import io.github.enricof64.eri.chatui.ios.artifacts.IosArtifactPlatform
import io.github.enricof64.eri.ui.theme.BrainTheme
import platform.Foundation.NSURL
import platform.UIKit.UIApplication

/**
 * What the Lavoro screens ask of iOS (SPEC 681). Slices 1 and 4 give the browser, the architecture web view and the file tab: an http(s) address is opened in Safari
 * (`httpsOnly` = the links the server sends for the settings). Chats, ERI Code, file pickers, attachments and the Mappe tab stay
 * at the defaults of [WorkHost] («the platform has none»: the screens hide or refuse them) until their own slices.
 */
class IosWorkHost(private val repository: io.github.enricof64.eri.shared.BrainRepository? = null) : WorkHost {
    private val artifacts = IosArtifactPlatform()

    /** «Add member…» of the Membri tab: the same host as ERI Chat's shared folders (routes `/v1/history/projects/{id}/shares`). */
    override val projectSharing: io.github.enricof64.eri.chat.ui.ProjectSharing? by lazy {
        repository?.let { r ->
            io.github.enricof64.eri.chat.ui.ProjectSharing(
                kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.Main),
                { r.sharedFolders() }, { r.history().info().sharedFolders })
        }
    }

    /**
     * SPEC 681.7: the architecture diagram in the same sandboxed WKWebView as the chat's artifacts (`ArtifactSandbox`: JavaScript on,
     * every request refused except the document itself, no storage, no cookies, no windows, no bridge). The type `architecture`
     * attaches no card channel. A web content process that dies leaves the tab blank, never reloaded by itself.
     */
    override val architecture: (@Composable (html: String, key: Any, modifier: Modifier) -> Unit) = { html, key, modifier ->
        artifacts.Surface(
            ArtifactSurfaceSpec(html = html, documentKey = key, artifactType = "architecture", background = BrainTheme.colors.bg,
                onRendererGone = {}, onSandboxFailed = {}),
            modifier,
        )
    }

    /** SPEC 681.8: photos, camera and files for a new ticket, a comment and a ticket's attachments. */
    @Composable
    override fun rememberFilePicker(onPicked: (List<io.github.enricof64.eri.brainshell.work.PickedFile>) -> Unit, onTooBig: (String) -> Unit): io.github.enricof64.eri.brainshell.work.FilePicker =
        rememberIosFilePicker(onPicked, onTooBig)

    /** The share sheet (Open in…, Save to Files, AirDrop) on a copy that the sheet deletes when it closes. */
    override suspend fun openAttachment(name: String, mime: String, bytes: ByteArray): Boolean {
        artifacts.shareFile(io.github.enricof64.eri.shared.history.CodeFiles.safeName(name), mime, bytes)
        return true
    }

    override fun decodeImage(bytes: ByteArray, maxSide: Int) = decodeIosImage(bytes, maxSide)

    /** The project's folder on the server, read-only; «Download» opens the share sheet (Save to Files, AirDrop, open in…). */
    override val files: (@Composable (vm: WorkViewModel, projectId: String, rootName: String) -> Unit) = { vm, pid, name ->
        WorkFilesTab(vm, pid, name) { fileName, mime, bytes -> artifacts.shareFile(fileName, mime, bytes) }
    }

    override fun openWeb(url: String?, httpsOnly: Boolean) {
        val u = url?.trim().orEmpty()
        val ok = u.startsWith("https://", ignoreCase = true) || (!httpsOnly && u.startsWith("http://", ignoreCase = true))
        if (!ok) return
        val target = NSURL.URLWithString(u) ?: return
        UIApplication.sharedApplication.openURL(target, emptyMap<Any?, Any?>(), null)
    }
}
