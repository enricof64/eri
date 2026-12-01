// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.ImageBitmap
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.shared.assist.voice.DictationState

/**
 * What only the platform can do for [Composer] (SPEC 513): the photo, camera and file pickers, the camera and microphone
 * permissions, and the dictation (our own speech-to-text, never the system recogniser). One instance lives as long as one
 * composition of the composer.
 */
interface ComposerPlatform {
    /** The dictation's live state, collected the way the platform wants (Android: with the lifecycle). */
    @Composable
    fun dictationState(): DictationState

    /** Tap on the mic: start, or (while recording) stop and transcribe. */
    fun toggleDictation()

    /** The error was shown: clear it. */
    fun clearDictationError()

    /** Asks for the microphone if needed, then runs [action]; refused = the `onNotice` the platform was made with. */
    fun withMic(action: () -> Unit)

    /** Opens the photo library, the camera (asking for its permission first) or the document picker; what is chosen arrives in `onAttach`. */
    fun pickPhotos()
    fun takePhoto()
    fun pickFiles()

    /** A small preview of a picked photo, null if it cannot be made. */
    suspend fun thumbnail(a: PendingAttachment): ImageBitmap?
}

/** What the composer hands to the platform when it asks for a [ComposerPlatform]. */
fun interface ComposerPlatformProvider {
    /**
     * [onAttach] receives what a picker chose, [onNotice] a short message (camera or mic refused), [onText] the dictated
     * text (the composer puts it in the field; nothing is ever sent by itself).
     */
    @Composable
    fun provide(onAttach: (List<PendingAttachment>) -> Unit, onNotice: (String) -> Unit, onText: (String) -> Unit): ComposerPlatform
}

/** A platform with nothing to offer: no pickers, no dictation (ERI Chat on iOS gives it its own `ComposerPlatform`, over the pickers and the dictation of `ComposerTools`). */
object NoComposerPlatform : ComposerPlatform, ComposerPlatformProvider {
    @Composable
    override fun dictationState(): DictationState = DictationState()
    override fun toggleDictation() = Unit
    override fun clearDictationError() = Unit
    override fun withMic(action: () -> Unit) = Unit
    override fun pickPhotos() = Unit
    override fun takePhoto() = Unit
    override fun pickFiles() = Unit
    override suspend fun thumbnail(a: PendingAttachment): ImageBitmap? = null

    @Composable
    override fun provide(onAttach: (List<PendingAttachment>) -> Unit, onNotice: (String) -> Unit, onText: (String) -> Unit): ComposerPlatform = this
}

/** The app provides its [ComposerPlatformProvider] once, at the root of the chat. */
val LocalComposerPlatform = staticCompositionLocalOf<ComposerPlatformProvider> { NoComposerPlatform }
