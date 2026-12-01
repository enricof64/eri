// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

/** An image the person picked: the bytes to upload and their MIME type (the platform already scaled big ones down). */
class PickedImage(val bytes: ByteArray, val mime: String)

/**
 * What only the platform can do for the editor's tools (SPEC §266): the photo picker, the microphone. A tool whose
 * capability is absent is not offered in the format pill. The server calls go through [io.github.enricof64.eri.notes.sync.NotesRemote].
 */
interface NoteTools {
    /** Opens the system photo picker; [onResult] gets the picked image, or null when the person cancelled or it cannot be read. */
    fun pickImage(onResult: (PickedImage?) -> Unit) {}

    /** True when [pickImage] does something. */
    val canPickImage: Boolean get() = false

    /** True when [startRecording] / [stopRecording] work (dictation: the microphone, 16 kHz mono WAV). */
    val canDictate: Boolean get() = false

    /** Asks for the microphone if needed and starts recording; [onStarted] says whether it is recording now (false = denied or unavailable). */
    fun startRecording(onStarted: (Boolean) -> Unit) { onStarted(false) }

    /** Stops the recording: the WAV bytes, or null when there is nothing. */
    fun stopRecording(): ByteArray? = null

    /** Drawing: PNG-encodes the sheet; null = the platform cannot (no draw button). */
    val ink: NoteInk? get() = null

    /** The phone's language («it»): the server's speech-to-text and ERI answer in it. */
    val language: String? get() = null
}

/** Drawings: the sheet's pixels as a PNG, the one thing Compose cannot do in common code. */
interface NoteInk {
    fun encodePng(bitmap: androidx.compose.ui.graphics.ImageBitmap): ByteArray?

    /** The PNG that goes to the server for [doc], whose sheet was already painted as [sheet]; a platform with its own painter ignores [sheet]. */
    fun png(doc: io.github.enricof64.eri.notes.ink.InkDoc, sheet: androidx.compose.ui.graphics.ImageBitmap): ByteArray? = encodePng(sheet)
}
