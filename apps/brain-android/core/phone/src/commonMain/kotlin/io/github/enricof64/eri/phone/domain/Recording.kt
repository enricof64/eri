// SPDX-License-Identifier: AGPL-3.0-only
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
    /** ADTS AAC (crash-safe, §189.23 G12): the server's import knows `.aac`. */
    const val MIME = "audio/aac"

    fun filename(number: String, startedAtMillis: Long): String {
        val digits = number.filter { it.isDigit() || it == '+' }.ifEmpty { "unknown" }
        return "eri-telefono-$startedAtMillis-$digits.aac"
    }

    /** §189.27: a VoIP recording names its app, not a number. */
    fun voipFilename(pkg: String, startedAtMillis: Long): String =
        "eri-telefono-voip-$startedAtMillis-${pkg.replace(Regex("[^a-zA-Z0-9]"), "_")}.aac"

    fun direction(outgoing: Boolean): String = if (outgoing) "outgoing" else "incoming"
}

/** The 7-byte ADTS header of one AAC-LC frame (ISO 14496-3; no CRC). Pure, tested. */
object Adts {
    private val RATES = intArrayOf(96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)

    fun header(payload: Int, rate: Int, channels: Int, out: ByteArray = ByteArray(7)): ByteArray {
        val len = payload + 7
        val sf = RATES.indexOf(rate).also { require(it >= 0) { "rate $rate" } }
        val profile = 1 // AAC LC (object type 2) − 1
        out[0] = 0xFF.toByte()
        out[1] = 0xF1.toByte() // MPEG-4, layer 0, no CRC
        out[2] = ((profile shl 6) or (sf shl 2) or (channels shr 2)).toByte()
        out[3] = (((channels and 3) shl 6) or (len shr 11)).toByte()
        out[4] = ((len shr 3) and 0xFF).toByte()
        out[5] = (((len and 7) shl 5) or 0x1F).toByte()
        out[6] = 0xFC.toByte()
        return out
    }
}

/** What «Registra» does on a Wi-Fi call (SPEC §189.26). Pure, tested. */
object WifiRecord {
    enum class Plan { RECORD, ASK_SWITCH, CANNOT }

    fun plan(onWifi: Boolean, canSwitch: Boolean): Plan = when {
        !onWifi -> Plan.RECORD
        canSwitch -> Plan.ASK_SWITCH
        else -> Plan.CANNOT
    }

    /** Before dialling: switch off only for a call the auto-record rule will record, with the person's switch on. */
    fun switchBeforeCall(willRecord: Boolean, autoSwitch: Boolean, wifiCallingOn: Boolean?): Boolean =
        willRecord && autoSwitch && wifiCallingOn == true
}
