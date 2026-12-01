// SPDX-License-Identifier: AGPL-3.0-only
@file:OptIn(kotlinx.cinterop.ExperimentalForeignApi::class, kotlinx.cinterop.BetaInteropApi::class)

package io.github.enricof64.eri.iosbrain

import io.github.enricof64.eri.brainshell.sections.JournalRecorder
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
import platform.Foundation.NSNumber
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSURL
import platform.Foundation.dataWithContentsOfURL
import platform.darwin.dispatch_async
import platform.darwin.dispatch_get_main_queue
import platform.posix.memcpy

/**
 * The microphone of the voice Diario entry (SPEC §472): 16 kHz mono 16-bit PCM into a temporary WAV, what the server's speech-to-text
 * takes (the same recipe as ERI Note's dictation, `IosNoteTools`). The file is deleted as soon as it is read; the phone recognises nothing.
 */
internal class IosJournalRecorder : JournalRecorder {
    private var recorder: AVAudioRecorder? = null
    private var file: NSURL? = null

    override fun start(onStarted: (Boolean) -> Unit) {
        AVAudioSession.sharedInstance().requestRecordPermission { granted ->
            dispatch_async(dispatch_get_main_queue()) { onStarted(granted && begin()) }
        }
    }

    private fun begin(): Boolean = memScoped {
        val session = AVAudioSession.sharedInstance()
        val err = alloc<ObjCObjectVar<NSError?>>()
        if (!session.setCategory(AVAudioSessionCategoryPlayAndRecord, error = err.ptr)) return@memScoped false
        if (!session.setActive(true, error = err.ptr)) return@memScoped false
        val url = NSURL.fileURLWithPath(NSTemporaryDirectory() + "journal.wav")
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

    override suspend fun stop(): ByteArray? = finish()

    /** The screen went away while recording: what was recorded is dropped. */
    override fun cancel() { finish() }

    private fun finish(): ByteArray? {
        val r = recorder ?: return null
        r.stop()
        recorder = null
        AVAudioSession.sharedInstance().setActive(false, error = null)
        val url = file ?: return null
        val data = NSData.dataWithContentsOfURL(url)
        NSFileManager.defaultManager.removeItemAtURL(url, error = null)
        val n = data?.length?.toInt() ?: return null
        val bytes = ByteArray(n)
        if (n > 0) bytes.usePinned { memcpy(it.addressOf(0), data.bytes, data.length) }
        // a header only (44 bytes) = nothing was recorded
        return bytes.takeIf { it.size > 44 }
    }
}
