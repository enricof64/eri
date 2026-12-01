// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.artifacts

import io.github.enricof64.eri.chatui.artifacts.ArtifactFileNames
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.activity.result.contract.ActivityResultContract
import androidx.core.content.FileProvider
import io.github.enricof64.eri.shared.history.ArtifactContent
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Share and save of an artifact version: the same bytes as `GET /v1/artifacts/{id}/download`.
 * The caller passes them ([ArtifactViewerModel.fileBytes]): the UTF-8 text for text
 * artifacts, the downloaded file for binary ones (whose `content` is only a summary).
 */
object ArtifactFiles {

    /** Above this, the share sheet gets only the file, not also the text. */
    private const val SHARE_TEXT_MAX = 50_000

    /** Writes the content to the app's private cache (`cache/artifacts/`, see `res/xml/file_paths.xml`). */
    private suspend fun cacheCopy(context: Context, c: ArtifactContent, bytes: ByteArray): File = withContext(Dispatchers.IO) {
        val dir = File(context.cacheDir, "artifacts").apply { mkdirs() }
        // one file at a time: older shared copies are not kept around
        dir.listFiles()?.forEach { it.delete() }
        File(dir, ArtifactFileNames.safe(c.filename)).apply { writeBytes(bytes) }
    }

    /** The system share sheet with the file (read access granted to the chosen app only). */
    suspend fun share(context: Context, c: ArtifactContent, bytes: ByteArray, chooserTitle: String) {
        val file = cacheCopy(context, c, bytes)
        val uri = FileProvider.getUriForFile(context, context.packageName + ".files", file)
        val send = Intent(Intent.ACTION_SEND).apply {
            type = c.mime.ifBlank { "text/plain" }
            putExtra(Intent.EXTRA_STREAM, uri)
            putExtra(Intent.EXTRA_SUBJECT, c.shownTitle)
            // binary: `content` is only a summary, the file is the payload
            if (!c.binary && c.content.length <= SHARE_TEXT_MAX) putExtra(Intent.EXTRA_TEXT, c.content)
            clipData = ClipData.newRawUri(c.shownTitle, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        context.startActivity(
            Intent.createChooser(send, chooserTitle)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION),
        )
    }

    /** Writes the content into the document the user picked (Storage Access Framework). */
    suspend fun save(context: Context, uri: Uri, bytes: ByteArray): Boolean = withContext(Dispatchers.IO) {
        runCatching {
            context.contentResolver.openOutputStream(uri, "wt")?.use { it.write(bytes) } != null
        }.getOrDefault(false)
    }
}

/** "Save as…": `ACTION_CREATE_DOCUMENT` with the artifact's file name and type. */
class CreateArtifactDocument : ActivityResultContract<ArtifactContent, Uri?>() {
    override fun createIntent(context: Context, input: ArtifactContent): Intent =
        Intent(Intent.ACTION_CREATE_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE)
            .setType(input.mime.ifBlank { "text/plain" })
            .putExtra(Intent.EXTRA_TITLE, ArtifactFileNames.safe(input.filename))

    override fun parseResult(resultCode: Int, intent: Intent?): Uri? = intent?.data
}
