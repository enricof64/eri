// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.offline

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.util.Log
import io.github.enricof64.eri.download.AndroidDownloadIo
import io.github.enricof64.eri.assist.voice.wake.CustomWakeWord
import io.github.enricof64.eri.download.DownloadCenter
import io.github.enricof64.eri.shared.appsettings.AppSettingsFields
import io.github.enricof64.eri.shared.assist.voice.offline.EchoOfflineBrain
import io.github.enricof64.eri.shared.assist.voice.offline.HybridAssistConnector
import io.github.enricof64.eri.shared.assist.voice.offline.LocalAssistTransport
import io.github.enricof64.eri.shared.assist.voice.offline.NetworkHealth
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineBrain
import io.github.enricof64.eri.shared.assist.voice.offline.TextToSpeech
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePack
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePreference
import io.github.enricof64.eri.shared.assist.voice.offline.WakeWordSpec
import io.github.enricof64.eri.shared.download.DownloadState
import io.github.enricof64.eri.shared.download.FileDownload
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.Locale

private const val TAG = "BrainVoice"

/** Stato di un pacchetto per la UI. */
sealed class PackStatus {
    data object Missing : PackStatus()
    data class Downloading(val fraction: Float, val doneBytes: Long) : PackStatus()
    /** In pausa da solo (rete, Wi-Fi, prossimo tentativo): riparte senza toccare nulla. */
    data class Waiting(val fraction: Float, val doneBytes: Long, val message: String) : PackStatus()
    data object Verifying : PackStatus()
    data class Extracting(val bytes: Long) : PackStatus()
    data object Installed : PackStatus()
    data class Failed(val message: String) : PackStatus()
}

data class OfflineVoiceSettings(
    val preference: VoicePreference = VoicePreference.AUTO,
    val wifiOnly: Boolean = true,
    val wakeWord: Boolean = false,
    /** «Battery saver listening»: speech gate in front of the wake-word model + background thread priority. On by default since 2026-12-29 (app-wide drain with the mode off was estimated at ~49 mAh/h on one phone). */
    val batterySaver: Boolean = true,
    /** «Extra check» (experimental): a second stage re-examines each wake-word trigger. For now it only counts and logs; it never rejects. Off by default. */
    val twoStage: Boolean = false,
    /** «Pause in a pocket»: stop listening while the screen is off and the proximity sensor is covered. Off by default. */
    val pocketPause: Boolean = false,
    /** Quale parola di attivazione ([VoicePacks.WAKE_WORDS], per id). */
    val wakePhrase: String = VoicePacks.WAKE_WORD.id,
    /** Lingua della voce; null = quella del telefono (se it/fr/en), altrimenti italiano. */
    val lang: VoiceLang? = null,
)

/**
 * Dove stanno i modelli e quali sono installati. Cartella: memoria esterna
 * PRIVATA dell'app (`Android/data/<pacchetto>/files/voice-models`, cancellata
 * con l'app, invisibile alle altre app) — come il WAV di prova, ci si può
 * copiare un modello con `adb push` per provarlo senza scaricarlo.
 * Un pacchetto è installato quando c'è il marcatore `.ok`, scritto per ultimo.
 */
class VoicePackStore(context: Context) {
    val root: File = (context.getExternalFilesDir("voice-models") ?: File(context.filesDir, "voice-models")).apply { mkdirs() }
    private val downloads = File(root, ".download").apply { mkdirs() }

    fun dirOf(pack: VoicePack) = File(root, pack.dir)
    fun marker(pack: VoicePack) = File(dirOf(pack), ".ok")
    fun archiveOf(pack: VoicePack) = File(downloads, pack.archiveName)

    fun isInstalled(pack: VoicePack): Boolean = marker(pack).isFile ||
        // copiato a mano (adb push) senza marcatore: basta che ci siano i file
        (dirOf(pack).isDirectory && dirOf(pack).list()?.any { it.endsWith(".onnx") } == true && File(dirOf(pack), "tokens.txt").isFile)

    fun installedBytes(pack: VoicePack): Long = dirOf(pack).walkTopDown().filter { it.isFile }.sumOf { it.length() }
}

/**
 * La voce offline dell'app (P4b): impostazioni, pacchetti, motori, e il
 * `connect` ibrido che la sessione voce usa al posto del solo WebSocket.
 * Un'istanza nell'AppContainer.
 */
