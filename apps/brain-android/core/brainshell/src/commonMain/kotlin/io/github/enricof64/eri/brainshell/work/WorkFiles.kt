// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.history.CodeFileEntry
import io.github.enricof64.eri.shared.history.CodeFiles
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.FileBrowser
import io.github.enricof64.eri.ui.components.FileBrowserLabels
import kotlinx.coroutines.CancellationException
import org.jetbrains.compose.resources.stringResource

/**
 * «File» of a project (SPEC §147) for a platform without its own copy of the screen (iOS, SPEC 681.7): the project's local folder
 * on the server, read-only, in the shared [FileBrowser]. [save] gets a downloaded file (name, mime, bytes) and hands it to the
 * platform (iOS: the share sheet). Android keeps `ProjectFilesTab`, which streams to Downloads; both read the same strings.
 */
@Composable
fun WorkFilesTab(vm: WorkViewModel, pid: String, rootName: String, save: (name: String, mime: String, bytes: ByteArray) -> Unit) {
    val errors = rememberWorkErrorTexts()
    val src = CodeFiles.project(pid) ?: return
    val labels = workFileBrowserLabels()
    FileBrowser(
        key = pid,
        rootName = rootName,
        labels = labels,
        load = { path, folder -> vm.codeApi().files(src.copy(folder = folder), path) },
        preview = { e, folder -> vm.codeApi().filePreview(src.copy(folder = folder), e.path) },
        download = { e, folder -> download(vm, src.copy(folder = folder), e, labels.tooLarge, errors, save) },
        errorText = errors::file,
    )
}

/** What one download may hold in memory before the phone says «too large» (the share sheet needs the whole file). */
internal const val DOWNLOAD_CAP = 64L * 1024 * 1024

private suspend fun download(
    vm: WorkViewModel, src: io.github.enricof64.eri.shared.history.CodeFileSource, e: CodeFileEntry, tooLarge: String,
    errors: WorkErrorTexts, save: (String, String, ByteArray) -> Unit,
) {
    try {
        if (e.size > DOWNLOAD_CAP) { vm.tell(tooLarge); return }
        val sink = BoundedSink(DOWNLOAD_CAP)
        vm.codeApi().downloadFile(src, e.path) { b, n -> sink.write(b, n) }
        save(CodeFiles.safeName(e.name), e.mime.ifBlank { "application/octet-stream" }, sink.bytes())
    } catch (x: CancellationException) {
        throw x
    } catch (x: SinkFull) {
        vm.tell(tooLarge)
    } catch (x: Throwable) {
        vm.tell(errors.file(x))
    }
}

internal class SinkFull : RuntimeException("download too large")

/** A growing byte buffer that refuses to pass [cap] (a file whose size the listing did not know). */
internal class BoundedSink(private val cap: Long) {
    private var buf = ByteArray(64 * 1024)
    private var size = 0

    fun write(b: ByteArray, n: Int) {
        if (size.toLong() + n > cap) throw SinkFull()
        if (size + n > buf.size) buf = buf.copyOf(maxOf(buf.size * 2, size + n))
        b.copyInto(buf, size, 0, n)
        size += n
    }

    fun bytes(): ByteArray = buf.copyOf(size)
}

@Composable
fun workFileBrowserLabels(): FileBrowserLabels = FileBrowserLabels(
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
