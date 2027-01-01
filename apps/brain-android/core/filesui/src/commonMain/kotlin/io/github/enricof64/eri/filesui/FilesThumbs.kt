// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.FolderZip
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.MusicNote
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.TableChart
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FileKinds
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.files.runCatchingCancellable
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.jetbrains.compose.resources.decodeToImageBitmap

/**
 * What a row shows at the left of a name. Pure rules (tested), so the screen only draws.
 *
 * The server makes thumbnails (`GET .../thumb`, SPEC F2) of JPEG, PNG, WebP, GIF, TIFF and BMP only; never of PDF, video, HEIC or Office
 * (SPEC 993). A PDF is drawn here, from its first page, once a copy is on the phone (small files only). Anything else gets the icon of its kind.
 */
object FilesThumbs {
    /** Pictures the server decodes into a thumbnail. */
    private val serverThumb = setOf("jpg", "jpeg", "png", "webp", "gif", "tif", "tiff", "bmp")

    /** A PDF bigger than this is not downloaded just to be drawn small in a list. */
    const val PDF_MAX_BYTES = 3L * 1024 * 1024

    /** A thumbnail is asked of the server only for a picture it can decode (an unknown kind would be a wasted request and a 415). */
    fun serverHasThumb(item: FileItem): Boolean = !item.isDir && FileKinds.extension(item.name) in serverThumb && item.size > 0

    fun pdfThumbWanted(item: FileItem): Boolean = !item.isDir && FileKinds.of(item.name) == PreviewKind.PDF && item.size in 1..PDF_MAX_BYTES

    /** The generic icon class of an item. */
    enum class Glyph { FOLDER, IMAGE, PDF, VIDEO, AUDIO, SHEET, DOCUMENT, ARCHIVE, FILE }

    fun glyph(item: FileItem): Glyph {
        if (item.isDir) return Glyph.FOLDER
        val ext = FileKinds.extension(item.name)
        return when (FileKinds.of(item.name)) {
            PreviewKind.IMAGE -> Glyph.IMAGE
            PreviewKind.PDF -> Glyph.PDF
            PreviewKind.VIDEO -> Glyph.VIDEO
            PreviewKind.AUDIO -> Glyph.AUDIO
            PreviewKind.ARCHIVE -> Glyph.ARCHIVE
            PreviewKind.OFFICE -> if (ext == "xlsx" || ext == "ods") Glyph.SHEET else Glyph.DOCUMENT
            PreviewKind.TEXT, PreviewKind.MARKDOWN, PreviewKind.CODE -> Glyph.DOCUMENT
            PreviewKind.UNKNOWN -> if (ext == "csv" || ext == "xls") Glyph.SHEET else Glyph.FILE
        }
    }

    fun icon(g: Glyph): ImageVector = when (g) {
        Glyph.FOLDER -> Icons.Rounded.Folder
        Glyph.IMAGE -> Icons.Rounded.Image
        Glyph.PDF -> Icons.Rounded.PictureAsPdf
        Glyph.VIDEO -> Icons.Rounded.Movie
        Glyph.AUDIO -> Icons.Rounded.MusicNote
        Glyph.SHEET -> Icons.Rounded.TableChart
        Glyph.DOCUMENT -> Icons.Rounded.Description
        Glyph.ARCHIVE -> Icons.Rounded.FolderZip
        Glyph.FILE -> Icons.Rounded.InsertDriveFile
    }

    /** The pictures already made, for the session: a list scrolled back and forth asks the server (and draws a PDF) once. */
    internal val memory = ThumbCache<ImageBitmap>()

    /** One PDF at a time: a list that scrolls fast must not start twenty downloads. */
    internal val pdfLock = Mutex()
}

/** The picture of a file when there is one (a server thumbnail or the first page of a small PDF); null while it loads or if it fails. */
@Composable
internal fun rememberThumbBitmap(env: FilesEnv, space: String, item: FileItem): ImageBitmap? {
    val cacheKey = ThumbCache.key(space, item)
    val bmp by produceState<ImageBitmap?>(null, space, item.id, item.etag) {
        // a picture seen before is shown at once; the row that was reused for another file never keeps the old one
        value = FilesThumbs.memory.get(cacheKey)
        if (value != null) return@produceState
        value = runCatchingCancellable {
            when {
                FilesThumbs.serverHasThumb(item) -> env.backend.thumbnail(space, item.id, 128).decodeToImageBitmap()
                FilesThumbs.pdfThumbWanted(item) && env.local.canShow(PreviewKind.PDF) -> FilesThumbs.pdfLock.withLock {
                    val handle = env.local.fetch(env.backend, space, item) {}
                    env.local.pdfThumbnail(handle, 160)
                }
                else -> null
            }
        }.getOrNull()?.also { FilesThumbs.memory.put(cacheKey, it) }
    }
    return bmp
}

/** The small square at the left of a row: a thumbnail when there is one, the icon of its kind otherwise (also while it loads or if it fails). */
@Composable
internal fun FileThumb(env: FilesEnv, space: String, item: FileItem, size: Dp = 40.dp) {
    val b = rememberThumbBitmap(env, space, item)
    // the picture that travels to the preview when the file is opened
    Box(Modifier.size(size).sharedThumb(item.id).clip(RoundedCornerShape(Radii.thumb)), contentAlignment = Alignment.Center) {
        if (b != null) Image(b, null, Modifier.size(size), contentScale = ContentScale.Crop)
        else Icon(FilesThumbs.icon(FilesThumbs.glyph(item)), null, Modifier.size(28.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}