class OfflineVoice(private val context: Context, private val appScope: CoroutineScope, private val downloads: DownloadCenter) {
    private val prefs = context.getSharedPreferences("voce_offline", Context.MODE_PRIVATE)
    val store = VoicePackStore(context)

    private val _settings = MutableStateFlow(loadSettings())
    val settings: StateFlow<OfflineVoiceSettings> = _settings.asStateFlow()

    private val _packs = MutableStateFlow(VoicePacks.ALL.associate { it.id to statusOnDisk(it) })
    val packs: StateFlow<Map<String, PackStatus>> = _packs.asStateFlow()

    val stt by lazy { SherpaSpeechToText(store) }
    val piper by lazy { SherpaTextToSpeech(store) }
    val systemTts by lazy { SystemTextToSpeech(context) }
    val ttsChain: List<TextToSpeech> get() = listOf(piper, systemTts)
    val wakeWord by lazy { SherpaWakeWord(store) { wakeWordSpec().keywords } }

    /**
     * The person's assistant name, for the custom wake word. Set by the app container once it knows the
     * signed-in profile; null (the default) keeps «Hey ERI»/«Ehi ERI».
     */
    @Volatile var assistantName: () -> String? = { null }

    /** The custom wake word made from the assistant name (EXPERIMENTAL, off until enrolled). */
    @Volatile var wakeRemote: io.github.enricof64.eri.shared.assist.voice.wake.WakeWordRemote = io.github.enricof64.eri.shared.assist.voice.wake.LocalOnlyRemote
    val customWake by lazy { CustomWakeWord(context, store, appScope, { assistantName() }, wakeRemote) }

    /**
     * La parola di attivazione in uso: quella della build se c'e', altrimenti la parola
     * personalizzata dal nome dell'assistente se la persona l'ha configurata, altrimenti la scelta
     * nelle impostazioni («Hey ERI» di base).
     */
    fun wakeWordSpec(): WakeWordSpec {
        val base = WakeWordConfig.spec(_settings.value.wakePhrase)
        return if (WakeWordConfig.fixedByBuild) base else customWake.resolve(base).spec
    }

    /** Memoria della salute della rete fra un'apertura dell'Assist e l'altra. */
    val health = NetworkHealth()

    /**
     * Chi risponde offline. Oggi l'eco onesto («non ho un modello, ho capito…»);
     * P4a (modello locale + router a 4 livelli) lo sostituisce qui.
     */
    @Volatile var brain: OfflineBrain = EchoOfflineBrain()

    // ── Impostazioni ────────────────────────────────────────────────────────

    private fun loadSettings() = OfflineVoiceSettings(
        preference = runCatching { VoicePreference.valueOf(prefs.getString("preference", null) ?: "AUTO") }.getOrDefault(VoicePreference.AUTO),
        wifiOnly = prefs.getBoolean("wifi_only", true),
        wakeWord = prefs.getBoolean("wake_word", false),
        batterySaver = prefs.getBoolean("wake_battery_saver", true),
        twoStage = prefs.getBoolean("wake_two_stage", false),
        pocketPause = prefs.getBoolean("wake_pocket_pause", false),
        // un valore salvato non più nel catalogo diventa la predefinita (VoicePacks.migrateWakeWordId)
        wakePhrase = VoicePacks.migrateWakeWordId(prefs.getString("wake_phrase", null)),
        lang = VoiceLang.fromCode(prefs.getString("lang", null)),
    )

    /**
     * The phrase is the person's choice, on the server since SPEC §182 (`wake_phrase`):
     * a change made here is pushed there. Everything else here stays on this phone.
     */
    var onWakePhraseChanged: (() -> Unit)? = null

    /** This phone has a phrase of its own (the first sync pushes it). */
    val wakePhraseSet: Boolean get() = prefs.contains("wake_phrase")

    /** The server's phrase (SPEC §182): unknown ids ignored, nothing pushed back. */
    fun applyServerWakePhrase(id: String) {
        if (VoicePacks.WAKE_WORDS.none { it.id == id }) return
        if (id == _settings.value.wakePhrase && wakePhraseSet) return
        write(_settings.value.copy(wakePhrase = id))
    }

    /**
     * SPEC §182.5: the mode, the language and «download on Wi-Fi only» are the person's
     * choice too (`voice_offline_mode`, `voice_offline_lang`, `voice_offline_wifi_only`);
     * called with the field changed here. The wake word on/off and the models stay here.
     */
    var onVoicePrefChanged: ((String) -> Unit)? = null

