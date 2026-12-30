// SPDX-License-Identifier: MPL-2.0
@file:OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)

package io.github.enricof64.eri.filesui.scan

import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.filesui.IosFiles
import io.github.enricof64.eri.filesui.PickedFile
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.docscan_close
import io.github.enricof64.eri.filesui.resources.docscan_failed
import io.github.enricof64.eri.filesui.resources.scan_file_prefix
import io.github.enricof64.eri.filesui.toByteArray
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.autoreleasepool
import kotlinx.cinterop.useContents
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.stringResource
import platform.CoreGraphics.CGRectMake
import platform.CoreGraphics.CGSizeMake
import platform.Foundation.NSCalendar
import platform.Foundation.NSCalendarUnitDay
import platform.Foundation.NSCalendarUnitHour
import platform.Foundation.NSCalendarUnitMinute
import platform.Foundation.NSCalendarUnitMonth
import platform.Foundation.NSCalendarUnitYear
import platform.Foundation.NSDate
import platform.Foundation.NSError
import platform.UIKit.UIGraphicsBeginImageContextWithOptions
import platform.UIKit.UIGraphicsEndImageContext
import platform.UIKit.UIGraphicsGetImageFromCurrentImageContext
import platform.UIKit.UIImage
import platform.UIKit.UIImageJPEGRepresentation
import platform.VisionKit.VNDocumentCameraScan
import platform.VisionKit.VNDocumentCameraViewController
import platform.VisionKit.VNDocumentCameraViewControllerDelegateProtocol
import platform.darwin.NSObject

/**
 * "Scan a document" on iOS: the system document camera (VisionKit) finds the sheet, straightens it and offers retake, crop, rotate and
 * filters for every page, so there is no editor of our own here (the Android flow has one, spec 1011). The pages become ONE PDF with the
 * same writer, quality presets and naming as Android ([ScanPdf], [ScanQuality], [ScanNames]); the finished file goes to [onScanned] as a
 * staged file and the caller's upload (its space and folder choice) is unchanged. Null when this device has no document camera (simulator).
 */
@Composable
internal fun rememberIosDocumentScanner(stage: (name: String, bytes: ByteArray) -> PickedFile?, onScanned: (PickedFile) -> Unit): (() -> Unit)? {
    val supported = remember { VNDocumentCameraViewController.isSupported() }
    if (!supported) return null
    val scope = rememberCoroutineScope()
    var scan by remember { mutableStateOf<VNDocumentCameraScan?>(null) }
    var saving by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    val prefix = stringResource(Res.string.scan_file_prefix)
    // the camera keeps its delegate weakly: the one on screen is held here
    val holder = remember { arrayOfNulls<ScanDelegate>(1) }
    val latest = remember { arrayOf(onScanned) }.also { it[0] = onScanned }

    scan?.let { taken ->
        ScanNameDialog(
            defaultName = remember { NSCalendar.currentCalendar.components(
                NSCalendarUnitYear or NSCalendarUnitMonth or NSCalendarUnitDay or NSCalendarUnitHour or NSCalendarUnitMinute, NSDate()
            ).let { c -> ScanNames.defaultName(prefix, c.year.toInt(), c.month.toInt(), c.day.toInt(), c.hour.toInt(), c.minute.toInt()) } },
            saving = saving,
            onCancel = { if (!saving) scan = null },
            onSave = { typed, quality ->
                saving = true
                scope.launch {
                    val name = ScanNames.fileName(typed, prefix)
                    val staged = withContext(Dispatchers.Default) { runCatching { makePdf(taken, quality) }.getOrNull()?.let { stage(name, it) } }
                    saving = false
                    scan = null
                    if (staged != null) latest[0](staged) else failed = true
                }
            },
        )
    }
    if (failed) AlertDialog(
        onDismissRequest = { failed = false },
        text = { Text(stringResource(Res.string.docscan_failed)) },
        confirmButton = { TextButton({ failed = false }) { Text(stringResource(Res.string.docscan_close)) } },
    )
    return {
        val top = IosFiles.topViewController()
        if (top != null) {
            val camera = VNDocumentCameraViewController()
            val d = ScanDelegate(onDone = { scan = it }, onFail = { failed = true }).also { holder[0] = it }
            camera.delegate = d
            top.presentViewController(camera, animated = true, completion = null)
        }
    }
}

/** The pages of [scan] as one PDF: each page scaled to the preset's long side and encoded as a JPEG, one at a time (memory). */
private fun makePdf(scan: VNDocumentCameraScan, quality: ScanQuality): ByteArray {
    val pages = ArrayList<PdfJpegPage>()
    for (i in 0 until scan.pageCount.toInt()) {
        autoreleasepool {
            val img = scan.imageOfPageAtIndex(i.toULong())
            val (w, h) = img.size.useContents { (width * img.scale).toInt() to (height * img.scale).toInt() }
            val (tw, th) = ScanSizing.fit(w, h, quality.maxSide)
            // drawn into an opaque RGB bitmap: the JPEG is then always baseline RGB, which is what the PDF writer declares
            UIGraphicsBeginImageContextWithOptions(CGSizeMake(tw.toDouble(), th.toDouble()), true, 1.0)
            img.drawInRect(CGRectMake(0.0, 0.0, tw.toDouble(), th.toDouble()))
            val flat: UIImage? = UIGraphicsGetImageFromCurrentImageContext()
            UIGraphicsEndImageContext()
            val data = flat?.let { UIImageJPEGRepresentation(it, quality.jpegQuality / 100.0) }
            if (data != null) pages.add(PdfJpegPage(data.toByteArray(), tw, th))
        }
    }
    check(pages.isNotEmpty()) { "no page could be read" }
    return ScanPdf.build(pages)
}

private class ScanDelegate(private val onDone: (VNDocumentCameraScan) -> Unit, private val onFail: () -> Unit) :
    NSObject(), VNDocumentCameraViewControllerDelegateProtocol {
    override fun documentCameraViewController(controller: VNDocumentCameraViewController, didFinishWithScan: VNDocumentCameraScan) {
        controller.dismissViewControllerAnimated(true, completion = null)
        if (didFinishWithScan.pageCount > 0u) onDone(didFinishWithScan)
    }

    override fun documentCameraViewControllerDidCancel(controller: VNDocumentCameraViewController) {
        controller.dismissViewControllerAnimated(true, completion = null)
    }

    override fun documentCameraViewController(controller: VNDocumentCameraViewController, didFailWithError: NSError) {
        controller.dismissViewControllerAnimated(true, completion = null)
        onFail()
    }
}
