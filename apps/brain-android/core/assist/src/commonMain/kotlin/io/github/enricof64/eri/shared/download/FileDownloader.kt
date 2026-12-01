// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.download

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

// Lo scaricatore UNICO dei file grandi dell'app: modello LLM locale (P4a,
// Gemma .litertlm da Hugging Face) e pacchetti della voce offline (P4b,
// sherpa-onnx da GitHub). Logica comune e provata con finti; la piattaforma dà
// solo rete, disco, hash e l'osservazione della rete.
//
// Perché è fatto così (bug del 06/10/2026 sul telefono di prova, app 0.1.186: «inizia a
// scaricare e poi si interrompe subito»): le due versioni precedenti facevano
// UN SOLO tentativo — al primo errore di socket (Tailscale che rifà il tunnel,
// Wi-Fi che cambia access point, processo congelato da Android in background,
// read timeout) il download finiva «interrotto» e toccava ripremere.
// Ora un errore di rete è normale amministrazione: si aspetta e si riprende.

/** Un file da scaricare: dove sta, quanto pesa, che impronta deve avere, dove va. */
data class FileDownload(
    val url: String,
    /** SHA-256 esadecimale minuscolo del file COMPLETO. */
    val sha256: String,
    val sizeBytes: Long,
    /** Percorso finale; durante lo scaricamento il file si chiama `<dest>.part`. */
    val dest: String,
    /**
     * Spazio da lasciare libero OLTRE al file (es. per scompattarlo: un archivio
     * da 487 MB diventa 640 MB). Il controllo vuole sizeBytes − già scaricato + extraBytes + margine.
     */
    val extraBytes: Long = 0,
)

sealed class DownloadState {
    data class Running(val done: Long, val total: Long) : DownloadState() {
        val fraction: Float get() = fractionOf(done, total)
    }

    /**
     * In pausa, NON fallito: si aspetta la rete (o il Wi-Fi, se «solo Wi-Fi»),
     * oppure il prossimo tentativo dopo un errore passeggero. [message] è il
     * motivo da mostrare così com'è.
     */
    data class Waiting(val done: Long, val total: Long, val reason: DownloadError, val message: String) : DownloadState() {
        val fraction: Float get() = fractionOf(done, total)
    }
    data object Verifying : DownloadState()
    data class Done(val path: String) : DownloadState()
    data class Failed(val reason: DownloadError, val message: String) : DownloadState()
}

private fun fractionOf(done: Long, total: Long) = if (total <= 0) 0f else (done.toFloat() / total).coerceIn(0f, 1f)

enum class DownloadError { NO_SPACE, METERED, NO_NETWORK, HTTP, HASH_MISMATCH, IO, SIZE }

/** `Content-Range: bytes <start>-<end>/<total>` (total `*` = ignoto). */
data class ContentRange(val start: Long, val end: Long, val total: Long?) {
    companion object {
        fun parse(header: String?): ContentRange? {
            val v = header?.trim()?.removePrefix("bytes")?.trim() ?: return null
            val range = v.substringBefore('/').trim()
            val total = v.substringAfter('/', "").trim()
            val start = range.substringBefore('-').trim().toLongOrNull() ?: return null
            val end = range.substringAfter('-', "").trim().toLongOrNull() ?: return null
            return ContentRange(start, end, total.toLongOrNull())
        }
    }
}

/**
 * Esito di una richiesta HTTP (dopo i redirect): [code] 200 (tutto) o 206 (dal
 * byte richiesto); [body] scrive nel sink. [contentRange] e [finalHost] servono
 * a controllare la ripresa e a dire nei log DOVE si è fermato (Hugging Face
 * rimanda a `*.cdn.hf.co`/xet, GitHub a `*.githubusercontent.com`).
 */
class HttpBody(
    val code: Int,
    val contentLength: Long?,
    val contentRange: ContentRange? = null,
    val finalHost: String? = null,
    val body: suspend (sink: suspend (ByteArray, Int) -> Unit) -> Unit,
)

/** Ciò che la piattaforma deve dare al downloader. Android: HttpURLConnection + java.io + MessageDigest. */
interface DownloadIo {
    /** Dimensione del file (0 se non c'è). */
    fun size(path: String): Long
    fun freeBytes(path: String): Long
    /** Rete disponibile e, se [wifiOnly], Wi-Fi/Ethernet (anche sotto una VPN). null = va bene, altrimenti il motivo. */
    fun networkBlock(wifiOnly: Boolean): DownloadError?

    /**
     * Ritorna quando la rete CAMBIA (persa, trovata, Wi-Fi ↔ dati). Il
     * downloader ricontrolla [networkBlock] solo qui, non a ogni pezzo.
     * Predefinito: ogni 30 s (per chi non sa osservare la rete).
     */
    suspend fun awaitNetworkChange() = delay(30_000)

