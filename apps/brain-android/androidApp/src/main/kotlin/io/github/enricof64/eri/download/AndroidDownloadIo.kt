// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.download

import android.content.Context
import android.os.StatFs
import android.util.Log
import io.github.enricof64.eri.shared.download.ContentRange
import io.github.enricof64.eri.shared.download.DownloadError
import io.github.enricof64.eri.shared.download.DownloadIo
import io.github.enricof64.eri.shared.download.FileSink
import io.github.enricof64.eri.shared.download.Hop
import io.github.enricof64.eri.shared.download.HttpBody
import io.github.enricof64.eri.shared.download.Redirects
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.apache.commons.compress.archivers.tar.TarArchiveInputStream
import org.apache.commons.compress.compressors.bzip2.BZip2CompressorInputStream
import java.io.BufferedInputStream
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.InterruptedIOException
import java.net.ConnectException
import java.net.HttpURLConnection
import java.net.NoRouteToHostException
import java.net.SocketException
import java.net.SocketTimeoutException
import java.net.URL
import java.net.UnknownHostException
import java.security.MessageDigest
import javax.net.ssl.SSLException

/**
 * Rete, disco e hash per lo scaricatore unico ([io.github.enricof64.eri.shared.download.FileDownloader]).
 *
 * - redirect seguiti A MANO ([Redirects], fino a 10): Hugging Face → `*.cdn.hf.co`/xet,
 *   GitHub → `release-assets.githubusercontent.com`; il `Range` si ripete a
 *   ogni salto e l'host finale finisce nei log;
 * - `Accept-Encoding: identity`: HttpURLConnection altrimenti chiede gzip e
 *   decomprime da solo, e lunghezze/Range non tornano più;
 * - timeout generosi (connessione 30 s, lettura 90 s) — lo scaricatore ritenta comunque;
 * - annullare la coroutine CHIUDE la connessione: una `read()` bloccata
 *   (rete sparita) si sblocca subito invece di aspettare il timeout.
 * Il corpo si legge nella coroutine di chi scarica: raccogliere su Dispatchers.IO.
 */
class AndroidDownloadIo(private val context: Context, private val net: NetworkWatcher) : DownloadIo {

    override fun size(path: String): Long = File(path).takeIf { it.isFile }?.length() ?: 0L

    override fun freeBytes(path: String): Long {
        var f: File? = File(path)
        while (f != null && !f.exists()) f = f.parentFile
        return runCatching { StatFs((f ?: context.filesDir).path).availableBytes }.getOrDefault(0L)
    }

    override fun networkBlock(wifiOnly: Boolean): DownloadError? = net.block(wifiOnly)

    override suspend fun awaitNetworkChange() = net.awaitChange()

    override suspend fun get(url: String, from: Long): HttpBody = Redirects.follow(url, from) { u, f -> hop(u, f) }

    /** UNA richiesta, redirect esclusi (li segue [Redirects.follow], provato nei test di shared). */
    private suspend fun hop(url: String, from: Long): Hop = withContext(Dispatchers.IO) {
        val target = URL(url)
        val conn = (target.openConnection() as HttpURLConnection).apply {
            connectTimeout = 30_000
            readTimeout = 90_000
            instanceFollowRedirects = false
            useCaches = false
            setRequestProperty("User-Agent", USER_AGENT)
            setRequestProperty("Accept-Encoding", "identity")
            if (from > 0) setRequestProperty("Range", "bytes=$from-")
        }
        val code = conn.responseCode
        if (code in 300..399 && code != 304) {
            val loc = conn.getHeaderField("Location")
            conn.disconnect()
            return@withContext Hop.Redirect(code, loc)
        }
        val host = target.host
        if (code != 200 && code != 206) {
            conn.disconnect()
            return@withContext Hop.Final(HttpBody(code, null, finalHost = host) { })
        }
        val len = conn.getHeaderField("Content-Length")?.toLongOrNull()
        val range = ContentRange.parse(conn.getHeaderField("Content-Range"))
        Hop.Final(HttpBody(code, len, range, host) { sink ->
            coroutineScope {
                // Annullare (Pausa, Annulla, cambio di rete) chiude il socket: la read() bloccata esce
                // subito. Serve una coroutine a parte: quella che legge è ferma dentro read().
                val closer = launch(Dispatchers.IO) {
                    try { awaitCancellation() } finally { runCatching { conn.disconnect() } }
                }
                try {
                    conn.inputStream.use { input ->
                        val buf = ByteArray(256 * 1024)
                        while (true) {
                            ensureActive()
                            val n = input.read(buf)
                            if (n < 0) break
                            sink(buf, n)
                        }
                    }
                } finally {
                    closer.cancel()
                }
            }
        })
    }

