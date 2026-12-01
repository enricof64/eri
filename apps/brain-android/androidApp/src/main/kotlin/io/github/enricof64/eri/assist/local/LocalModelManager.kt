// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.local

import android.content.Context
import android.util.Log
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.shared.assist.local.LocalModelCatalog
import io.github.enricof64.eri.shared.assist.local.LocalModelOption
import io.github.enricof64.eri.download.DownloadCenter
import io.github.enricof64.eri.shared.assist.offline.ModelFileSpec
import io.github.enricof64.eri.shared.assist.offline.ModelFileState
import io.github.enricof64.eri.shared.download.DownloadState
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.io.File

/** Lo stato della scheda «Modello sul telefono». */
data class LocalModelUi(
    val selectedId: String,
    val files: Map<String, ModelFileState>,
    val wifiOnly: Boolean = true,
    /** Modelli di cui l'utente ha letto e accettato la licenza. */
    val accepted: Set<String> = emptySet(),
    /** Usare il modello locale quando c'è (spegnibile senza cancellare il file). */
    val enabled: Boolean = true,
    /** Modalità privata: tutto sul telefono anche online (SPEC §4.C). */
    val privateMode: Boolean = false,
    val downloading: String? = null,
) {
    val selected: LocalModelOption get() = LocalModelCatalog.byId(selectedId) ?: LocalModelCatalog.GEMMA4_E2B
    fun stateOf(o: LocalModelOption): ModelFileState = files[o.file.id] ?: ModelFileState.Absent
}

/**
 * Scaricamento, verifica e cancellazione dei modelli locali, più le
 * impostazioni (modello scelto, solo Wi-Fi, licenza accettata, modalità
 * privata). Il download passa dal [DownloadCenter] (scaricatore unico, servizio
 * in primo piano, ripresa e tentativi): chiudere la scheda o uscire dall'app
 * non lo ferma; se il processo muore il `.part` resta e «Riprendi» parte da lì.
 */
