// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosbrain

import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.foundation.layout.Box
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asComposeImageBitmap
import androidx.compose.ui.graphics.toComposeImageBitmap
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.work_att_camera
import io.github.enricof64.eri.brainshell.resources.work_att_file
import io.github.enricof64.eri.brainshell.resources.work_att_gallery
import io.github.enricof64.eri.brainshell.work.FilePicker
import io.github.enricof64.eri.brainshell.work.PickedFile
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.addressOf
import kotlinx.cinterop.useContents
import kotlinx.cinterop.usePinned
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.skia.Bitmap
import org.jetbrains.skia.Canvas
import org.jetbrains.skia.Rect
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
import platform.Foundation.NSURL
import platform.Foundation.dataWithContentsOfFile
import platform.PhotosUI.PHPickerConfiguration
import platform.PhotosUI.PHPickerFilter
import platform.PhotosUI.PHPickerResult
import platform.PhotosUI.PHPickerViewController
import platform.PhotosUI.PHPickerViewControllerDelegateProtocol
import platform.UIKit.UIApplication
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
import platform.UIKit.UINavigationController
import platform.UIKit.UINavigationControllerDelegateProtocol
import platform.UIKit.UITabBarController
import platform.UIKit.UIViewController
import platform.UIKit.UIWindow
import platform.UIKit.UIWindowScene
import platform.UniformTypeIdentifiers.UTType
import platform.UniformTypeIdentifiers.UTTypeItem
import platform.darwin.NSObject
import platform.darwin.dispatch_async
import platform.darwin.dispatch_get_main_queue

/**
 * The pickers of the Lavoro screens on iOS (SPEC 681.8): photos (PHPicker, out of process: no photo-library permission is asked),
 * the camera (asks for the camera on first use) and any file (the document picker, copied into the app's temp folder).
 * Same limits as Android: at most [MAX_PICK] at a time, [WorkRules.MAX_FILE_BYTES] each, a photo is re-encoded as JPEG with its
 * long side at most [CAMERA_MAX_SIDE] and no metadata (`UIImageJPEGRepresentation` writes none: no position leaves the phone).
 */
@Composable
internal fun rememberIosFilePicker(onPicked: (List<PickedFile>) -> Unit, onTooBig: (String) -> Unit): FilePicker {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val picked by rememberUpdatedState(onPicked)
    val refused by rememberUpdatedState(onTooBig)
    val session = remember { PickSession() }
    val deliver: (PickOutcome) -> Unit = { out ->
        out.tooBig.forEach { refused(it) }
        if (out.files.isNotEmpty()) picked(out.files)
    }
    val gallery = stringResource(Res.string.work_att_gallery)
    val camera = stringResource(Res.string.work_att_camera)
    val file = stringResource(Res.string.work_att_file)
    return remember(c) {
        FilePicker(show = { open = true }) {
            Box {
                DropdownMenu(expanded = open, onDismissRequest = { open = false }, containerColor = c.s1) {
                    DropdownMenuItem(
                        text = { Text(gallery, color = c.t1) }, leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null, tint = c.t2) },
                        onClick = { open = false; session.photos(MAX_PICK, deliver) },
                    )
                    DropdownMenuItem(
                        text = { Text(camera, color = c.t1) }, leadingIcon = { Icon(Icons.Rounded.PhotoCamera, null, tint = c.t2) },
                        onClick = { open = false; session.camera(deliver) },
                    )
                    DropdownMenuItem(
                        text = { Text(file, color = c.t1) }, leadingIcon = { Icon(Icons.Rounded.InsertDriveFile, null, tint = c.t2) },
                        onClick = { open = false; session.documents(MAX_PICK, deliver) },
                    )
                }
            }
        }
    }
}

private const val MAX_PICK = 10
private const val CAMERA_MAX_SIDE = 2560.0

internal class PickOutcome(val files: List<PickedFile>, val tooBig: List<String>)

