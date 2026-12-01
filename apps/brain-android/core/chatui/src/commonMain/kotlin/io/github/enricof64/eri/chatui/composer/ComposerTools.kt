// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.PendingAttachment

/** What a picker gave back. */
sealed interface PickResult {
    /** The person chose these (already copied where [ComposerTools.read] finds them, photos already shrunk). */
    class Picked(val items: List<PendingAttachment>) : PickResult
    /** Closed without choosing. */
    data object Cancelled : PickResult
    /** The camera is not allowed for this app (the system asks only once). */
    data object CameraDenied : PickResult
    /** The pick could not be read. */
    data object Failed : PickResult
}

/**
 * What only the platform can do for the composer (microphone, later the photo, camera and file pickers). A capability a
 * platform lacks stays at its default and the composer does not offer the control. Android has its own composer and does not use this.
 */
interface ComposerTools {
    /** True when the photo library picker works. */
    val canPickPhotos: Boolean get() = false

    /** True when there is a camera to take a photo with (false on the simulator). */
    val canTakePhoto: Boolean get() = false

    /** True when the document picker works. */
    val canPickFiles: Boolean get() = false

    /** Opens the photo library for up to [max] photos. */
    fun pickPhotos(max: Int, onResult: (PickResult) -> Unit) { onResult(PickResult.Failed) }

    /** Asks for the camera if needed and takes one photo. */
    fun takePhoto(onResult: (PickResult) -> Unit) { onResult(PickResult.Failed) }

    /** Opens the document picker for up to [max] files. */
    fun pickFiles(max: Int, onResult: (PickResult) -> Unit) { onResult(PickResult.Failed) }

    /** The bytes of a picked item, read when the message is sent. */
    suspend fun read(a: PendingAttachment): AttachmentBytes = throw IllegalStateException("no attachments on this platform")

    /** Deletes what the platform kept for these items (temporary copies), once they are sent or removed. */
    fun release(items: List<PendingAttachment>) {}

    /** True when [startRecording] / [stopRecording] work (dictation: the microphone, 16 kHz mono WAV). */
    val canDictate: Boolean get() = false

    /** The phone's language («it»): the server's speech-to-text answers in it. */
    val language: String? get() = null

    /** Asks for the microphone if needed and starts recording; [onStarted] says whether it is recording now (false = denied or unavailable). */
    fun startRecording(onStarted: (Boolean) -> Unit) { onStarted(false) }

    /** Stops the recording: the WAV bytes, or null when there is nothing. */
    fun stopRecording(): ByteArray? = null

    /** Stops the recording and throws the audio away. */
    fun cancelRecording() { stopRecording() }
}

/** The «+» menu entries. */
enum class PickKind { PHOTOS, CAMERA, FILES }

/** Short, localised-by-the-UI notices about picking. */
enum class AttachmentNotice { TOO_MANY, TOO_BIG, CAMERA_DENIED, FAILED, FOLDERS_FAILED, OFFLINE }
