// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.work

import androidx.compose.runtime.Composable
import android.content.Context
import io.github.enricof64.eri.brainshell.work.WorkErrorTexts
import io.github.enricof64.eri.brainshell.work.WorkViewModel
import io.github.enricof64.eri.brainshell.work.rememberWorkErrorTexts
import io.github.enricof64.eri.ui.components.FileDownloads
import io.github.enricof64.eri.shared.history.CodeFileEntry
import io.github.enricof64.eri.shared.history.CodeFiles
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.FileBrowser
import io.github.enricof64.eri.ui.components.FileBrowserLabels
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/**
 * «File» of a project (SPEC §147): its local folder on the server, read-only,
 * as on the web. The server decides who may look (whoever sees the project)
 * and what may be served; «Scarica» streams the file into the phone's
 * Downloads (MediaStore), like a shared file of ERI Code (§137).
 */
@Composable
fun ProjectFilesTab(vm: WorkViewModel, pid: String, rootName: String) {
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val errors = rememberWorkErrorTexts()
    val savedText = stringResource(Res.string.work_files_saved)
    val src = CodeFiles.project(pid)
    val labels = fileBrowserLabels()
    if (src == null) return
    FileBrowser(
        key = pid,
        rootName = rootName,
        labels = labels,
        load = { path, folder -> vm.codeApi().files(src.copy(folder = folder), path) },
        preview = { e, folder -> vm.codeApi().filePreview(src.copy(folder = folder), e.path) },
        download = { e, folder -> saveFile(ctx, vm, e, savedText, errors) { api, sink -> api.downloadFile(src.copy(folder = folder), e.path, sink) } },
        errorText = errors::file,
    )
}

private suspend fun saveFile(
    ctx: Context, vm: WorkViewModel, e: CodeFileEntry, savedText: String, errors: WorkErrorTexts,
    fetch: suspend (io.github.enricof64.eri.shared.net.CodeApi, suspend (ByteArray, Int) -> Unit) -> Long,
) {
    try {
        val api = vm.codeApi()
        val uri = FileDownloads.save(ctx, e.name, e.mime) { out -> fetch(api) { b, n -> out.write(b, 0, n) } }
        vm.tell(savedText.replace("%1\$s", CodeFiles.safeName(e.name)))
        FileDownloads.open(ctx, e.name, e.mime, uri)
    } catch (x: kotlinx.coroutines.CancellationException) {
        throw x
    } catch (x: Throwable) {
        vm.tell(errors.file(x))
    }
}

@Composable
fun fileBrowserLabels(): FileBrowserLabels = FileBrowserLabels(
    root = stringResource(Res.string.work_files_root),
    up = stringResource(Res.string.work_files_up),
    empty = stringResource(Res.string.work_files_empty),
    loading = stringResource(Res.string.work_loading),
    noFolder = stringResource(Res.string.work_files_no_folder),
    truncated = stringResource(Res.string.work_files_truncated),
    locked = stringResource(Res.string.work_files_locked),
    ignored = stringResource(Res.string.work_files_ignored),
    download = stringResource(Res.string.work_files_download),
    downloading = stringResource(Res.string.work_files_downloading),
    close = stringResource(Res.string.work_files_close),
    tooLarge = stringResource(Res.string.work_files_too_large),
    hint = stringResource(Res.string.work_files_hint),
    textCut = stringResource(Res.string.work_files_text_cut),
    markdown = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.work_md_copy_code),
        copied = stringResource(Res.string.work_md_copied),
        code = stringResource(Res.string.work_md_code),
    ),
)