/** A photo as the server takes it. Null = it cannot be encoded. */
@OptIn(ExperimentalForeignApi::class)
private fun jpegOf(img: UIImage): ByteArray? {
    val (w, h) = img.size.useContents { width to height }
    if (w <= 0.0 || h <= 0.0) return null
    val scale = minOf(1.0, CAMERA_MAX_SIDE / maxOf(w, h))
    UIGraphicsBeginImageContextWithOptions(CGSizeMake(w * scale, h * scale), false, 1.0)
    img.drawInRect(CGRectMake(0.0, 0.0, w * scale, h * scale))
    val scaled = UIGraphicsGetImageFromCurrentImageContext()
    UIGraphicsEndImageContext()
    return UIImageJPEGRepresentation(scaled ?: img, 0.85)?.toByteArray()
}

@OptIn(ExperimentalForeignApi::class)
private fun NSData.toByteArray(): ByteArray {
    val n = length.toInt()
    if (n == 0) return ByteArray(0)
    val out = ByteArray(n)
    out.usePinned { platform.posix.memcpy(it.addressOf(0), bytes, length) }
    return out
}

private fun photoOutcome(images: List<UIImage?>): PickOutcome {
    val files = mutableListOf<PickedFile>(); val big = mutableListOf<String>()
    images.forEachIndexed { i, img ->
        val jpeg = img?.let(::jpegOf) ?: return@forEachIndexed
        val name = WorkRules.fileName(null, "image/jpeg", "foto-${i + 1}")
        if (jpeg.size > WorkRules.MAX_FILE_BYTES) big += name else files += PickedFile(name, "image/jpeg", jpeg)
    }
    return PickOutcome(files, big)
}

/** The three pickers with their delegates kept alive (UIKit holds delegates weakly; the Kotlin/Native GC would drop them). */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
internal class PickSession {
    private var keep: Any? = null

    fun photos(max: Int, done: (PickOutcome) -> Unit) {
        val config = PHPickerConfiguration().apply { filter = PHPickerFilter.imagesFilter; selectionLimit = max.toLong() }
        val picker = PHPickerViewController(configuration = config)
        val d = object : NSObject(), PHPickerViewControllerDelegateProtocol {
            override fun picker(picker: PHPickerViewController, didFinishPicking: List<*>) {
                picker.dismissViewControllerAnimated(true, completion = null)
                val results = didFinishPicking.filterIsInstance<PHPickerResult>()
                keep = null
                if (results.isEmpty()) return
                val slots = arrayOfNulls<UIImage>(results.size)
                var left = results.size
                results.forEachIndexed { i, r ->
                    r.itemProvider.loadDataRepresentationForTypeIdentifier("public.image") { data, _ ->
                        val img = data?.let { UIImage(data = it) }
                        dispatch_async(dispatch_get_main_queue()) {
                            slots[i] = img
                            if (--left == 0) done(photoOutcome(slots.toList()))
                        }
                    }
                }
            }
        }
        keep = d; picker.delegate = d
        present(picker)
    }

    fun camera(done: (PickOutcome) -> Unit) {
        if (!UIImagePickerController.isSourceTypeAvailable(UIImagePickerControllerSourceType.UIImagePickerControllerSourceTypeCamera)) return
        fun show() {
            val picker = UIImagePickerController().apply { sourceType = UIImagePickerControllerSourceType.UIImagePickerControllerSourceTypeCamera }
            val d = object : NSObject(), UIImagePickerControllerDelegateProtocol, UINavigationControllerDelegateProtocol {
                override fun imagePickerController(picker: UIImagePickerController, didFinishPickingMediaWithInfo: Map<Any?, *>) {
                    picker.dismissViewControllerAnimated(true, completion = null)
                    keep = null
                    done(photoOutcome(listOf(didFinishPickingMediaWithInfo[UIImagePickerControllerOriginalImage] as? UIImage)))
                }

                override fun imagePickerControllerDidCancel(picker: UIImagePickerController) {
                    picker.dismissViewControllerAnimated(true, completion = null); keep = null
                }
            }
            keep = d; picker.delegate = d
            present(picker)
        }
        when (AVCaptureDevice.authorizationStatusForMediaType(AVMediaTypeVideo)) {
            AVAuthorizationStatusAuthorized -> show()
            AVAuthorizationStatusNotDetermined -> AVCaptureDevice.requestAccessForMediaType(AVMediaTypeVideo) { ok ->
                dispatch_async(dispatch_get_main_queue()) { if (ok) show() }
            }
            else -> Unit   // denied: the Settings app is where to change it; the camera simply does not open
        }
    }

