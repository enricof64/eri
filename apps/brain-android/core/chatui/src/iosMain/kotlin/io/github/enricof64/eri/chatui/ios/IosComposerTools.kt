// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.ios

import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.AttachmentRules
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chatui.composer.ComposerTools
import io.github.enricof64.eri.chatui.composer.PickResult
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.ObjCObjectVar
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.alloc
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ptr
import kotlinx.cinterop.usePinned
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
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
 * The iOS side of the composer: the microphone for dictation (`AVAudioRecorder`, 16 kHz mono 16-bit WAV, what the server's
 * speech-to-text takes; the same recipe as ERI Note's dictation). [canned] (debug fixture runs only): the simulator has no
 * microphone, so recording "works" at once and returns a tiny WAV; the fixture backend answers with a fixed sentence.
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
class IosComposerTools(private val canned: Boolean = false) : ComposerTools {
    private val photos = PhotoPicker()
    private val camera = CameraPicker()
    private val files = FilePicker()

    init { AttachStore.reset() }

    override val canPickPhotos: Boolean get() = true
    override val canTakePhoto: Boolean get() = canned || camera.available
    override val canPickFiles: Boolean get() = true

    override fun pickPhotos(max: Int, onResult: (PickResult) -> Unit) {
        if (canned) onResult(PickResult.Picked(CannedAttachments.photos(max))) else photos.pick(max, onResult)
    }

    override fun takePhoto(onResult: (PickResult) -> Unit) {
        if (canned) onResult(PickResult.Picked(CannedAttachments.photos(1, "photo.jpg"))) else camera.take(onResult)
    }

    override fun pickFiles(max: Int, onResult: (PickResult) -> Unit) {
        if (canned) onResult(PickResult.Picked(CannedAttachments.files(max))) else files.pick(max, onResult)
    }

    // Off the main thread (the caller runs on it), and the size is checked on disk BEFORE the bytes are loaded: a big or mis-declared file is
    // refused without ever being allocated. An error here marks the chip as failed (the composer says so), as for any unreadable file.
    override suspend fun read(a: PendingAttachment): AttachmentBytes = withContext(Dispatchers.Default) {
        when (AttachmentRules.checkReadable(AttachStore.size(a.uri))) {
            AttachmentRules.ReadCheck.UNREADABLE -> throw IllegalStateException("cannot read ${a.name}")
            AttachmentRules.ReadCheck.TOO_BIG -> throw IllegalStateException("file too large: ${a.name}")
            AttachmentRules.ReadCheck.OK -> Unit
        }
        val bytes = AttachStore.read(a.uri) ?: throw IllegalStateException("cannot read ${a.name}")
        if (bytes.size > AttachmentRules.maxBytes) throw IllegalStateException("file too large: ${a.name}")
        AttachmentBytes(a.name, a.mime, bytes)
    }

    override fun release(items: List<PendingAttachment>) { items.forEach { AttachStore.delete(it.uri) } }

    override val canDictate: Boolean get() = true

    override val language: String? get() = (NSLocale.preferredLanguages.firstOrNull() as? String)?.substringBefore("-")

    private var recorder: AVAudioRecorder? = null
    private var file: NSURL? = null

    override fun startRecording(onStarted: (Boolean) -> Unit) {
        if (canned) { onStarted(true); return }
        AVAudioSession.sharedInstance().requestRecordPermission { granted ->
            dispatch_async(dispatch_get_main_queue()) { onStarted(granted && begin()) }
        }
    }

    private fun begin(): Boolean {
        val session = AVAudioSession.sharedInstance()
        val ok = start(session)
        // any failure after the session went active would leave it active (the microphone indicator, other apps' audio ducked)
        if (!ok) { recorder = null; file = null; session.setActive(false, error = null) }
        return ok
    }

    private fun start(session: AVAudioSession): Boolean = memScoped {
        val err = alloc<ObjCObjectVar<NSError?>>()
        if (!session.setCategory(AVAudioSessionCategoryPlayAndRecord, error = err.ptr)) return@memScoped false
        if (!session.setActive(true, error = err.ptr)) return@memScoped false
        val url = NSURL.fileURLWithPath(NSTemporaryDirectory() + "chat-dictation.wav")
        val settings = mapOf<Any?, Any?>(
            AVFormatIDKey to NSNumber(int = kAudioFormatLinearPCM.toInt()),
            AVSampleRateKey to NSNumber(double = 16000.0),
            AVNumberOfChannelsKey to NSNumber(int = 1),
            AVLinearPCMBitDepthKey to NSNumber(int = 16),
            AVLinearPCMIsFloatKey to NSNumber(bool = false),
            AVLinearPCMIsBigEndianKey to NSNumber(bool = false),
        )
        val r = AVAudioRecorder(uRL = url, settings = settings, error = err.ptr) ?: return@memScoped false
        if (!r.record()) { r.stop(); return@memScoped false }
        recorder = r
        file = url
        true
    }

    override fun stopRecording(): ByteArray? {
        if (canned) return CANNED_WAV
        val r = recorder ?: run { AVAudioSession.sharedInstance().setActive(false, error = null); return null }
        r.stop()
        recorder = null
        AVAudioSession.sharedInstance().setActive(false, error = null)
        val url = file ?: return null
        val bytes = NSData.dataWithContentsOfURL(url)?.toBytes()
        NSFileManager.defaultManager.removeItemAtURL(url, error = null)
        // a header only (44 bytes) = nothing was recorded
        return bytes?.takeIf { it.size > 44 }
    }

    override fun cancelRecording() { if (!canned) stopRecording() }

    private companion object {
        val CANNED_WAV = ByteArray(64)
    }
}

@OptIn(ExperimentalForeignApi::class)
fun NSData.toBytes(): ByteArray {
    val n = length.toInt()
    val out = ByteArray(n)
    if (n > 0) out.usePinned { memcpy(it.addressOf(0), bytes, length) }
    return out
}
