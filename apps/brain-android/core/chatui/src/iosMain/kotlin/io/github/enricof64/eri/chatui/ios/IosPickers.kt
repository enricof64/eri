// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.ios

import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.toComposeImageBitmap
import io.github.enricof64.eri.chat.data.AttachmentRules
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chatui.composer.PickResult
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.useContents
import kotlinx.cinterop.usePinned
import org.jetbrains.skia.Image as SkiaImage
import platform.AVFoundation.AVAuthorizationStatusAuthorized
import platform.AVFoundation.AVAuthorizationStatusNotDetermined
import platform.AVFoundation.AVCaptureDevice
import platform.AVFoundation.AVMediaTypeVideo
import platform.AVFoundation.authorizationStatusForMediaType
import platform.AVFoundation.requestAccessForMediaType
import platform.CoreGraphics.CGRectMake
import platform.CoreGraphics.CGSizeMake
import platform.Foundation.NSData
import platform.Foundation.NSFileManager
import platform.Foundation.NSFileSize
import platform.Foundation.NSNumber
import platform.Foundation.NSTemporaryDirectory
import platform.Foundation.NSURL
import platform.Foundation.NSUUID
import platform.Foundation.create
import platform.Foundation.dataWithContentsOfFile
import platform.Foundation.writeToFile
import platform.PhotosUI.PHPickerConfiguration
import platform.PhotosUI.PHPickerFilter
import platform.PhotosUI.PHPickerResult
import platform.PhotosUI.PHPickerViewController
import platform.PhotosUI.PHPickerViewControllerDelegateProtocol
import platform.UIKit.UIDocumentPickerDelegateProtocol
import platform.UIKit.UIDocumentPickerViewController
import platform.UIKit.UIGraphicsBeginImageContextWithOptions
import platform.UIKit.UIGraphicsEndImageContext
import platform.UIKit.UIGraphicsGetImageFromCurrentImageContext
import platform.UIKit.UIImage
import platform.UIKit.UIImageJPEGRepresentation
import platform.UIKit.UIImagePickerController
import platform.UIKit.UIImagePickerControllerDelegateProtocol
import platform.UIKit.UIImagePickerControllerOriginalImage
import platform.UIKit.UIImagePickerControllerSourceType
import platform.UIKit.UINavigationControllerDelegateProtocol
import platform.UniformTypeIdentifiers.UTType
import platform.UniformTypeIdentifiers.UTTypeItem
import platform.darwin.NSObject
import platform.darwin.dispatch_async
import platform.darwin.dispatch_get_main_queue

/** Where the picked items live until they are sent (or removed): one folder in the app's temporary directory. */
@OptIn(ExperimentalForeignApi::class)
internal object AttachStore {
    private val dir = NSTemporaryDirectory() + "chat-attach/"

    /** The temp folder is emptied at launch: nothing from an earlier run is worth keeping. */
    fun reset() {
        NSFileManager.defaultManager.removeItemAtPath(dir, error = null)
        NSFileManager.defaultManager.createDirectoryAtPath(dir, withIntermediateDirectories = true, attributes = null, error = null)
    }

    fun write(name: String, bytes: ByteArray): String? {
        NSFileManager.defaultManager.createDirectoryAtPath(dir, withIntermediateDirectories = true, attributes = null, error = null)
        val path = dir + NSUUID().UUIDString + "-" + name
        return if (bytes.toNSData().writeToFile(path, atomically = true)) path else null
    }

    fun delete(path: String) { NSFileManager.defaultManager.removeItemAtPath(path, error = null) }

    fun read(path: String): ByteArray? = NSData.dataWithContentsOfFile(path)?.toBytes()

    fun size(path: String): Long? = (NSFileManager.defaultManager.attributesOfItemAtPath(path, error = null)?.get(NSFileSize) as? NSNumber)?.longLongValue
}

@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
fun ByteArray.toNSData(): NSData =
    if (isEmpty()) NSData() else usePinned { NSData.create(bytes = it.addressOf(0), length = size.toULong()) }