    /** GET con `Range: bytes=<from>-` se from > 0, redirect seguiti. Codice ≠ 200/206 = errore (corpo vuoto). */
    suspend fun get(url: String, from: Long): HttpBody
    /** Apre il file in scrittura in coda (append) o da zero; ritorna lo scrittore. */
    fun open(path: String, append: Boolean): FileSink
    suspend fun sha256(path: String): String
    fun rename(from: String, to: String)
    fun delete(path: String)

    /** Un'eccezione di rete/disco in parole (Android: timeout, DNS, TLS…). */
    fun explain(e: Throwable): String =
        e.message?.takeIf { it.isNotBlank() }?.let { "${e::class.simpleName}: $it" } ?: (e::class.simpleName ?: "errore")
}

interface FileSink {
    fun write(bytes: ByteArray, len: Int)
    fun close()
}

/** Quante volte riprovare un errore passeggero SENZA progressi in mezzo, e con che attese. */
data class RetryPolicy(
    val maxAttempts: Int = 8,
    val firstDelayMs: Long = 2_000,
    val maxDelayMs: Long = 60_000,
) {
    /** Attesa prima del ritentativo n (1 = il primo): 2, 4, 8, 16, 32, 60, 60 s. */
    fun delayFor(attempt: Int): Long {
        var d = firstDelayMs
        repeat((attempt - 1).coerceAtLeast(0)) { d = (d * 2).coerceAtMost(maxDelayMs) }
        return d.coerceAtMost(maxDelayMs)
    }

    companion object {
        val NONE = RetryPolicy(maxAttempts = 1)
    }
}

/** Codici HTTP: cosa vale la pena ritentare e come dirlo all'utente. */
object HttpErrors {
    fun isTransient(code: Int): Boolean = code == 408 || code == 425 || code == 429 || code in 500..599

    fun message(code: Int, host: String): String = when (code) {
        401, 403 -> "Accesso negato da $host (HTTP $code): link scaduto o file non pubblico"
        404, 410 -> "File non trovato su $host (HTTP $code): il catalogo va aggiornato"
        416 -> "Ripresa rifiutata da $host (HTTP 416): riparto da zero"
        408 -> "Timeout lato server su $host (HTTP 408)"
        429 -> "Troppe richieste a $host (HTTP 429)"
        in 500..599 -> "Server $host in errore (HTTP $code)"
        else -> "Risposta inattesa da $host (HTTP $code)"
    }
}

fun hostOf(url: String): String = url.substringAfter("://").substringBefore('/').substringBefore('?').substringAfterLast('@')

/**
 * Scarica con ripresa, tentativi e verifica:
 * - se `dest` esiste già con la dimensione giusta, si verifica l'impronta e basta;
 * - si riprende da `dest.part` (Range); se il server ignora il Range (200) si
 *   ricomincia da zero, se il `.part` è più grande del previsto lo si butta;
 * - rete assente o (con «solo Wi-Fi») non Wi-Fi: [DownloadState.Waiting], e si
 *   riparte da solo quando la rete cambia; durante lo scaricamento si
 *   ricontrolla SOLO ai cambi di rete (se diventa a consumo: pausa, non errore);
 * - errori passeggeri (socket, timeout, 5xx, 429, fine prematura): si ritenta
 *   con attese crescenti; il contatore si azzera quando un tentativo fa progressi;
 * - errori definitivi (spazio, 403/404, dimensione diversa dal catalogo): Failed;
 * - SHA-256 solo alla fine, sul file completo: se non torna il `.part` si
 *   cancella e l'esito è [DownloadError.HASH_MISMATCH].
 * Ogni errore passa da [log] con host, codice HTTP, byte ed eccezione.
 */
