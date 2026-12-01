// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.local

import android.content.Context
import android.os.SystemClock
import android.util.Log
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.ConversationConfig
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import com.google.ai.edge.litertlm.Message
import com.google.ai.edge.litertlm.ResponseFormat
import com.google.ai.edge.litertlm.SamplerConfig
import io.github.enricof64.eri.shared.assist.local.LocalModel
import io.github.enricof64.eri.shared.assist.local.LocalModelRequest
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/**
 * Il modello sul telefono con Google AI Edge **LiteRT-LM** (Apache-2.0) e un
 * file `.litertlm` di Gemma 4 (vedi LocalModelCatalog).
 *
 * - Motore caricato alla prima richiesta (o con [prewarm]) e scaricato dopo
 *   [idleUnloadMs] senza uso; oppure tenuto caldo con [keepWarm] (se la RAM
 *   basta, vedi LocalModelManager.keepWarm) e liberato con [release] quando il
 *   sistema chiede memoria.
 * - Backend: prima GPU (OpenCL, dichiarato nel manifest come libreria nativa
 *   facoltativa), poi CPU se la GPU non si inizializza. NPU no: richiede i
 *   file specifici per SoC e il telefono di prova non ne ha uno pubblicato.
 * - Una conversazione nuova a ogni richiesta (nessuna memoria fra turni: il
 *   contesto lungo lo tiene il cloud), uscita vincolata allo schema JSON.
 *
 * STATO: compila; NON ancora eseguito su un telefono (vedi PROGRESS.md, P4).
 */