/** A photo as the server takes it: JPEG, at most 2048 px on the long side (HEIC is not accepted; Android does the same re-encode). */
@OptIn(ExperimentalForeignApi::class)
internal fun prepareJpeg(img: UIImage, maxSide: Double = 2048.0, quality: Double = 0.85): ByteArray? {
    val (w, h) = img.size.useContents { width to height }
    if (w <= 0.0 || h <= 0.0) return null
    val scale = minOf(1.0, maxSide / maxOf(w, h))
    UIGraphicsBeginImageContextWithOptions(CGSizeMake(w * scale, h * scale), false, 1.0)
    img.drawInRect(CGRectMake(0.0, 0.0, w * scale, h * scale))
    val scaled = UIGraphicsGetImageFromCurrentImageContext()
    UIGraphicsEndImageContext()
    return UIImageJPEGRepresentation(scaled ?: img, quality)?.toBytes()
}

/** A 96 px preview for the chip (decoded by Skia; the full photo is never held as a bitmap). */
internal fun thumbnailOf(img: UIImage): ImageBitmap? {
    val small = prepareJpeg(img, maxSide = 96.0, quality = 0.7) ?: return null
    return runCatching { SkiaImage.makeFromEncoded(small).toComposeImageBitmap() }.getOrNull()
}

/** Keeps [img] as a JPEG file and gives back the attachment (or null when it cannot be written). */
internal fun photoAttachment(img: UIImage, name: String): PendingAttachment? {
    val jpeg = prepareJpeg(img) ?: return null
    val path = AttachStore.write(name, jpeg) ?: return null
    return PendingAttachment(NSUUID().UUIDString, path, name, "image/jpeg", jpeg.size.toLong(), thumbnailOf(img))
}

// ── photo library: PHPicker (out of process, no photo-library permission is asked) ──

@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal class PhotoPicker {
    private var delegate: Delegate? = null

    fun pick(max: Int, onResult: (PickResult) -> Unit) {
        val config = PHPickerConfiguration()
        config.filter = PHPickerFilter.imagesFilter
        config.selectionLimit = max.toLong()
        val picker = PHPickerViewController(configuration = config)
        val d = Delegate { r -> delegate = null; onResult(r) }
        delegate = d
        picker.delegate = d
        val top = topViewController()
        if (top == null) { delegate = null; onResult(PickResult.Failed); return }
        top.presentViewController(picker, animated = true, completion = null)
    }

    private class Delegate(private val done: (PickResult) -> Unit) : NSObject(), PHPickerViewControllerDelegateProtocol {
        override fun picker(picker: PHPickerViewController, didFinishPicking: List<*>) {
            picker.dismissViewControllerAnimated(true, completion = null)
            val results = didFinishPicking.filterIsInstance<PHPickerResult>()
            if (results.isEmpty()) { done(PickResult.Cancelled); return }
            val slots = arrayOfNulls<PendingAttachment>(results.size)
            var left = results.size
            results.forEachIndexed { i, r ->
                r.itemProvider.loadDataRepresentationForTypeIdentifier("public.image") { data, _ ->
                    // off the main thread: decode, shrink and write the file here, then report on the main thread
                    val att = data?.let { UIImage(data = it) }?.let { photoAttachment(it, "photo-${i + 1}.jpg") }
                    dispatch_async(dispatch_get_main_queue()) {
                        slots[i] = att
                        if (--left == 0) {
                            val got = slots.filterNotNull()
                            done(if (got.isEmpty()) PickResult.Failed else PickResult.Picked(got))
                        }
                    }
                }
            }
        }
    }
}

// ── camera ──