    /** The voice preferences this phone has of its own (the first sync pushes them). */
    val voicePrefsSet: Set<String> get() = buildSet {
        if (prefs.contains("preference")) add(AppSettingsFields.VOICE_OFFLINE_MODE)
        if (prefs.contains("lang")) add(AppSettingsFields.VOICE_OFFLINE_LANG)
        if (prefs.contains("wifi_only")) add(AppSettingsFields.VOICE_OFFLINE_WIFI_ONLY)
    }

    /** The wire values of [OfflineVoiceSettings.preference] and [OfflineVoiceSettings.lang] (`auto` = the phone's language). */
    fun wireMode(): String = _settings.value.preference.name.lowercase()
    fun wireLang(): String = _settings.value.lang?.code ?: "auto"

    /** The server's voice preferences (null = not stored); unknown values ignored, nothing pushed back. */
    fun applyServerVoice(mode: String?, lang: String?, wifiOnly: Boolean?) {
        val cur = _settings.value
        var next = cur
        mode?.let { m -> VoicePreference.entries.firstOrNull { it.name.equals(m, ignoreCase = true) }?.let { next = next.copy(preference = it) } }
        when {
            lang == "auto" -> next = next.copy(lang = null)
            lang != null -> VoiceLang.fromCode(lang)?.let { next = next.copy(lang = it) }
        }
        wifiOnly?.let { next = next.copy(wifiOnly = it) }
        if (next != cur) write(next)
    }

    fun update(f: (OfflineVoiceSettings) -> OfflineVoiceSettings) {
        val before = _settings.value
        val s = f(before)
        write(s)
        if (s.wakePhrase != before.wakePhrase) onWakePhraseChanged?.invoke()
        if (s.preference != before.preference) onVoicePrefChanged?.invoke(AppSettingsFields.VOICE_OFFLINE_MODE)
        if (s.lang != before.lang) onVoicePrefChanged?.invoke(AppSettingsFields.VOICE_OFFLINE_LANG)
        if (s.wifiOnly != before.wifiOnly) onVoicePrefChanged?.invoke(AppSettingsFields.VOICE_OFFLINE_WIFI_ONLY)
    }

    private fun write(s: OfflineVoiceSettings) {
        _settings.value = s
        prefs.edit()
            .putString("preference", s.preference.name)
            .putBoolean("wifi_only", s.wifiOnly)
            .putBoolean("wake_word", s.wakeWord)
            .putBoolean("wake_battery_saver", s.batterySaver)
            .putBoolean("wake_two_stage", s.twoStage)
            .putBoolean("wake_pocket_pause", s.pocketPause)
            .putString("wake_phrase", s.wakePhrase)
            .putString("lang", s.lang?.code)
            .apply()
        downloads.net.poke() // «solo Wi-Fi» cambiato: un download in attesa ricontrolla subito
    }

    /** Lingua della voce: impostata, o quella del telefono se è una delle tre, o italiano. */
    fun voiceLang(): VoiceLang = _settings.value.lang ?: VoiceLang.fromCode(Locale.getDefault().language) ?: VoiceLang.IT

    // ── Pacchetti ───────────────────────────────────────────────────────────

    private fun statusOnDisk(p: VoicePack): PackStatus = if (store.isInstalled(p)) PackStatus.Installed else PackStatus.Missing

    private fun setStatus(p: VoicePack, s: PackStatus) = _packs.update { it + (p.id to s) }

    fun refresh() {
        _packs.update { cur -> VoicePacks.ALL.associate { p -> p.id to (if (downloads.isActive(idOf(p))) cur[p.id] ?: PackStatus.Missing else statusOnDisk(p)) } }
    }

    fun freeBytes(): Long = downloads.io.freeBytes(store.root.path)

    private fun idOf(p: VoicePack) = "voce:${p.id}"

