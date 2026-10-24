package io.github.enricof64.eri.chat.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentResolver
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.Uri
import android.provider.OpenableColumns
import android.speech.tts.TextToSpeech
import android.util.Size
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.core.net.toUri
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.AttachmentRules
import io.github.enricof64.eri.chat.data.PendingAttachment
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.util.Locale
import java.util.UUID

/** Plain text to the clipboard. */
fun copyToClipboard(context: Context, label: String, text: String) {
    context.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText(label, text))
}

/** The system share sheet with [text]. */
fun shareText(context: Context, title: String, text: String) {
    val send = Intent(Intent.ACTION_SEND).apply {
        type = "text/plain"
        putExtra(Intent.EXTRA_SUBJECT, title)
        putExtra(Intent.EXTRA_TEXT, text)
    }
    context.startActivity(Intent.createChooser(send, title).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
}

/** Network state, live: `false` shows the offline banner. */
@Composable
fun rememberOnline(): State<Boolean> {
    val context = LocalContext.current
    val cm = remember { context.getSystemService(ConnectivityManager::class.java) }
    val state = remember {
        val caps = cm?.getNetworkCapabilities(cm.activeNetwork)
        mutableStateOf(caps?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true)
    }
    DisposableEffect(cm) {
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) { state.value = true }
            override fun onLost(network: Network) {
                state.value = cm?.activeNetwork?.let { it != network } == true
            }
        }
        runCatching { cm?.registerDefaultNetworkCallback(cb) }
        onDispose { runCatching { cm?.unregisterNetworkCallback(cb) } }
    }
    return state
}

/** Read-aloud of answers with the system text-to-speech (optional; nothing leaves the phone). */
class ReadAloud(context: Context) {
    private var ready = false
    private val tts: TextToSpeech = TextToSpeech(context.applicationContext) { status -> ready = status == TextToSpeech.SUCCESS }

    fun speak(text: String) {
        if (!ready) return
        tts.language = Locale.getDefault()
        tts.speak(plainForSpeech(text), TextToSpeech.QUEUE_FLUSH, null, UUID.randomUUID().toString())
    }

    fun stop() { if (ready) tts.stop() }

    fun shutdown() { runCatching { tts.shutdown() } }

    companion object {
        /** Markdown marks and code blocks are not read out. */
        fun plainForSpeech(md: String): String = md
            .replace(Regex("```[\\s\\S]*?```"), " ")
            .replace(Regex("[*_`#>|]+"), " ")
            .replace(Regex("\\[([^\\]]+)]\\([^)]*\\)"), "$1")
            .replace(Regex("\\s+"), " ")
            .trim()
    }
}

@Composable
fun rememberReadAloud(): ReadAloud {
    val context = LocalContext.current
    val r = remember { ReadAloud(context) }
    DisposableEffect(r) { onDispose { r.shutdown() } }
    return r
}

/** Name, type and size of a picked `content://` item. */
fun describeUri(resolver: ContentResolver, uri: Uri): PendingAttachment {
    var name = uri.lastPathSegment ?: "file"
    var size: Long? = null
    runCatching {
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                c.getString(0)?.let { name = it }
                if (!c.isNull(1)) size = c.getLong(1)
            }
        }
    }
    val mime = resolver.getType(uri) ?: guessMime(name)
    return PendingAttachment(UUID.randomUUID().toString(), uri.toString(), name, mime, size)
}

fun guessMime(name: String): String = when (name.substringAfterLast('.', "").lowercase()) {
    "jpg", "jpeg" -> "image/jpeg"
    "png" -> "image/png"
    "webp" -> "image/webp"
    "heic" -> "image/heic"
    "pdf" -> "application/pdf"
    "txt", "md" -> "text/plain"
    "csv" -> "text/csv"
    "json" -> "application/json"
    else -> "application/octet-stream"
}

/**
 * Bytes of an attachment, on the IO dispatcher. Photos larger than 1.5 MB are
 * re-encoded (longest side 2048 px, JPEG 85): the model sees 896 px anyway.
 */
suspend fun readAttachment(resolver: ContentResolver, a: PendingAttachment): AttachmentBytes = withContext(Dispatchers.IO) {
    val uri = a.uri.toUri()
    if (a.isImage && (a.size ?: Long.MAX_VALUE) > 1_500_000 && a.mime != "image/gif") {
        val shrunk = runCatching {
            val src = ImageDecoder.createSource(resolver, uri)
            val bmp = ImageDecoder.decodeBitmap(src) { dec, info, _ ->
                val w = info.size.width
                val h = info.size.height
                val scale = minOf(1f, 2048f / maxOf(w, h))
                dec.setTargetSize((w * scale).toInt().coerceAtLeast(1), (h * scale).toInt().coerceAtLeast(1))
                dec.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
            }
            ByteArrayOutputStream().use { out -> bmp.compress(Bitmap.CompressFormat.JPEG, 85, out); out.toByteArray() }
        }.getOrNull()
        if (shrunk != null) return@withContext AttachmentBytes(a.name.substringBeforeLast('.') + ".jpg", "image/jpeg", shrunk)
    }
    val bytes = resolver.openInputStream(uri)?.use { input ->
        val out = ByteArrayOutputStream()
        val buf = ByteArray(64 * 1024)
        var total = 0L
        while (true) {
            val n = input.read(buf)
            if (n < 0) break
            total += n
            if (total > AttachmentRules.MAX_BYTES) throw IllegalStateException("file too large: ${a.name}")
            out.write(buf, 0, n)
        }
        out.toByteArray()
    } ?: throw IllegalStateException("cannot read ${a.name}")
    AttachmentBytes(a.name, a.mime, bytes)
}

/** A small preview of a picked photo (null if it cannot be decoded). */
suspend fun loadThumbnail(resolver: ContentResolver, uri: String, px: Int = 256): Bitmap? = withContext(Dispatchers.IO) {
    runCatching { resolver.loadThumbnail(uri.toUri(), Size(px, px), null) }.getOrNull()
        ?: runCatching {
            resolver.openInputStream(uri.toUri())?.use { BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = 8 }) }
        }.getOrNull()
}
