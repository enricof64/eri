package io.github.enricof64.eri.brainshell.sections

/**
 * The microphone of a voice Diario entry (SPEC §472), as the platform gives it: 16 kHz mono 16-bit WAV, the same file ERI Note's
 * dictation sends. The server transcribes it (`POST /v1/app/journal/audio`, STT of ERI) and files it as a verbatim entry; nothing is
 * recognised on the phone and nothing goes to a recogniser that ERI does not own.
 */
interface JournalRecorder {
    /** Asks for the microphone if needed and starts; `false` = no permission or no microphone. */
    fun start(onStarted: (Boolean) -> Unit)

    /** Stops and returns the WAV, or null when nothing was recorded. */
    fun stop(): ByteArray?
}
