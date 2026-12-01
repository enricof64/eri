// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.net.toUri
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.voice.rememberChatDictation
import io.github.enricof64.eri.chat.voice.rememberWithMic
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.camera_unavailable
import io.github.enricof64.eri.chatui.resources.mic_denied
import io.github.enricof64.eri.shared.assist.voice.DictationState
import java.io.File
import java.util.UUID
import org.jetbrains.compose.resources.stringResource

/**
 * The Android side of the shared composer (SPEC 513): the photo / file pickers and the camera with its permission
 * (activity-result launchers), the microphone permission and our own dictation. The code that used to sit in `Composer`.
 */
object AndroidComposerPlatformProvider : ComposerPlatformProvider {
    @Composable
    override fun provide(onAttach: (List<PendingAttachment>) -> Unit, onNotice: (String) -> Unit, onText: (String) -> Unit): ComposerPlatform {
        val context = LocalContext.current
        val resolver = context.contentResolver
        var cameraUri by rememberSaveable { mutableStateOf<String?>(null) }
        val micDenied = stringResource(Res.string.mic_denied)
        val noCamera = stringResource(Res.string.camera_unavailable)

        val pickPhotos = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(5)) { uris ->
            onAttach(uris.map { describeUri(resolver, it) })
        }
        val pickFiles = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
            onAttach(uris.map { describeUri(resolver, it) })
        }
        val takePhoto = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
            val u = cameraUri
            if (ok && u != null) onAttach(listOf(describeUri(resolver, u.toUri()).copy(mime = "image/jpeg")))
        }
        fun launchCamera() {
            val dir = File(context.cacheDir, "camera").apply { mkdirs() }
            val f = File(dir, "photo-${UUID.randomUUID()}.jpg")
            val uri = FileProvider.getUriForFile(context, context.packageName + ".files", f)
            cameraUri = uri.toString()
            runCatching { takePhoto.launch(uri) }.onFailure { onNotice(noCamera) }
        }
        // The merged manifest declares CAMERA (QR scanner), so the capture intent needs it granted.
        val cameraPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            if (granted) launchCamera() else onNotice(noCamera)
        }
        // Dictation with our STT: the text goes INTO the field, never sent by itself.
        val dictation = rememberChatDictation(onText)
        val withMic = rememberWithMic { onNotice(micDenied) }

        return object : ComposerPlatform {
            @Composable
            override fun dictationState(): DictationState {
                val s by dictation.state.collectAsStateWithLifecycle()
                return s
            }
            override fun toggleDictation() = dictation.toggle()
            override fun clearDictationError() = dictation.clearError()
            override fun withMic(action: () -> Unit) = withMic(action)
            override fun pickPhotos() = pickPhotos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            override fun takePhoto() {
                if (ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) launchCamera()
                else cameraPermission.launch(Manifest.permission.CAMERA)
            }
            override fun pickFiles() = pickFiles.launch(arrayOf("*/*"))
            override suspend fun thumbnail(a: PendingAttachment): ImageBitmap? = loadThumbnail(resolver, a.uri)?.asImageBitmap()
        }
    }
}
