// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.download

import android.content.Context
import android.os.PowerManager
import android.util.Log
import io.github.enricof64.eri.shared.download.DownloadState
import io.github.enricof64.eri.shared.download.FileDownload
import io.github.enricof64.eri.shared.download.FileDownloader
import io.github.enricof64.eri.shared.download.hostOf
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.File
import java.util.concurrent.ConcurrentHashMap

/**
 * Tutti i download grandi dell'app (modello locale P4a, pacchetti voce P4b)
 * passano di qui:
 * - girano nello scope dell'APP (non di una schermata o di un foglio: chiuderli
 *   non ferma nulla);
 * - finché ce n'è uno attivo c'è il [DownloadService] in primo piano (tipo
 *   `dataSync`, notifica con avanzamento, Pausa e Annulla) e un wake lock
 *   parziale: lo schermo spento e l'app in background non congelano il
 *   processo a metà (prima: «si interrompe subito» appena si usciva);
 * - ogni errore va in logcat col tag `BrainDownload` (host, HTTP, byte, eccezione).
 */
class DownloadCenter(private val context: Context, private val scope: CoroutineScope) {
    val net = NetworkWatcher(context)
    val io = AndroidDownloadIo(context, net)
    private val downloader = FileDownloader(io, log = ::log)

    /** Ciò che mostra la notifica. */
    data class Item(val id: String, val title: String, val part: String, val state: DownloadState?, val phase: String? = null)

    private val _items = MutableStateFlow<Map<String, Item>>(emptyMap())
    val items: StateFlow<Map<String, Item>> = _items.asStateFlow()
    private val jobs = ConcurrentHashMap<String, Job>()
    private var wakeLock: PowerManager.WakeLock? = null

    fun isActive(id: String) = jobs[id]?.isActive == true

    /** Il flusso dello scaricatore unico, da raccogliere dentro [run]. */
    fun download(spec: FileDownload, wifiOnly: () -> Boolean): Flow<DownloadState> = downloader.download(spec, wifiOnly)

    /**
     * Esegue [work] (scaricare e, se serve, installare) sotto il servizio in primo
     * piano. [work] riceve `report` per aggiornare la notifica. Falso se [id] è già in corso.
     * Annullare (Pausa) lascia il `.part`: si riprende da lì.
     */
    fun run(id: String, title: String, spec: FileDownload, work: suspend (report: (DownloadState?, String?) -> Unit) -> Unit): Boolean {
        if (isActive(id)) { log("già in corso id=$id"); return false }
        val part = spec.dest + ".part"
        _items.update { it + (id to Item(id, title, part, null)) }
        acquireWakeLock()
        DownloadService.start(context)
        log("accodato id=$id url=${spec.url} host=${hostOf(spec.url)} dest=${spec.dest} .part=${File(part).length()}/${spec.sizeBytes} liberi=${io.freeBytes(spec.dest) / 1_048_576}MB ${net.describe()}")
        val job = scope.launch(Dispatchers.IO, start = CoroutineStart.LAZY) {
            try {
                work { st, phase -> _items.update { m -> m[id]?.let { m + (id to it.copy(state = st ?: it.state, phase = phase)) } ?: m } }
            } catch (e: CancellationException) {
                // Chi l'ha fermato (Pausa/Annulla/servizio scaduto) e perché, con la causa se c'è.
                Log.i(TAG, "fermato id=$id motivo=${e.message ?: "-"} causa=${e.cause?.let { "${it::class.java.simpleName}: ${it.message}" } ?: "-"} .part=${File(part).length()} byte")
                throw e
            } catch (e: Exception) {
                // Non si rilancia: nello scope dell'app un'eccezione non gestita chiuderebbe l'app.
                Log.w(TAG, "id=$id: ${io.explain(e)}", e)
            } finally {
                jobs.remove(id)
                _items.update { it - id }
                if (jobs.isEmpty()) releaseWakeLock()
            }
        }
        jobs[id] = job
        job.start()
        return true
    }

    /** Pausa: ferma e tiene il `.part`. */
    fun pause(id: String) {
        jobs[id]?.cancel(CancellationException("pausa"))
    }

    /** Annulla: ferma e cancella il `.part`. */
    fun cancel(id: String) {
        val part = _items.value[id]?.part
        val job = jobs[id]
        job?.cancel(CancellationException("annullato"))
        if (part != null) scope.launch(Dispatchers.IO) { job?.join(); File(part).delete() }
    }

    @Synchronized private fun acquireWakeLock() {
        if (wakeLock?.isHeld == true) return
        wakeLock = runCatching {
            context.getSystemService(PowerManager::class.java)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "brain:download")
                .apply { setReferenceCounted(false); acquire(4 * 60 * 60 * 1000L) }
        }.onFailure { Log.w(TAG, "wake lock non ottenuto: ${it.message}") }.getOrNull()
    }

    @Synchronized private fun releaseWakeLock() {
        runCatching { wakeLock?.takeIf { it.isHeld }?.release() }
        wakeLock = null
    }

    private fun log(msg: String) {
        if (msg.startsWith("fallito") || msg.startsWith("errore")) Log.w(TAG, "$msg ${net.describe()}") else Log.i(TAG, msg)
    }

    companion object {
        const val TAG = "BrainDownload"
    }
}