    override fun open(path: String, append: Boolean): FileSink {
        File(path).parentFile?.mkdirs()
        val out = FileOutputStream(path, append).buffered(1 shl 20)
        return object : FileSink {
            override fun write(bytes: ByteArray, len: Int) = out.write(bytes, 0, len)
            override fun close() = out.close()
        }
    }

    override suspend fun sha256(path: String): String = withContext(Dispatchers.IO) {
        val md = MessageDigest.getInstance("SHA-256")
        File(path).inputStream().use { input ->
            val buf = ByteArray(1 shl 20)
            while (true) {
                currentCoroutineContext().ensureActive()
                val n = input.read(buf)
                if (n < 0) break
                md.update(buf, 0, n)
            }
        }
        md.digest().joinToString("") { "%02x".format(it) }
    }

    override fun rename(from: String, to: String) {
        val dst = File(to)
        dst.delete()
        if (!File(from).renameTo(dst)) throw IOException("rinomina fallita: $from → $to")
    }

    override fun delete(path: String) {
        File(path).delete()
    }

    /** L'eccezione in parole per la scheda (e nei log, col nome della classe). */
    override fun explain(e: Throwable): String {
        val what = when (e) {
            is UnknownHostException -> "DNS: host non trovato (rete o VPN senza Internet?)"
            is SocketTimeoutException -> "la rete non risponde (timeout)"
            is ConnectException, is NoRouteToHostException -> "connessione rifiutata o rete irraggiungibile"
            is SSLException -> "errore TLS"
            is SocketException -> "connessione chiusa"
            is InterruptedIOException -> "lettura interrotta"
            is IOException -> "errore di rete"
            else -> "errore"
        }
        return "$what (${e::class.java.simpleName}${e.message?.let { ": $it" } ?: ""})"
    }

    companion object {
        const val USER_AGENT = "SecondBrain-Android"
        private const val TAG = "BrainDownload"

        /**
         * Scompatta un `.tar.bz2` in [into], rifiutando percorsi che escono
         * dalla cartella («../», assoluti). Ritorna i byte scritti.
         *
         * [onBytes] riceve i byte scritti ogni ~4 MB, ANCHE dentro un file solo:
         * il pacchetto Parakeet ha un encoder da ~620 MB in un'unica voce del tar,
         * e prima l'avanzamento si aggiornava solo a fine voce (bug del 06/10 sul
         * telefono di prova: «Scompatto… 17 MB» fermo per minuti, sembrava bloccato).
         * Flussi bufferizzati a ogni livello: il bz2 di commons-compress legge a
         * byte, il tar a record da 512 — senza buffer è molto più lento.
         */
        suspend fun extractTarBz2(archive: File, into: File, onBytes: (Long) -> Unit = {}): Long = withContext(Dispatchers.IO) {
            into.mkdirs()
            val root = into.canonicalFile
            var written = 0L
            var reported = 0L
            val t0 = System.nanoTime()
            val bz = BZip2CompressorInputStream(BufferedInputStream(archive.inputStream(), 1 shl 20))
            TarArchiveInputStream(BufferedInputStream(bz, 1 shl 18)).use { tar ->
                val buf = ByteArray(1 shl 18)
                while (true) {
                    currentCoroutineContext().ensureActive()
                    val e = tar.nextEntry ?: break
                    val out = File(root, e.name).canonicalFile
                    if (!out.path.startsWith(root.path + File.separator)) throw IOException("percorso fuori dall'archivio: ${e.name}")
                    if (e.isDirectory) { out.mkdirs(); continue }
                    if (!e.isFile) continue // link simbolici e simili: i pacchetti dei modelli non ne hanno
                    out.parentFile?.mkdirs()
                    Log.i(TAG, "scompatto ${e.name} (${e.size / 1_048_576} MB)")
                    FileOutputStream(out).buffered(1 shl 20).use { o ->
                        while (true) {
                            val n = tar.read(buf)
                            if (n < 0) break
                            o.write(buf, 0, n)
                            written += n
                            if (written - reported >= 4L * 1024 * 1024) {
                                reported = written
                                onBytes(written)
                                currentCoroutineContext().ensureActive() // Pausa/Annulla anche a metà di un file grande
                            }
                        }
                    }
                    onBytes(written)
                }
            }
            val s = (System.nanoTime() - t0) / 1e9
            Log.i(TAG, "scompattato ${archive.name}: ${written / 1_048_576} MB in ${"%.1f".format(s)} s (${"%.1f".format(written / 1_048_576.0 / s.coerceAtLeast(0.001))} MB/s)")
            written
        }
    }
}
