package io.github.enricof64.eri.chatui.composer

/**
 * What only the platform can do for the composer (microphone, later the photo, camera and file pickers). A capability a
 * platform lacks stays at its default and the composer does not offer the control. Android has its own composer and does not use this.
 */
interface ComposerTools {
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
