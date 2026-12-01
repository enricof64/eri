// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.ios.phone

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.UIKitInteropProperties
import androidx.compose.ui.viewinterop.UIKitView
import io.github.enricof64.eri.chatui.sources.PdfPlatform
import io.github.enricof64.eri.chatui.ios.toNSData
import kotlinx.cinterop.BetaInteropApi
import kotlinx.cinterop.ExperimentalForeignApi
import platform.PDFKit.PDFDisplayMode
import platform.PDFKit.PDFDocument
import platform.PDFKit.PDFView
import platform.PDFKit.kPDFDisplaySinglePage

/**
 * One page of a PDF with PDFKit (SPEC §156, §400): the common screen owns the previous / next buttons and the «Page 2 of 7» line, this
 * only draws the page. Single-page display, scaled to the width; the file is not written anywhere (PDFKit reads the bytes).
 */
@OptIn(ExperimentalForeignApi::class, BetaInteropApi::class)
class IosPdfPlatform : PdfPlatform {
    override fun pageCount(bytes: ByteArray): Int? =
        PDFDocument(data = bytes.toNSData()).pageCount.toInt().takeIf { it > 0 }

    @Composable
    override fun Page(bytes: ByteArray, index: Int, modifier: Modifier) {
        val doc = remember(bytes) { PDFDocument(data = bytes.toNSData()) }
        UIKitView(
            factory = {
                PDFView().apply {
                    autoScales = true
                    displayMode = kPDFDisplaySinglePage
                    displaysPageBreaks = false
                    document = doc
                    doc.pageAtIndex(index.toULong())?.let { goToPage(it) }
                }
            },
            modifier = modifier,
            update = { view -> doc.pageAtIndex(index.toULong())?.let { view.goToPage(it) } },
            properties = UIKitInteropProperties(isInteractive = true, isNativeAccessibilityEnabled = true),
        )
    }
}
