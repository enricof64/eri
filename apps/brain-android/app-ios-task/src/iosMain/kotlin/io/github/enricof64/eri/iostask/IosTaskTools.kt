// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iostask

import io.github.enricof64.eri.tasks.dictation.TaskDictationTools
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.ObjCObjectVar
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.alloc
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.usePinned
import platform.AVFAudio.AVAudioRecorder
import platform.AVFAudio.AVAudioSession
import platform.AVFAudio.AVAudioSessionCategoryPlayAndRecord
import platform.AVFAudio.AVFormatIDKey
import platform.AVFAudio.AVLinearPCMBitDepthKey
import platform.AVFAudio.AVLinearPCMIsBigEndianKey
import platform.AVFAudio.AVLinearPCMIsFloatKey
import platform.AVFAudio.AVNumberOfChannelsKey
import platform.AVFAudio.AVSampleRateKey
import platform.AVFAudio.setActive
import platform.CoreAudioTypes.kAudioFormatLinearPCM
import platform.Foundation.NSData
import platform.Foundation.NSError
import platform.Foundation.NSFileManager
import platform.Foundation.NSLocale
import platform.Foundation.NSNumber
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSURL
import platform.Foundation.dataWithContentsOfURL
import platform.Foundation.preferredLanguages
import platform.darwin.dispatch_async
import platform.darwin.dispatch_get_main_queue
import platform.posix.memcpy

/**
 * The microphone of the quick-add orb (SPEC 441/445): `AVAudioRecorder` into a temporary 16 kHz mono 16-bit WAV, the format the
 * ERI server's speech-to-text takes. Same recorder as ERI Note's dictation (`IosNoteTools`, ERI Chat's `IosComposerTools`); no
 * Apple Speech / system recogniser: the audio only ever goes to the ERI server. Needs `NSMicrophoneUsageDescription` (generator).
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal class IosTaskTools : TaskDictationTools {
    override val canDictate: Boolean get() = true

    override val language: String? get() = (NSLocale.preferredLanguages.firstOrNull() as? String)?.substringBefore("-")

    private var recorder: AVAudioRecorder? = null
    private var file: NSURL? = null

    override fun startRecording(onStarted: (Boolean) -> Unit) {
        AVAudioSession.sharedInstance().requestRecordPermission { granted ->
            dispatch_async(dispatch_get_main_queue()) { onStarted(granted && begin()) }
        }
    }

    private fun begin(): Boolean = memScoped {
        val session = AVAudioSession.sharedInstance()
        val err = alloc<ObjCObjectVar<NSError?>>()
        if (!session.setCategory(AVAudioSessionCategoryPlayAndRecord, error = err.ptr)) return@memScoped false
        if (!session.setActive(true, error = err.ptr)) return@memScoped false
        val url = NSURL.fileURLWithPath(NSTemporaryDirectory() + "task-dictation.wav")
        val settings = mapOf<Any?, Any?>(
            AVFormatIDKey to NSNumber(int = kAudioFormatLinearPCM.toInt()),
            AVSampleRateKey to NSNumber(double = 16000.0),
            AVNumberOfChannelsKey to NSNumber(int = 1),
            AVLinearPCMBitDepthKey to NSNumber(int = 16),
            AVLinearPCMIsFloatKey to NSNumber(bool = false),
            AVLinearPCMIsBigEndianKey to NSNumber(bool = false),
        )
        val r = AVAudioRecorder(uRL = url, settings = settings, error = err.ptr) ?: return@memScoped false
        if (!r.record()) return@memScoped false
        recorder = r
        file = url
        true
    }

    override fun stopRecording(): ByteArray? {
        val r = recorder ?: return null
        r.stop()
        recorder = null
        AVAudioSession.sharedInstance().setActive(false, error = null)
        val url = file ?: return null
        file = null
        val bytes = NSData.dataWithContentsOfURL(url)?.toByteArray()
        NSFileManager.defaultManager.removeItemAtURL(url, error = null)
        // a header only (44 bytes) = nothing was recorded
        return bytes?.takeIf { it.size > 44 }
    }

    override fun cancelRecording() { stopRecording() }
}

@OptIn(ExperimentalForeignApi::class)
private fun NSData.toByteArray(): ByteArray {
    val n = length.toInt()
    val out = ByteArray(n)
    if (n > 0) out.usePinned { memcpy(it.addressOf(0), bytes, length) }
    return out
}
