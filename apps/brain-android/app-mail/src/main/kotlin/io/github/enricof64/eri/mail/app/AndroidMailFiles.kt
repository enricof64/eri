// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import android.content.Context
import android.content.Intent
import android.annotation.SuppressLint
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.FileProvider
import io.github.enricof64.eri.mailui.MailFiles
import java.io.ByteArrayInputStream
import java.io.File

/**
 * Opens or shares an attachment the server already scanned. The bytes are written to the app's cache folder (never to shared storage), one file
 * at a time (the folder is emptied before each write and when the person signs out) and handed over through the non-exported FileProvider with
 * a read grant for that one file.
 */
class AndroidMailFiles(private val context: Context) : MailFiles {
    override fun open(name: String, mime: String, bytes: ByteArray): Boolean = send(name, mime, bytes) { uri, type ->
        Intent(Intent.ACTION_VIEW).setDataAndType(uri, type).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    }

    override fun share(name: String, mime: String, bytes: ByteArray): Boolean = send(name, mime, bytes) { uri, type ->
        Intent.createChooser(Intent(Intent.ACTION_SEND).setType(type).putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), null)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    }

    private fun send(name: String, mime: String, bytes: ByteArray, intent: (android.net.Uri, String) -> Intent): Boolean = try {
        purge(context)
        val dir = File(context.cacheDir, DIR).apply { mkdirs() }
        val file = File(dir, safeName(name)).apply { writeBytes(bytes) }
        val uri = FileProvider.getUriForFile(context, context.packageName + ".mailfiles", file)
        context.startActivity(intent(uri, mime.ifBlank { "application/octet-stream" }))
        true
    } catch (e: Exception) { false }          // no app can take this kind of file, or the disk is full: the screen says so

    companion object {
        const val DIR = "mail-files"

        /** A file name that cannot leave the folder: no path, no leading dot, at most 80 characters. */
        fun safeName(name: String): String =
            name.substringAfterLast('/').substringAfterLast('\\').replace(Regex("[^A-Za-z0-9._ -]"), "_").trim().trimStart('.').take(80).ifBlank { "attachment" }

        fun purge(context: Context) { File(context.cacheDir, DIR).deleteRecursively() }
    }
}

/**
 * The server's sanitised HTML in a WebView that cannot reach anything: no script, no network (loads are blocked, every sub-request is answered
 * empty), no file or content access, no navigation. Remote images and trackers therefore never load, whatever the HTML says.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun MailHtmlView(html: String, modifier: Modifier) {
    AndroidView(modifier = modifier, factory = { ctx ->
        WebView(ctx).apply {
            settings.apply {
                javaScriptEnabled = false
                allowFileAccess = false; allowContentAccess = false
                domStorageEnabled = false; databaseEnabled = false
                blockNetworkLoads = true; blockNetworkImage = true
                cacheMode = WebSettings.LOAD_NO_CACHE
                setSupportZoom(true); builtInZoomControls = true; displayZoomControls = false
                loadWithOverviewMode = true; useWideViewPort = true
            }
            setBackgroundColor(android.graphics.Color.WHITE)
            // the caller gives no fixed height: when the page is laid out the view asks for its content height
            webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView, url: String?) { view.requestLayout() }
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse =
                    WebResourceResponse("text/plain", "utf-8", ByteArrayInputStream(ByteArray(0)))
            }
        }
    }, update = { it.loadDataWithBaseURL(null, html, "text/html", "utf-8", null) })
}