    fun download(p: VoicePack) {
        val archive = store.archiveOf(p)
        val spec = FileDownload(p.url, p.sha256, p.archiveBytes, archive.path, extraBytes = p.installedBytes)
        Log.i(TAG, "download richiesto ${p.id} → ${archive.path}")
        downloads.run(idOf(p), p.title, spec) { report ->
            try {
                var ok = false
                downloads.download(spec, wifiOnly = { _settings.value.wifiOnly }).collect { st ->
                    report(st, null)
                    when (st) {
                        is DownloadState.Running -> setStatus(p, PackStatus.Downloading(st.fraction, st.done))
                        is DownloadState.Waiting -> setStatus(p, PackStatus.Waiting(st.fraction, st.done, st.message))
                        DownloadState.Verifying -> setStatus(p, PackStatus.Verifying)
                        is DownloadState.Failed -> setStatus(p, PackStatus.Failed(st.message))
                        is DownloadState.Done -> ok = true
                    }
                }
                if (!ok) return@run
                report(null, "Scompatto…")
                install(p, archive) { bytes -> report(null, "Scompatto… ${bytes / 1_048_576} di ~${p.installedBytes / 1_048_576} MB") }
                setStatus(p, PackStatus.Installed)
                Log.i(TAG, "pacchetto ${p.id} installato (${store.installedBytes(p) / 1_048_576} MB)")
            } catch (e: CancellationException) {
                setStatus(p, statusOnDisk(p))
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "pacchetto ${p.id}: ${e.message}")
                setStatus(p, PackStatus.Failed("Installazione fallita: ${e.message ?: e::class.java.simpleName}"))
            }
        }
    }

    private suspend fun install(p: VoicePack, archive: File, onBytes: (Long) -> Unit = {}) = withContext(Dispatchers.IO) {
        Log.i(TAG, "installo ${p.id} da ${archive.path} (${archive.length() / 1_048_576} MB)")
        val tmp = File(store.root, ".tmp-${p.id}")
        tmp.deleteRecursively()
        setStatus(p, PackStatus.Extracting(0))
        AndroidDownloadIo.extractTarBz2(archive, tmp) { setStatus(p, PackStatus.Extracting(it)); onBytes(it) }
        val extracted = File(tmp, p.dir)
        check(extracted.isDirectory) { "l'archivio non contiene ${p.dir}" }
        p.prune.forEach { File(extracted, it).deleteRecursively() }
        val dest = store.dirOf(p)
        dest.deleteRecursively()
        check(extracted.renameTo(dest)) { "spostamento fallito" }
        tmp.deleteRecursively()
        File(dest, ".ok").writeText(p.sha256)
        archive.delete()
    }

    /** Ferma il download (il `.part` resta: «Scarica» riprende da lì). */
    fun cancel(p: VoicePack) {
        downloads.pause(idOf(p))
        setStatus(p, statusOnDisk(p))
    }

    fun delete(p: VoicePack) {
        downloads.cancel(idOf(p)) // ferma e cancella anche il .part
        when (p.kind) {
            VoicePack.Kind.STT -> stt.release()
            VoicePack.Kind.TTS -> piper.release()
            VoicePack.Kind.KWS -> Unit
        }
        appScope.launch(Dispatchers.IO) {
            store.dirOf(p).deleteRecursively()
            store.archiveOf(p).delete()
            File(store.archiveOf(p).path + ".part").delete()
            setStatus(p, PackStatus.Missing)
        }
    }

    // ── Il connect della sessione voce ───────────────────────────────────────

    fun networkAvailable(): Boolean {
        val cm = context.getSystemService(ConnectivityManager::class.java) ?: return false
        val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
    }

    /**
     * Il `connect` per [io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession]:
     * server quando si può, telefono quando no (SPEC §4.C). [scope] è quello
     * della sessione (un thread solo).
     */
    fun connector(scope: CoroutineScope, server: suspend (ClientMessage.Hello) -> AssistTransport) = HybridAssistConnector(
        scope = scope,
        preference = { _settings.value.preference },
        networkAvailable = { networkAvailable() },
        health = health,
        server = server,
        local = { decision, hello, emitReady ->
            // si scalda lo STT appena si va sul telefono: il primo caricamento di Parakeet costa secondi
            appScope.launch { runCatching { stt.warmUp() } }
            LocalAssistTransport(
                scope = scope,
                stt = stt,
                tts = ttsChain,
                brain = brain,
                decision = decision,
                hello = hello.copy(lang = voiceLang().code),
                emitReady = emitReady,
                log = { Log.i(TAG, it) },
            )
        },
        log = { Log.i(TAG, it) },
        routeLog = { Log.i(io.github.enricof64.eri.shared.assist.local.TierRouter.LOG_TAG, it) },
    )
}
