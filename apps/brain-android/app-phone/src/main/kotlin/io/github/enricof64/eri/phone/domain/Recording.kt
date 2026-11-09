package io.github.enricof64.eri.phone.domain

import kotlin.math.log10
import kotlin.math.sqrt

/**
 * Whether ERI Telefono can record a call (SPEC §189.8, EXPERIMENTAL). Android
 * gives no normal app the call audio; a process running as the `shell` user
 * does (it holds CAPTURE_AUDIO_OUTPUT), and Shizuku is how a non-rooted phone
 * runs one — the same route ShizuCallRecorder and scrcpy take. Without
 * Shizuku the record button stays, disabled, with the reason.
 */
enum class RecorderAvailability {
    /** The «sperimentale» switch is off (the default). */
    OFF,
    /** Shizuku is not running (not installed, or not started since the last reboot). */
    NO_SHIZUKU,
    /** Shizuku older than API 11 (no UserService). */
    OLD_SHIZUKU,
    /** Running, but ERI Telefono was not allowed yet. */
    NO_PERMISSION,
    READY,
}

object RecorderGate {
    fun availability(enabled: Boolean, binderAlive: Boolean, shizukuVersion: Int, granted: Boolean): RecorderAvailability = when {
        !enabled -> RecorderAvailability.OFF
        !binderAlive -> RecorderAvailability.NO_SHIZUKU
        shizukuVersion < 11 -> RecorderAvailability.OLD_SHIZUKU
        !granted -> RecorderAvailability.NO_PERMISSION
        else -> RecorderAvailability.READY
    }
}

/**
 * How the shell-side recorder captures, best first. [SPLIT] = two AudioRecords,
 * VOICE_UPLINK (you) and VOICE_DOWNLINK (them): a stereo file and the REAL
 * two-party levels for the waveforms. Some modems refuse two concurrent
 * call-audio inputs, then [MIXED] = VOICE_CALL alone (one level for both).
 */
enum class CaptureMode(val code: Int) {
    SPLIT(2), MIXED(1), FAILED(-1);

    companion object { fun of(code: Int) = entries.firstOrNull { it.code == code } ?: FAILED }
}

object AudioLevel {
    /**
     * The level of 16-bit PCM [samples] in [from]..<[to], every [stride]-th
     * sample (stereo interleaved: stride 2, offset 0 = left, 1 = right), as
     * 0..1 over −60..0 dBFS: speech sits around 0.5–0.8, silence at 0.
     */
    fun of(samples: ShortArray, from: Int, to: Int, stride: Int = 1): Float {
        var sum = 0.0
        var n = 0
        var i = from
        while (i < to) {
            val s = samples[i] / 32768.0
            sum += s * s; n++
            i += stride
        }
        if (n == 0) return 0f
        val rms = sqrt(sum / n)
        if (rms <= 1e-6) return 0f
        val db = 20 * log10(rms)
        return ((db + 60) / 60).toFloat().coerceIn(0f, 1f)
    }
}

/** The name and metadata of a recording sent to the Brain (`POST /v1/calls`, P7b): the same contract as the folder import. */
object RecordingUpload {
    const val MIME = "audio/mp4"

    fun filename(number: String, startedAtMillis: Long): String {
        val digits = number.filter { it.isDigit() || it == '+' }.ifEmpty { "unknown" }
        return "eri-telefono-$startedAtMillis-$digits.m4a"
    }

    fun direction(outgoing: Boolean): String = if (outgoing) "outgoing" else "incoming"
}