    fun documents(max: Int, done: (PickOutcome) -> Unit) {
        val picker = UIDocumentPickerViewController(forOpeningContentTypes = listOf(UTTypeItem), asCopy = true).apply { allowsMultipleSelection = max > 1 }
        val d = object : NSObject(), UIDocumentPickerDelegateProtocol {
            override fun documentPicker(controller: UIDocumentPickerViewController, didPickDocumentsAtURLs: List<*>) {
                keep = null
                val files = mutableListOf<PickedFile>(); val big = mutableListOf<String>()
                didPickDocumentsAtURLs.filterIsInstance<NSURL>().take(max).forEach { url ->
                    val path = url.path ?: return@forEach
                    val name = url.lastPathComponent ?: "file"
                    val size = (NSFileManager.defaultManager.attributesOfItemAtPath(path, error = null)?.get(NSFileSize) as? NSNumber)?.longLongValue ?: 0L
                    if (size > WorkRules.MAX_FILE_BYTES) { big += name; return@forEach }
                    val bytes = NSData.dataWithContentsOfFile(path)?.toByteArray() ?: return@forEach
                    if (bytes.isEmpty()) return@forEach
                    val ext = name.substringAfterLast('.', "")
                    val mime = (if (ext.isEmpty()) null else UTType.typeWithFilenameExtension(ext)?.preferredMIMEType) ?: "application/octet-stream"
                    files += PickedFile(WorkRules.fileName(name, mime, "file"), mime, bytes)
                    NSFileManager.defaultManager.removeItemAtPath(path, error = null)
                }
                done(PickOutcome(files, big))
            }

            override fun documentPickerWasCancelled(controller: UIDocumentPickerViewController) { keep = null }
        }
        keep = d; picker.delegate = d
        present(picker)
    }

    private fun present(vc: UIViewController) {
        val top = topViewController() ?: run { keep = null; return }
        top.presentViewController(vc, animated = true, completion = null)
    }
}

private fun topViewController(): UIViewController? {
    val window: UIWindow? = UIApplication.sharedApplication.connectedScenes
        .filterIsInstance<UIWindowScene>().flatMap { it.windows.filterIsInstance<UIWindow>() }.firstOrNull { it.isKeyWindow() }
    var vc = window?.rootViewController
    while (true) {
        vc = when {
            vc?.presentedViewController != null -> vc.presentedViewController
            vc is UINavigationController -> vc.visibleViewController ?: return vc
            vc is UITabBarController -> vc.selectedViewController ?: return vc
            else -> return vc
        }
    }
}

/** A picture of an attachment decoded for the ticket sheet: its long side at most [maxSide] (null = it cannot be decoded). */
internal fun decodeIosImage(bytes: ByteArray, maxSide: Int): ImageBitmap? = runCatching {
    val img = org.jetbrains.skia.Image.makeFromEncoded(bytes)
    val long = maxOf(img.width, img.height)
    if (long <= maxSide) return@runCatching img.toComposeImageBitmap()
    val s = maxSide.toFloat() / long
    val w = maxOf(1, (img.width * s).toInt()); val h = maxOf(1, (img.height * s).toInt())
    val bmp = Bitmap().apply { allocN32Pixels(w, h) }
    Canvas(bmp).drawImageRect(img, Rect.makeWH(w.toFloat(), h.toFloat()))
    bmp.asComposeImageBitmap()
}.getOrNull()
