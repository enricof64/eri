// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist

import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.assistantSentenceName
import android.Manifest
import io.github.enricof64.eri.R
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.util.Log
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import io.github.enricof64.eri.assist.vision.AssistInbox
import io.github.enricof64.eri.assist.vision.Jpeg
import io.github.enricof64.eri.assist.vision.PhotoFiles
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

fun Context.hasCameraPermission(): Boolean =
    ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

/**
 * Attività trasparente al servizio della pillola (P3): una
 * VoiceInteractionSession non può lanciare il Photo Picker, la fotocamera o
 * chiedere un permesso. Questa lo fa, consegna il risultato in [AssistInbox] e
 * riapre l'Assist.
 *
 * - `gallery`: Photo Picker di sistema (nessun permesso di archivio);
 * - `photo`: scatto con l'app fotocamera su un file del FileProvider (CAMERA chiesto qui, al tocco);
 * - `camera`: solo il permesso CAMERA per la videochiamata a turni.
 */
class AssistMediaActivity : ComponentActivity() {

    private val mode: String get() = intent.getStringExtra(EXTRA_MODE) ?: MODE_GALLERY
    private var photoUri: Uri? = null

    private val pick = registerForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri == null) done(false) else deliver(uri, ImageSource.GALLERY)
    }

    private val takePicture = registerForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val uri = photoUri
        if (ok && uri != null) deliver(uri, ImageSource.CAMERA) else { PhotoFiles.clear(this); done(false) }
    }

    private val askCamera = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (!granted) {
            Toast.makeText(this, getString(R.string.assist_camera_denied_toast, container.profiles.assistantSentenceName()), Toast.LENGTH_LONG).show()
            done(false)
        } else afterCameraGranted()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        photoUri = savedInstanceState?.getString(STATE_URI)?.let(Uri::parse)
        if (savedInstanceState != null) return // il risultato arriva ai launcher già registrati
        when (mode) {
            MODE_GALLERY -> pick.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
            MODE_PHOTO, MODE_CAMERA ->
                if (hasCameraPermission()) afterCameraGranted() else askCamera.launch(Manifest.permission.CAMERA)
            else -> done(false)
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        photoUri?.let { outState.putString(STATE_URI, it.toString()) }
    }

    private fun afterCameraGranted() {
        if (mode == MODE_CAMERA) {
            AssistInbox.openCamera.value = true
            done(true)
            return
        }
        val uri = PhotoFiles.newUri(this).also { photoUri = it }
        try {
            takePicture.launch(uri)
        } catch (e: Exception) {
            Log.w(BrainVoiceInteractionService.TAG, "nessuna app fotocamera: ${e.message}")
            done(false)
        }
    }

    private fun deliver(uri: Uri, source: ImageSource) {
        lifecycleScope.launch {
            val img = withContext(Dispatchers.Default) {
                runCatching { Jpeg.fromUri(this@AssistMediaActivity, uri, source) }
                    .onFailure { Log.w(BrainVoiceInteractionService.TAG, "immagine non leggibile: ${it.message}") }
                    .getOrNull()
            }
            PhotoFiles.clear(this@AssistMediaActivity)
            if (img != null) AssistInbox.image.value = img
            done(img != null)
        }
    }

    private fun done(reopen: Boolean) {
        if (reopen || intent.getBooleanExtra(EXTRA_REOPEN_ALWAYS, true)) BrainVoiceInteractionService.reopen()
        finish()
    }

    companion object {
        const val EXTRA_MODE = "mode"
        const val EXTRA_REOPEN_ALWAYS = "reopen_always"
        const val MODE_GALLERY = "gallery"
        const val MODE_PHOTO = "photo"
        const val MODE_CAMERA = "camera"
        private const val STATE_URI = "photo_uri"
    }
}
