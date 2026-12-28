// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.content.Context
import android.content.ContextWrapper
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.pdf.PdfDocument
import android.os.Bundle
import android.os.CancellationSignal
import android.os.ParcelFileDescriptor
import android.print.PageRange
import android.print.PrintAttributes
import android.print.PrintDocumentAdapter
import android.print.PrintDocumentInfo
import android.print.PrintManager
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.files.PreviewKind
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream

/** The system print dialog (`PrintManager`): it lists the printers the person's print services find, and takes paper, copies and sides itself. */
internal object AndroidPrint {
    fun activityOf(c: Context): android.app.Activity? {
        var x: Context? = c
        while (x is ContextWrapper) { if (x is android.app.Activity) return x; x = x.baseContext }
        return null
    }

    /** Prints the PDF at [pdf] under [jobName]; false when the system has no print service or no Activity is on screen. */
    fun printPdf(activity: android.app.Activity, pdf: File, jobName: String): Boolean {
        val pm = activity.getSystemService(Context.PRINT_SERVICE) as? PrintManager ?: return false
        if (!pdf.isFile) return false
        pm.print(jobName.take(80), object : PrintDocumentAdapter() {
            override fun onLayout(old: PrintAttributes?, new: PrintAttributes?, cancel: CancellationSignal?, cb: LayoutResultCallback, extras: Bundle?) {
                if (cancel?.isCanceled == true) { cb.onLayoutCancelled(); return }
                cb.onLayoutFinished(PrintDocumentInfo.Builder(jobName.take(80)).setContentType(PrintDocumentInfo.CONTENT_TYPE_DOCUMENT).setPageCount(PrintDocumentInfo.PAGE_COUNT_UNKNOWN).build(), true)
            }
            override fun onWrite(pages: Array<out PageRange>?, dest: ParcelFileDescriptor, cancel: CancellationSignal?, cb: WriteResultCallback) {
                try {
                    FileInputStream(pdf).use { i -> FileOutputStream(dest.fileDescriptor).use { o -> i.copyTo(o) } }
                    cb.onWriteFinished(arrayOf(PageRange.ALL_PAGES))
                } catch (e: java.io.IOException) { cb.onWriteFailed(null) }
            }
        }, null)
        return true
    }

    /** One A4 page (595 x 842 points) with the image fitted and centred, for printing a photo through the same PDF path. */
    fun imageToPdf(image: File, out: File): Boolean {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(image.path, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return false
        var sample = 1
        while (bounds.outWidth / sample > 2480 || bounds.outHeight / sample > 3508) sample *= 2
        val bmp: Bitmap = BitmapFactory.decodeFile(image.path, BitmapFactory.Options().apply { inSampleSize = sample }) ?: return false
        val doc = PdfDocument()
        return try {
            val page = doc.startPage(PdfDocument.PageInfo.Builder(595, 842, 1).create())
            val scale = minOf(555f / bmp.width, 802f / bmp.height)
            val w = bmp.width * scale; val h = bmp.height * scale
            val c: Canvas = page.canvas
            c.drawBitmap(bmp, null, android.graphics.RectF((595 - w) / 2, (842 - h) / 2, (595 + w) / 2, (842 + h) / 2), Paint(Paint.FILTER_BITMAP_FLAG))
            doc.finishPage(page)
            FileOutputStream(out).use { doc.writeTo(it) }
            true
        } catch (e: java.io.IOException) { false } finally { doc.close(); bmp.recycle() }
    }

    @Composable
    fun rememberPrinter(cacheDir: File): (String, String, PreviewKind) -> Boolean {
        val activity = activityOf(LocalContext.current)
        return remember(activity) {
            { handle, name, kind ->
                val a = activity
                if (a == null) false else {
                    val src = File(handle)
                    when (kind) {
                        PreviewKind.PDF -> printPdf(a, src, name)
                        PreviewKind.IMAGE -> {
                            val tmp = File(cacheDir, "print-" + System.nanoTime() + ".pdf")
                            imageToPdf(src, tmp) && printPdf(a, tmp, name)
                        }
                        else -> false
                    }
                }
            }
        }
    }
}