class LocalModelManager(
    context: Context,
    private val prefs: KeyValueStorage,
    private val scope: CoroutineScope,
    private val downloads: DownloadCenter,
) {
    private val dir = File(context.filesDir, "models")

    /**
     * Solo debug, come `voice-test.wav`: un `.litertlm` qualsiasi messo con
     * `adb push … /sdcard/Android/data/io.github.enricof64.eri.debug/files/local-model-test.litertlm`
     * sostituisce il modello scelto (per provare LiteRT-LM sull'emulatore con
     * un modello piccolo, senza scaricare 2,6 GB). Togliere il file per tornare normali.
     */
    private val testModel: File? = if (BuildConfig.DEBUG) context.getExternalFilesDir(null)?.let { File(it, "local-model-test.litertlm") } else null
    private val _state = MutableStateFlow(
        LocalModelUi(
            selectedId = prefs.getString(K_SELECTED) ?: LocalModelCatalog.GEMMA4_E2B.file.id,
            files = emptyMap(),
            wifiOnly = prefs.getString(K_WIFI) != "0",
            accepted = prefs.getString(K_ACCEPTED)?.split(',')?.filter { it.isNotBlank() }?.toSet().orEmpty(),
            enabled = prefs.getString(K_ENABLED) != "0",
            privateMode = prefs.getString(K_PRIVATE) == "1",
        ),
    )
    val state: StateFlow<LocalModelUi> = _state.asStateFlow()

    val model = LiteRtLocalModel(context, scope, modelPath = ::readyPath)

    private val activityManager = context.getSystemService(android.app.ActivityManager::class.java)

    /**
     * Tiene il modello locale caricato in memoria (telefono di prova, 07/10: 7,6 s di
     * caricamento a ogni richiesta col modello che si scaricava dopo 3 minuti).
     * Solo se il modello è acceso e scaricato, e solo se la RAM libera basta
     * (file + [WARM_MARGIN_BYTES]); altrimenti resta il caricamento a richiesta.
     * Chiamato all'avvio del servizio dell'assistente e a ogni apertura dell'Assist.
     */
    fun keepWarm(why: String) {
        val path = readyPath() ?: return
        if (model.isWarm) return
        val size = File(path).length()
        val mi = android.app.ActivityManager.MemoryInfo().also { activityManager?.getMemoryInfo(it) }
        if (mi.lowMemory || mi.availMem < size + WARM_MARGIN_BYTES) {
            android.util.Log.i(
                LiteRtLocalModel.TAG,
                "modello locale NON tenuto caldo ($why): RAM libera ${mi.availMem shr 20} MB, servono ${(size + WARM_MARGIN_BYTES) shr 20} MB",
            )
            return
        }
        model.keepWarm(why)
    }

    /** Il sistema chiede memoria: il modello caldo è la prima cosa da restituire. */
    fun onTrimMemory(level: Int) {
        @Suppress("DEPRECATION")
        val release = level == android.content.ComponentCallbacks2.TRIM_MEMORY_RUNNING_LOW ||
            level == android.content.ComponentCallbacks2.TRIM_MEMORY_RUNNING_CRITICAL ||
            level >= android.content.ComponentCallbacks2.TRIM_MEMORY_BACKGROUND
        if (release) model.release("onTrimMemory livello $level")
    }

    init {
        refresh()
    }

    private fun dest(f: ModelFileSpec) = File(dir, f.fileName)
    private fun downloadId(f: ModelFileSpec) = "modello:${f.id}"

    /** Stato su disco (il file finale esiste solo se verificato: lo si rinomina dopo lo SHA-256). */
    private fun diskState(f: ModelFileSpec): ModelFileState {
        val d = dest(f)
        return ModelFileState.onDisk(f, d.takeIf { it.isFile }?.length(), File(d.path + ".part").takeIf { it.isFile }?.length(), d.absolutePath)
    }

    /** Rilegge il disco, MA non tocca il file che si sta scaricando (prima: riaprire la scheda lo mostrava «Interrotto»). */
    fun refresh() = _state.update { s ->
        s.copy(
            files = LocalModelCatalog.ALL.associate { o ->
                o.file.id to (if (downloads.isActive(downloadId(o.file))) s.files[o.file.id] ?: diskState(o.file) else diskState(o.file))
            },
        )
    }

    /** Il file del modello scelto, se è scaricato, verificato e il modello locale è acceso. */
    fun readyPath(): String? {
        val s = _state.value
        if (!s.enabled) return null
        testModel?.takeIf { it.isFile }?.let { return it.absolutePath }
        return (diskState(s.selected.file) as? ModelFileState.Ready)?.path
    }

    fun select(id: String) {
        prefs.putString(K_SELECTED, id)
        _state.update { it.copy(selectedId = id) }
        model.unload()
    }

    fun setWifiOnly(on: Boolean) {
        prefs.putString(K_WIFI, if (on) "1" else "0")
        _state.update { it.copy(wifiOnly = on) }
        downloads.net.poke() // un download in attesa del Wi-Fi ricontrolla subito
    }

    fun setEnabled(on: Boolean) {
        prefs.putString(K_ENABLED, if (on) "1" else "0")
        _state.update { it.copy(enabled = on) }
        if (!on) model.unload()
    }

    fun setPrivateMode(on: Boolean) {
        prefs.putString(K_PRIVATE, if (on) "1" else "0")
        _state.update { it.copy(privateMode = on) }
    }

    fun acceptLicense(id: String) {
        val acc = _state.value.accepted + id
        prefs.putString(K_ACCEPTED, acc.joinToString(","))
        _state.update { it.copy(accepted = acc) }
    }

    fun download(o: LocalModelOption) {
        Log.i(TAG, "download richiesto ${o.file.id} (licenza accettata=${o.file.id in _state.value.accepted}, in corso=${_state.value.downloading})")
        if (o.file.id !in _state.value.accepted) return // la licenza si accetta prima, dalla scheda
        if (_state.value.downloading != null) return
        val f = o.file
        dir.mkdirs()
        val spec = f.toDownload(dir.absolutePath)
        val started = downloads.run(downloadId(f), o.title, spec) { report ->
            _state.update { it.copy(downloading = f.id) }
            var resumeFrom = File(spec.dest + ".part").length()
            try {
                downloads.download(spec, wifiOnly = { _state.value.wifiOnly }).collect { st ->
                    report(st, null)
                    if (st is DownloadState.Running) resumeFrom = st.done
                    if (st is DownloadState.Waiting) resumeFrom = st.done
                    val ui = ModelFileState.from(st, resumeFrom)
                    _state.update { it.copy(files = it.files + (f.id to ui)) }
                    if (st is DownloadState.Done || st is DownloadState.Failed) Log.i(TAG, "modello ${f.id}: $st")
                }
            } finally {
                val last = _state.value.files[f.id]
                _state.update { it.copy(downloading = null) }
                // Un errore resta a schermo col suo testo; altrimenti (pausa, fatto) si rilegge il disco.
                if (last !is ModelFileState.Failed) _state.update { s -> s.copy(files = s.files + (f.id to diskState(f))) }
            }
        }
        if (!started) Log.i(TAG, "modello ${f.id}: download già in corso")
    }

    /** Ferma il download: il `.part` resta e si riprende da lì. */
    fun cancel() {
        val id = _state.value.downloading ?: return
        downloads.pause("modello:$id")
    }

    fun delete(o: LocalModelOption) {
        if (_state.value.downloading == o.file.id) downloads.cancel(downloadId(o.file))
        model.unload()
        val d = dest(o.file)
        d.delete()
        File(d.path + ".part").delete()
        refresh()
    }

    /** Ricalcola lo SHA-256 del file (dalla scheda, «Verifica»). */
    fun verify(o: LocalModelOption, done: (Boolean) -> Unit) {
        scope.launch(Dispatchers.IO) {
            _state.update { it.copy(files = it.files + (o.file.id to ModelFileState.Verifying)) }
            val d = dest(o.file)
            val ok = try {
                d.isFile && d.length() == o.file.sizeBytes && downloads.io.sha256(d.absolutePath).equals(o.file.sha256, ignoreCase = true)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "verifica ${o.file.id}: ${e.message}")
                false
            }
            if (!ok) d.delete()
            refresh()
            done(ok)
        }
    }

    fun freeBytes(): Long = runCatching { android.os.StatFs(dir.apply { mkdirs() }.absolutePath).availableBytes }.getOrDefault(0)

    companion object {
        const val TAG = "BrainLocal"
        private const val K_SELECTED = "local_model.selected"
        private const val K_WIFI = "local_model.wifi_only"
        private const val K_ACCEPTED = "local_model.license_accepted"
        private const val K_ENABLED = "local_model.enabled"
        /** RAM libera da lasciare oltre al file del modello per tenerlo caldo. */
        private const val WARM_MARGIN_BYTES = 1_536L shl 20
        private const val K_PRIVATE = "local_model.private_mode"
    }
}
