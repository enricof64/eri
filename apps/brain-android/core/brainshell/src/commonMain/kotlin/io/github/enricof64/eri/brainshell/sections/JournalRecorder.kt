// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

/**
 * The microphone of a voice Diario entry (SPEC §472), as the platform gives it. The server transcribes the file
 * (`POST /v1/app/journal/audio`, STT of ERI) and files it as a verbatim entry; nothing is recognised on the phone and nothing goes to a
 * recogniser that ERI does not own.
 *
 * iOS records a 16 kHz mono 16-bit WAV (the file ERI Note's dictation sends); Android records AAC in an M4A (smaller, and the server
 * takes it as it is): [fileName] and [mime] say which.
 */
interface JournalRecorder {
    /** Asks for the microphone if needed and starts; `false` = no permission or no microphone. */
    fun start(onStarted: (Boolean) -> Unit)

    /** Stops and returns the file, or null when nothing was recorded. Suspends: reading the file is the platform's I/O. */
    suspend fun stop(): ByteArray?

    /** The name the server gets for the file just recorded (valid after [stop]). */
    val fileName: String get() = "journal.wav"

    /** The type of the file. */
    val mime: String get() = "audio/wav"

    /** 0..1: how loud it is now, for the level meter; 0 where the platform gives none. */
    fun level(): Float = 0f

    /** Drops what is being recorded (the screen left, or «Cancel»). */
    fun cancel() {}
}

/** An audio file the person chose (Android's «Upload an audio file»): the bytes, the name and the type the server gets. */
class PickedAudio(val bytes: ByteArray, val name: String, val mime: String)