class LiteRtLocalModel(
    context: Context,
    private val scope: CoroutineScope,
    /** Percorso del file verificato, o null se non c'è (o se il modello locale è spento). */
    private val modelPath: () -> String?,
    private val idleUnloadMs: Long = 3 * 60_000L,
) : LocalModel {
    private val cacheDir = context.cacheDir.absolutePath
    private val mutex = Mutex()
    private var engine: Engine? = null
    private var enginePath: String? = null
    private var unloadJob: Job? = null
    @Volatile private var forceCpu = false
    /** Tenuto caldo ([keepWarm]): niente scaricamento per inattività finché [release] non lo libera. */
    @Volatile private var warm = false
    val isWarm: Boolean get() = warm

    /** La GPU di LiteRT passa da OpenCL: senza la libreria del produttore, inutile provarci. */
    private fun hasOpenCl(): Boolean = listOf(
        "/vendor/lib64/libOpenCL.so", "/system/vendor/lib64/libOpenCL.so", "/system/lib64/libOpenCL.so",
        "/vendor/lib64/egl/libGLES_mali.so",
    ).any { java.io.File(it).exists() }

    /** Ultime misure, per la scheda delle impostazioni e i log. */
    @Volatile var backend: String? = null; private set
    @Volatile var lastLoadMs: Long? = null; private set
    @Volatile var lastGenerateMs: Long? = null; private set
    @Volatile var lastError: String? = null; private set

    override val ready: Boolean get() = modelPath() != null

    override suspend fun generate(request: LocalModelRequest): String = withContext(Dispatchers.IO) {
        mutex.withLock {
            val t0 = SystemClock.elapsedRealtime()
            val out = try {
                attempt(ensureEngine(), request)
            } catch (ex: Exception) {
                if (backend != "GPU") throw ex
                // Misurato sull'emulatore (2026-10-06): il motore GPU si inizializza ma la
                // prima generazione fallisce («Can not find OpenCL library»). Si passa alla CPU
                // e la si tiene per tutta la vita del processo.
                Log.w(TAG, "GPU fallita in generazione (${ex.message?.take(200)}), passo alla CPU")
                forceCpu = true
                closeEngine()
                attempt(ensureEngine(), request)
            }
            lastGenerateMs = SystemClock.elapsedRealtime() - t0
            Log.i(TAG, "MISURA locale: generazione ${lastGenerateMs} ms backend=$backend uscita=${out.take(200)}")
            out
        }.also { scheduleUnload() }
    }

    private fun attempt(e: Engine, request: LocalModelRequest): String = try {
        ask(e, request, constrained = true)
    } catch (ex: Exception) {
        // Decodifica vincolata non disponibile per questo file/versione: si riprova
        // senza (il prompt chiede comunque JSON e il parser è tollerante).
        Log.w(TAG, "uscita vincolata non riuscita (${ex.message?.take(300)}), riprovo senza schema")
        ask(e, request, constrained = false)
    }

    private fun ask(e: Engine, request: LocalModelRequest, constrained: Boolean): String {
        val config = ConversationConfig(
            systemInstruction = Contents.of(request.system),
            samplerConfig = SamplerConfig(topK = 1, topP = 1.0, temperature = 0.1),
            automaticToolCalling = false,
            maxOutputToken = request.maxTokens,
            enableResponseFormat = constrained,
        )
        return e.createConversation(config).use { conv ->
            val reply = if (constrained) {
                conv.sendMessage(request.user, responseFormat = ResponseFormat.json(request.jsonSchema))
            } else {
                conv.sendMessage(request.user)
            }
            reply.toString()
        }
    }

    /**
     * Free-text chat generation, streamed (ERI Chat offline, via LocalBrainService).
     * Same engine and same [mutex] as the Assist's [generate]: the two never load
     * the model twice nor run at the same time; the idle unload applies after it.
     * Cancelling the caller's coroutine stops the generation ([Conversation.cancelProcess]).
     */
    suspend fun streamChat(
        system: String,
        history: List<Pair<Boolean, String>>,
        user: String,
        maxTokens: Int,
        temperature: Double,
        onText: (String) -> Unit,
    ): String = try {
        withContext(Dispatchers.IO) {
            mutex.withLock {
                val t0 = SystemClock.elapsedRealtime()
                val out = StringBuilder()
                try {
                    chatOnce(ensureEngine(), system, history, user, maxTokens, temperature, out, onText)
                } catch (c: kotlinx.coroutines.CancellationException) {
                    throw c
                } catch (ex: Exception) {
                    // same GPU → CPU fallback as [generate], only if nothing was streamed yet
                    if (backend != "GPU" || out.isNotEmpty()) throw ex
                    Log.w(TAG, "GPU fallita in chat (${ex.message?.take(200)}), passo alla CPU")
                    forceCpu = true
                    closeEngine()
                    chatOnce(ensureEngine(), system, history, user, maxTokens, temperature, out, onText)
                }
                lastGenerateMs = SystemClock.elapsedRealtime() - t0
                Log.i(TAG, "MISURA locale: chat ${lastGenerateMs} ms backend=$backend caratteri=${out.length}")
                out.toString()
            }
        }
    } finally {
        scheduleUnload()
    }

    private suspend fun chatOnce(
        e: Engine,
        system: String,
        history: List<Pair<Boolean, String>>,
        user: String,
        maxTokens: Int,
        temperature: Double,
        out: StringBuilder,
        onText: (String) -> Unit,
    ) {
        val config = ConversationConfig(
            systemInstruction = Contents.of(system),
            initialMessages = history.map { (isUser, text) -> if (isUser) Message.user(text) else Message.model(text) },
            samplerConfig = SamplerConfig(topK = 40, topP = 0.95, temperature = temperature),
            automaticToolCalling = false,
            maxOutputToken = maxTokens,
        )
        e.createConversation(config).use { conv ->
            try {
                conv.sendMessageAsync(user).collect { chunk ->
                    val piece = chunk.toString()
                    if (piece.isNotEmpty()) {
                        out.append(piece)
                        onText(piece)
                    }
                }
            } catch (c: kotlinx.coroutines.CancellationException) {
                runCatching { conv.cancelProcess() }
                throw c
            }
        }
    }

    /** True while the engine is in memory. */
    val loaded: Boolean get() = engine != null

    /** Carica il motore in anticipo (es. quando l'Assist si apre offline). */
    fun prewarm() {
        if (!ready) return
        scope.launch(Dispatchers.IO) {
            runCatching { mutex.withLock { ensureEngine() } }.onFailure { Log.w(TAG, "prewarm: ${it.message}") }
            scheduleUnload()
        }
    }

    private fun ensureEngine(): Engine {
        val path = modelPath() ?: error("modello locale non scaricato")
        engine?.takeIf { enginePath == path && it.isInitialized() }?.let { return it }
        closeEngine()
        val t0 = SystemClock.elapsedRealtime()
        val (e, name) = try {
            if (forceCpu || !hasOpenCl()) error("niente OpenCL sul dispositivo")
            Engine(EngineConfig(modelPath = path, backend = Backend.GPU(), cacheDir = cacheDir)).also { it.initialize() } to "GPU"
        } catch (gpu: Throwable) {
            Log.w(TAG, "GPU non disponibile (${gpu.message}), passo alla CPU")
            Engine(EngineConfig(modelPath = path, backend = Backend.CPU(), cacheDir = cacheDir)).also { it.initialize() } to "CPU"
        }
        engine = e
        enginePath = path
        backend = name
        lastLoadMs = SystemClock.elapsedRealtime() - t0
        lastError = null
        Log.i(TAG, "MISURA locale: caricamento $lastLoadMs ms backend=$name file=$path")
        return e
    }

    /**
     * Carica il motore una volta, in sottofondo, e lo tiene in memoria (niente
     * [idleUnloadMs]). Il tempo di caricamento si scrive una volta sola qui.
     */
    fun keepWarm(why: String) {
        if (!ready || warm) return
        warm = true
        unloadJob?.cancel()
        scope.launch(Dispatchers.IO) {
            val t0 = SystemClock.elapsedRealtime()
            runCatching { mutex.withLock { ensureEngine() } }
                .onSuccess { Log.i(TAG, "modello locale tenuto caldo ($why): pronto in ${SystemClock.elapsedRealtime() - t0} ms backend=$backend") }
                .onFailure {
                    warm = false
                    lastError = it.message
                    Log.w(TAG, "modello locale non caricato in anticipo ($why): ${it.message}")
                }
        }
    }

    /** Libera la memoria (pressione di memoria, modello spento): si ricarica alla prossima richiesta o [keepWarm]. */
    fun release(why: String) {
        if (!warm && engine == null) return
        warm = false
        Log.i(TAG, "modello locale scaricato dalla memoria: $why")
        unloadJob?.cancel()
        scope.launch(Dispatchers.IO) { mutex.withLock { closeEngine() } }
    }

    private fun scheduleUnload() {
        if (warm) return
        unloadJob?.cancel()
        unloadJob = scope.launch {
            delay(idleUnloadMs)
            mutex.withLock { closeEngine() }
            Log.i(TAG, "modello locale scaricato dalla memoria dopo ${idleUnloadMs / 1000} s di inattività")
        }
    }

    private fun closeEngine() {
        runCatching { engine?.close() }
        engine = null
        enginePath = null
    }

    /** Il file è stato cancellato o cambiato: si libera la memoria subito. */
    fun unload() {
        warm = false
        scope.launch(Dispatchers.IO) { mutex.withLock { closeEngine() } }
    }

    companion object {
        const val TAG = "BrainLocal"
    }
}