class FileDownloader(
    private val io: DownloadIo,
    /** Spazio di sicurezza da lasciare sempre libero. */
    private val marginBytes: Long = 200L * 1024 * 1024,
    /** Ogni quanti byte emettere un avanzamento. */
    private val progressEvery: Long = 1L * 1024 * 1024,
    private val retry: RetryPolicy = RetryPolicy(),
    private val log: (String) -> Unit = {},
) {
    /** «Solo Wi-Fi» fisso; senza rete si aspetta. */
    fun download(spec: FileDownload, wifiOnly: Boolean): Flow<DownloadState> = download(spec, { wifiOnly })

    /**
     * [wifiOnly] si rilegge a ogni controllo (l'utente può cambiarlo a metà).
     * [waitForNetwork] false = senza rete (o senza Wi-Fi) si fallisce subito invece di aspettare.
     */
    fun download(spec: FileDownload, wifiOnly: () -> Boolean, waitForNetwork: Boolean = true): Flow<DownloadState> = channelFlow {
        val part = spec.dest + ".part"
        val host = hostOf(spec.url)
        if (io.size(spec.dest) == spec.sizeBytes && spec.sizeBytes > 0) {
            send(DownloadState.Verifying)
            if (io.sha256(spec.dest).equals(spec.sha256, ignoreCase = true)) {
                send(DownloadState.Done(spec.dest)); return@channelFlow
            }
            io.delete(spec.dest)
        }

        var failures = 0 // tentativi falliti di fila senza progressi
        while (true) {
            var have = io.size(part)
            if (have > spec.sizeBytes) { io.delete(part); have = 0 }
            if (have == spec.sizeBytes) break // completo: si verifica

            // ── rete ──
            val block = io.networkBlock(wifiOnly())
            if (block != null) {
                val msg = if (block == DownloadError.METERED) {
                    "In pausa: solo Wi-Fi. Riprende da sola col Wi-Fi (o togli «solo Wi-Fi»)"
                } else {
                    "In pausa: nessuna rete. Riprende da sola quando torna"
                }
                log("attesa rete host=$host motivo=$block bytes=$have/${spec.sizeBytes}")
                if (!waitForNetwork) { send(DownloadState.Failed(block, msg)); return@channelFlow }
                send(DownloadState.Waiting(have, spec.sizeBytes, block, msg))
                io.awaitNetworkChange()
                continue
            }

            // ── spazio ──
            val need = spec.sizeBytes - have + spec.extraBytes + marginBytes
            val free = io.freeBytes(spec.dest)
            log("spazio liberi=${mb(free)}MB servono=${mb(need)}MB dest=${spec.dest} già=$have/${spec.sizeBytes}")
            if (free < need) {
                log("fallito host=$host motivo=NO_SPACE servono=$need liberi=$free")
                send(DownloadState.Failed(DownloadError.NO_SPACE, "Servono ${mb(need)} MB liberi, ce ne sono ${mb(free)}"))
                return@channelFlow
            }

            // ── un tentativo ──
            when (val r = attempt(spec, part, have, wifiOnly) { send(it) }) {
                Attempt.Complete -> break
                is Attempt.Fatal -> {
                    log("fallito host=${r.host} http=${r.code ?: "-"} bytes=${r.bytes}/${spec.sizeBytes} motivo=${r.reason} err=${r.message}")
                    send(DownloadState.Failed(r.reason, r.message))
                    return@channelFlow
                }
                is Attempt.Paused -> {
                    log("pausa host=$host motivo=${r.reason} bytes=${r.bytes}/${spec.sizeBytes}")
                    // il giro dopo vede il blocco, emette Waiting e aspetta il cambio di rete
                }
                is Attempt.Transient -> {
                    failures = if (r.bytes > have) 1 else failures + 1
                    val why = if (r.code != null) DownloadError.HTTP else DownloadError.IO
                    log("errore host=${r.host} http=${r.code ?: "-"} bytes=${r.bytes}/${spec.sizeBytes} tentativo=$failures/${retry.maxAttempts} err=${r.message}")
                    if (failures >= retry.maxAttempts) {
                        send(
                            DownloadState.Failed(
                                why,
                                "Interrotto a ${mb(r.bytes)} di ${mb(spec.sizeBytes)} MB dopo $failures tentativi: ${r.message}. «Riprendi» riparte da qui",
                            ),
                        )
                        return@channelFlow
                    }
                    val wait = retry.delayFor(failures)
                    send(
                        DownloadState.Waiting(
                            r.bytes, spec.sizeBytes, why,
                            "Riprovo fra ${wait / 1000} s (tentativo ${failures + 1} di ${retry.maxAttempts}): ${r.message}",
                        ),
                    )
                    delay(wait)
                }
            }
        }

        send(DownloadState.Verifying)
        val got = io.sha256(part)
        if (!got.equals(spec.sha256, ignoreCase = true)) {
            io.delete(part)
            log("fallito host=$host motivo=HASH_MISMATCH atteso=${spec.sha256.take(12)} ottenuto=${got.take(12)}")
            send(DownloadState.Failed(DownloadError.HASH_MISMATCH, "Impronta SHA-256 diversa da quella attesa: file scartato, riscarica"))
            return@channelFlow
        }
        io.rename(part, spec.dest)
        log("completato host=$host bytes=${spec.sizeBytes}")
        send(DownloadState.Done(spec.dest))
    }

    private sealed class Attempt {
        data object Complete : Attempt()
        data class Paused(val reason: DownloadError, val bytes: Long) : Attempt()
        data class Transient(val host: String, val code: Int?, val bytes: Long, val message: String) : Attempt()
        data class Fatal(val reason: DownloadError, val host: String, val code: Int?, val bytes: Long, val message: String) : Attempt()
    }

    /** Un GET e la sua lettura fino in fondo (o fino al primo errore / cambio di rete che blocca). */
    private suspend fun attempt(
        spec: FileDownload,
        part: String,
        from: Long,
        wifiOnly: () -> Boolean,
        emit: suspend (DownloadState) -> Unit,
    ): Attempt {
        val host = hostOf(spec.url)
        log("GET url=${spec.url} da=$from")
        val resp = try {
            io.get(spec.url, from)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            return Attempt.Transient(host, null, from, io.explain(e))
        }
        val h = resp.finalHost ?: host
        log("risposta host=$h http=${resp.code} lunghezza=${resp.contentLength ?: "?"} range=${resp.contentRange?.let { "${it.start}-${it.end}/${it.total ?: "*"}" } ?: "-"}")
        var start = from
        val append = when (resp.code) {
            206 -> {
                val cr = resp.contentRange
                if (cr?.total != null && cr.total != spec.sizeBytes) {
                    return Attempt.Fatal(DownloadError.SIZE, h, 206, from, sizeMismatch(h, cr.total, spec.sizeBytes))
                }
                when {
                    cr == null || cr.start == from -> true
                    cr.start == 0L -> { start = 0; false }
                    else -> return Attempt.Transient(h, 206, from, "$h riprende dal byte ${cr.start} invece che da $from")
                }
            }
            200 -> {
                val len = resp.contentLength
                if (len != null && len >= 0 && len != spec.sizeBytes) {
                    return Attempt.Fatal(DownloadError.SIZE, h, 200, from, sizeMismatch(h, len, spec.sizeBytes))
                }
                start = 0; false // Range ignorato (o primo giro): si scrive da zero
            }
            416 -> {
                io.delete(part) // il server non riconosce il nostro .part: si riparte da zero
                return Attempt.Transient(h, 416, 0, HttpErrors.message(416, h))
            }
            else -> return if (HttpErrors.isTransient(resp.code)) {
                Attempt.Transient(h, resp.code, from, HttpErrors.message(resp.code, h))
            } else {
                Attempt.Fatal(DownloadError.HTTP, h, resp.code, from, HttpErrors.message(resp.code, h))
            }
        }

        emit(DownloadState.Running(start, spec.sizeBytes))
        var done = start
        var pauseReason: DownloadError? = null
        val sink = io.open(part, append)
        try {
            coroutineScope {
                val transfer = async {
                    var lastEmit = done
                    resp.body { bytes, len ->
                        if (done + len > spec.sizeBytes) throw TooMuchData()
                        sink.write(bytes, len)
                        done += len
                        if (done - lastEmit >= progressEvery) {
                            lastEmit = done
                            emit(DownloadState.Running(done, spec.sizeBytes))
                        }
                    }
                }
                // La rete si ricontrolla SOLO ai cambi: se ora è bloccata, si ferma la lettura (pausa, non errore).
                val watcher = launch {
                    while (isActive) {
                        io.awaitNetworkChange()
                        val b = io.networkBlock(wifiOnly())
                        if (b != null) { pauseReason = b; transfer.cancel(); break }
                    }
                }
                try {
                    transfer.await()
                } finally {
                    watcher.cancel()
                }
            }
        } catch (e: CancellationException) {
            val reason = pauseReason
            if (reason != null && currentCoroutineContext().isActive) return Attempt.Paused(reason, done)
            throw e // annullato da fuori (Pausa/Annulla): il .part resta, la prossima volta si riprende da qui
        } catch (e: TooMuchData) {
            runCatching { sink.close() }
            io.delete(part)
            return Attempt.Fatal(DownloadError.SIZE, h, resp.code, done, "Il server manda più byte del previsto (${spec.sizeBytes}): file scartato")
        } catch (e: Exception) {
            currentCoroutineContext().ensureActive() // annullato da fuori mentre la connessione si chiudeva
            // Chiudere il socket per la pausa fa uscire la read() con un errore: è comunque una pausa.
            pauseReason?.let { return Attempt.Paused(it, done) }
            return Attempt.Transient(h, null, done, io.explain(e))
        } finally {
            runCatching { sink.close() }
        }
        emit(DownloadState.Running(done, spec.sizeBytes))
        return if (done == spec.sizeBytes) {
            Attempt.Complete
        } else {
            Attempt.Transient(h, null, done, "Connessione chiusa a ${mb(done)} di ${mb(spec.sizeBytes)} MB")
        }
    }

    private class TooMuchData : Exception()

    private fun sizeMismatch(host: String, got: Long, want: Long) =
        "Su $host il file pesa $got byte, il catalogo ne aspetta $want: catalogo da aggiornare"

    private fun mb(b: Long) = (b / (1024 * 1024)).coerceAtLeast(0)
}