@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal class CameraPicker {
    private var delegate: Delegate? = null

    val available: Boolean get() = UIImagePickerController.isSourceTypeAvailable(UIImagePickerControllerSourceType.UIImagePickerControllerSourceTypeCamera)

    fun take(onResult: (PickResult) -> Unit) {
        if (!available) { onResult(PickResult.Failed); return }
        when (AVCaptureDevice.authorizationStatusForMediaType(AVMediaTypeVideo)) {
            AVAuthorizationStatusAuthorized -> present(onResult)
            AVAuthorizationStatusNotDetermined -> AVCaptureDevice.requestAccessForMediaType(AVMediaTypeVideo) { ok ->
                dispatch_async(dispatch_get_main_queue()) { if (ok) present(onResult) else onResult(PickResult.CameraDenied) }
            }
            else -> onResult(PickResult.CameraDenied)
        }
    }

    private fun present(onResult: (PickResult) -> Unit) {
        val picker = UIImagePickerController()
        picker.sourceType = UIImagePickerControllerSourceType.UIImagePickerControllerSourceTypeCamera
        val d = Delegate { r -> delegate = null; onResult(r) }
        delegate = d
        picker.delegate = d
        val top = topViewController()
        if (top == null) { delegate = null; onResult(PickResult.Failed); return }
        top.presentViewController(picker, animated = true, completion = null)
    }

    private class Delegate(private val done: (PickResult) -> Unit) : NSObject(), UIImagePickerControllerDelegateProtocol, UINavigationControllerDelegateProtocol {
        override fun imagePickerController(picker: UIImagePickerController, didFinishPickingMediaWithInfo: Map<Any?, *>) {
            picker.dismissViewControllerAnimated(true, completion = null)
            val img = didFinishPickingMediaWithInfo[UIImagePickerControllerOriginalImage] as? UIImage
            val att = img?.let { photoAttachment(it, "photo.jpg") }
            done(if (att == null) PickResult.Failed else PickResult.Picked(listOf(att)))
        }

        override fun imagePickerControllerDidCancel(picker: UIImagePickerController) {
            picker.dismissViewControllerAnimated(true, completion = null)
            done(PickResult.Cancelled)
        }
    }
}

// ── files: the document picker (iCloud Drive, On My iPhone, other providers), copied into the app ──

@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal class FilePicker {
    private var delegate: Delegate? = null

    fun pick(max: Int, onResult: (PickResult) -> Unit) {
        val picker = UIDocumentPickerViewController(forOpeningContentTypes = listOf(UTTypeItem), asCopy = true)
        picker.allowsMultipleSelection = max > 1
        val d = Delegate(max) { r -> delegate = null; onResult(r) }
        delegate = d
        picker.delegate = d
        val top = topViewController()
        if (top == null) { delegate = null; onResult(PickResult.Failed); return }
        top.presentViewController(picker, animated = true, completion = null)
    }

    private class Delegate(private val max: Int, private val done: (PickResult) -> Unit) : NSObject(), UIDocumentPickerDelegateProtocol {
        override fun documentPicker(controller: UIDocumentPickerViewController, didPickDocumentsAtURLs: List<*>) {
            // the document picker cannot limit the selection: `asCopy` already copied every file into the app, so what does not fit is deleted at once
            val (kept, surplus) = AttachmentRules.capPicked(didPickDocumentsAtURLs.filterIsInstance<NSURL>(), max)
            surplus.forEach { u -> u.path?.let(AttachStore::delete) }
            val items = kept.mapNotNull { url ->
                val path = url.path ?: return@mapNotNull null
                val name = url.lastPathComponent ?: "file"
                PendingAttachment(NSUUID().UUIDString, path, name, mimeOf(name), AttachStore.size(path))
            }
            done(if (items.isEmpty()) PickResult.Failed else PickResult.Picked(items))
        }

        override fun documentPickerWasCancelled(controller: UIDocumentPickerViewController) = done(PickResult.Cancelled)
    }

    companion object {
        fun mimeOf(name: String): String {
            val ext = name.substringAfterLast('.', "")
            return (if (ext.isEmpty()) null else UTType.typeWithFilenameExtension(ext)?.preferredMIMEType) ?: "application/octet-stream"
        }
    }
}
