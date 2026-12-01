// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosnote

import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asSkiaBitmap
import io.github.enricof64.eri.notes.ui.NoteInk
import io.github.enricof64.eri.notes.ui.NoteTools
import org.jetbrains.skia.EncodedImageFormat
import org.jetbrains.skia.Image as SkiaImage
import io.github.enricof64.eri.notes.ui.PickedImage
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.useContents
import kotlinx.cinterop.usePinned
import platform.CoreGraphics.CGRectMake
import platform.CoreGraphics.CGSizeMake
import kotlinx.cinterop.alloc
import kotlinx.cinterop.memScoped
import kotlinx.cinterop.ObjCObjectVar
import kotlinx.cinterop.ptr
import kotlinx.cinterop.value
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
import platform.PhotosUI.PHPickerConfiguration
import platform.PhotosUI.PHPickerFilter
import platform.PhotosUI.PHPickerResult
import platform.PhotosUI.PHPickerViewController
import platform.PhotosUI.PHPickerViewControllerDelegateProtocol
import platform.UIKit.UIApplication
import platform.UIKit.UISceneActivationStateForegroundActive
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene
import platform.UIKit.UIGraphicsBeginImageContextWithOptions
import platform.UIKit.UIGraphicsEndImageContext
import platform.UIKit.UIGraphicsGetImageFromCurrentImageContext
import platform.UIKit.UIImage
import platform.UIKit.UIImageJPEGRepresentation
import platform.UIKit.UIViewController
import platform.darwin.NSObject
import platform.darwin.dispatch_async
import platform.darwin.dispatch_get_main_queue
import platform.posix.memcpy

/**
 * The iOS side of the editor's tools: the system photo picker (PHPicker: out of process, no photo-library permission asked).
 * [cannedImage] (debug fixture runs only): the picker returns this PNG at once, so a screenshot run needs no taps in the picker.
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal class IosNoteTools(private val cannedImage: ByteArray? = null) : NoteTools {
    override val canPickImage: Boolean get() = true

    override val ink: NoteInk = object : NoteInk {
        override fun encodePng(bitmap: ImageBitmap): ByteArray? {
            val image = SkiaImage.makeFromBitmap(bitmap.asSkiaBitmap())
            val data = image.encodeToData(EncodedImageFormat.PNG)
            image.close()
            return data?.bytes
        }
    }

    override val canDictate: Boolean get() = true

    override val language: String? get() = (NSLocale.preferredLanguages.firstOrNull() as? String)?.substringBefore("-")

    private var recorder: AVAudioRecorder? = null
    private var file: NSURL? = null

    override fun startRecording(onStarted: (Boolean) -> Unit) {
        if (cannedImage != null) { onStarted(true); return }
        AVAudioSession.sharedInstance().requestRecordPermission { granted ->
            dispatch_async(dispatch_get_main_queue()) { onStarted(granted && begin()) }
        }
    }

    /** 16 kHz mono 16-bit PCM into a temporary WAV: what the server's dictation takes (same as Android). */
    private fun begin(): Boolean = memScoped {
        val session = AVAudioSession.sharedInstance()
        val err = alloc<ObjCObjectVar<NSError?>>()
        if (!session.setCategory(AVAudioSessionCategoryPlayAndRecord, error = err.ptr)) return@memScoped false
        if (!session.setActive(true, error = err.ptr)) return@memScoped false
        val url = NSURL.fileURLWithPath(NSTemporaryDirectory() + "dictation.wav")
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
        if (cannedImage != null) return byteArrayOf(0, 0, 0, 0)
        val r = recorder ?: return null
        r.stop()
        recorder = null
        AVAudioSession.sharedInstance().setActive(false, error = null)
        val url = file ?: return null
        val bytes = NSData.dataWithContentsOfURL(url)?.toBytes()
        NSFileManager.defaultManager.removeItemAtURL(url, error = null)
        // a header only (44 bytes) = nothing was recorded
        return bytes?.takeIf { it.size > 44 }
    }

    /** The delegate is only weakly held by the picker: keep it until the person is done. */
    private var delegate: PickerDelegate? = null

    override fun pickImage(onResult: (PickedImage?) -> Unit) {
        if (cannedImage != null) { onResult(PickedImage(cannedImage, "image/png")); return }
        val config = PHPickerConfiguration()
        config.filter = PHPickerFilter.imagesFilter
        config.selectionLimit = 1
        val picker = PHPickerViewController(configuration = config)
        val d = PickerDelegate { picked -> delegate = null; onResult(picked) }
        delegate = d
        picker.delegate = d
        topViewController()?.presentViewController(picker, animated = true, completion = null)
    }
}

@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
private class PickerDelegate(private val done: (PickedImage?) -> Unit) : NSObject(), PHPickerViewControllerDelegateProtocol {
    override fun picker(picker: PHPickerViewController, didFinishPicking: List<*>) {
        picker.dismissViewControllerAnimated(true, completion = null)
        val result = didFinishPicking.firstOrNull() as? PHPickerResult ?: return done(null)
        result.itemProvider.loadDataRepresentationForTypeIdentifier("public.image") { data, _ ->
            val picked = data?.let { prepare(it) }
            dispatch_async(dispatch_get_main_queue()) { done(picked) }
        }
    }
}

/** A photo as the server takes it: JPEG, at most 2048 px on the long side (HEIC is not accepted; Android does the same re-encode). */
@OptIn(ExperimentalForeignApi::class)
private fun prepare(data: NSData): PickedImage? {
    val img = UIImage(data = data)
    val (w, h) = img.size.useContents { width to height }
    if (w <= 0.0 || h <= 0.0) return null
    val scale = minOf(1.0, 2048.0 / maxOf(w, h))
    UIGraphicsBeginImageContextWithOptions(CGSizeMake(w * scale, h * scale), false, 1.0)
    img.drawInRect(CGRectMake(0.0, 0.0, w * scale, h * scale))
    val scaled = UIGraphicsGetImageFromCurrentImageContext()
    UIGraphicsEndImageContext()
    val jpeg = UIImageJPEGRepresentation(scaled ?: img, 0.85) ?: return null
    return PickedImage(jpeg.toBytes(), "image/jpeg")
}

@OptIn(ExperimentalForeignApi::class)
internal fun NSData.toBytes(): ByteArray {
    val n = length.toInt()
    val out = ByteArray(n)
    if (n > 0) out.usePinned { memcpy(it.addressOf(0), bytes, length) }
    return out
}

/**
 * The view controller to present from. `keyWindow` is nil in a scene-based app on current iOS (the share sheet and the photo picker
 * silently did nothing), so the window comes from the foreground scene.
 */
internal fun topViewController(): UIViewController? {
    val scenes = UIApplication.sharedApplication.connectedScenes.filterIsInstance<UIWindowScene>()
    val scene = scenes.firstOrNull { it.activationState == UISceneActivationStateForegroundActive } ?: scenes.firstOrNull()
    val window = scene?.windows?.filterIsInstance<UIWindow>()?.firstOrNull { it.isKeyWindow() } ?: scene?.windows?.firstOrNull() as? UIWindow
    var top: UIViewController? = window?.rootViewController
    while (top?.presentedViewController != null) top = top.presentedViewController
    return top
}
