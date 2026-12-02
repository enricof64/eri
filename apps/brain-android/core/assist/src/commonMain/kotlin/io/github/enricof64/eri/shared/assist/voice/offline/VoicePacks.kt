// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.offline

/**
 * Catalogo dei pacchetti della voce offline (SPEC §4.C). Archivi `.tar.bz2`
 * pubblicati da k2-fsa/sherpa-onnx (release `asr-models`, `tts-models`,
 * `kws-models`); l'impronta SHA-256 è quella che GitHub dichiara per l'asset
 * (`digest`), tranne il KWS che non la dichiara ed è stata calcolata qui
 * scaricandolo (06/10/2026). Mai dentro l'APK: si scaricano dalle impostazioni.
 *
 * [installedBytes] è misurato scompattando gli archivi (06/10/2026).
 */
data class VoicePack(
    val id: String,
    val kind: Kind,
    /** Lingue servite: lo STT Parakeet v3 le serve tutte e tre. */
    val langs: Set<VoiceLang>,
    val title: String,
    val url: String,
    val sha256: String,
    val archiveBytes: Long,
    val installedBytes: Long,
    /** Cartella dentro l'archivio (= cartella finale sotto la radice dei modelli). */
    val dir: String,
    val license: String,
    /** File dentro [dir] che non servono e si cancellano dopo l'estrazione. */
    val prune: List<String> = emptyList(),
) {
    enum class Kind { STT, TTS, KWS }

    val archiveName: String get() = url.substringAfterLast('/')
}

object VoicePacks {
    private const val GH = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

    val STT_PARAKEET = VoicePack(
        id = "stt-parakeet-v3",
        kind = VoicePack.Kind.STT,
        langs = VoiceLang.entries.toSet(),
        title = "Trascrizione (Parakeet TDT 0.6B v3, it/fr/en + 22 lingue)",
        url = "$GH/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
        sha256 = "5793d0fd397c5778d2cf2126994d58e9d56b1be7c04d13c7a15bb1b4eafb16bf",
        archiveBytes = 487_170_055,
        installedBytes = 670_478_772,
        dir = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
        license = "CC-BY-4.0 (NVIDIA)",
        prune = listOf("test_wavs"),
    )

    val TTS_IT = VoicePack(
        id = "tts-it-paola",
        kind = VoicePack.Kind.TTS,
        langs = setOf(VoiceLang.IT),
        title = "Voce italiana (Piper «paola», media)",
        url = "$GH/tts-models/vits-piper-it_IT-paola-medium.tar.bz2",
        sha256 = "7541f75778afa164e44e34baaef63befad7698595df26a95ca944b63ef1a16b4",
        archiveBytes = 67_221_173,
        installedBytes = 82_700_000,
        dir = "vits-piper-it_IT-paola-medium",
        license = "Piper MIT, dati CC0-1.0",
    )

    val TTS_FR = VoicePack(
        id = "tts-fr-siwis",
        kind = VoicePack.Kind.TTS,
        langs = setOf(VoiceLang.FR),
        title = "Voix française (Piper «siwis», moyenne)",
        url = "$GH/tts-models/vits-piper-fr_FR-siwis-medium.tar.bz2",
        sha256 = "375909aa30842b3a4efa10b1beb1d761af792960ae6873b4d53889f96c66195b",
        archiveBytes = 67_207_459,
        installedBytes = 82_700_000,
        dir = "vits-piper-fr_FR-siwis-medium",
        license = "Piper MIT, dati SIWIS CC-BY-4.0",
    )

    val TTS_EN = VoicePack(
        id = "tts-en-cori",
        kind = VoicePack.Kind.TTS,
        langs = setOf(VoiceLang.EN),
        title = "English voice (Piper «cori», medium, UK)",
        url = "$GH/tts-models/vits-piper-en_GB-cori-medium.tar.bz2",
        sha256 = "49c9a5361bbdd95d7ca9687c4de11e5908481f65e7c7c368960df79949fdac2b",
        archiveBytes = 67_257_412,
        installedBytes = 82_700_000,
        dir = "vits-piper-en_GB-cori-medium",
        license = "Piper MIT, dati LibriVox pubblico dominio",
    )

    /**
     * NON la variante `-mobile` dello stesso modello: con sherpa-onnx 1.13.8 il
     * suo encoder fallisce al primo decode («Reshape … {17,1,128} → {8,2,1,128}»,
     * abort nativo = app chiusa). Visto sull'emulatore e riprodotto sul server
     * con sherpa-onnx Python il 06/10; questa variante invece riconosce la parola
     * di attivazione predefinita ([WAKE_WORD]) e tace su una frase senza.
     *
     * Il modello e' generico (inglese, vocabolario aperto): le frasi stanno nelle
     * [WAKE_WORDS], non nel pacchetto. L'`id` e' solo la chiave in memoria: sul
     * disco il pacchetto sta in [VoicePack.dir] (il nome del modello), quindi
     * rinominare l'id non fa riscaricare niente.
     */
    val KWS_WAKE_WORD = VoicePack(
        id = "kws-wake-word",
        kind = VoicePack.Kind.KWS,
        langs = VoiceLang.entries.toSet(),
        title = "Parola di attivazione (KWS zipformer 3.3M)",
        url = "$GH/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2",
        sha256 = "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a",
        archiveBytes = 17_626_723,
        // spazio per scompattare; dopo la potatura restano ~6,3 MB
        installedBytes = 19_400_000,
        dir = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01",
        license = "Apache-2.0",
        prune = listOf(
            "test_wavs", "encoder-epoch-12-avg-2-chunk-16-left-64.onnx",
            "joiner-epoch-12-avg-2-chunk-16-left-64.onnx", "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
        ),
    )

    val ALL: List<VoicePack> = listOf(STT_PARAKEET, TTS_IT, TTS_FR, TTS_EN, KWS_WAKE_WORD)

    fun byId(id: String): VoicePack? = ALL.firstOrNull { it.id == id }

    fun tts(lang: VoiceLang): VoicePack = when (lang) {
        VoiceLang.IT -> TTS_IT
        VoiceLang.FR -> TTS_FR
        VoiceLang.EN -> TTS_EN
    }

    /**
     * Le parole di attivazione fra cui si sceglie nelle impostazioni, per il
     * modello KWS inglese (BPE gigaspeech, vocabolario aperto): ogni riga e' una
     * frase in token del suo bpe.model (verificati con sentencepiece). `:` =
     * spinta, `#` = soglia, `@` = nome nel log. Tarate sul server il 06/11/2026
     * con lo stesso modello e lo stesso sherpa-onnx (SPEC §178): voci sintetiche
     * italiane per i mancati, ore di film italiani e Wikipedia letta per i falsi
     * allarmi, con il tetto di circa un falso allarme all'ora.
     */
    val ERI = WakeWordSpec(
        id = "eri",
        label = "Hey ERI",
        keywords = ERI_KEYWORDS,
    )

    /**
     * «Ehi ERI»: piu' righe perche' il modello e' inglese e sente la frase
     * italiana in piu' modi («hey eri», «ehi eri», «hey eddie» per la r battuta,
     * «hey airy»…). Misurata (SPEC §178): la riconosce circa una volta su tre, molto
     * meno di una parola inglese; per ora e' il prezzo del nome. «ERI» da solo NO:
     * due token, scatta su «eri», «e ieri», «Harry».
     */
    val EHI_ERI = WakeWordSpec(
        id = "ehi-eri",
        label = "Ehi ERI",
        keywords = EHI_ERI_KEYWORDS,
    )

    /** La scelta nelle impostazioni, la prima e' la predefinita. */
    val WAKE_WORDS: List<WakeWordSpec> = listOf(ERI, EHI_ERI)

    /** La parola di attivazione predefinita. */
    val WAKE_WORD: WakeWordSpec get() = WAKE_WORDS.first()

    /** La parola scelta nelle impostazioni ([WakeWordSpec.id]); sconosciuta o assente = [WAKE_WORD]. */
    fun wakeWordById(id: String?): WakeWordSpec = WAKE_WORDS.firstOrNull { it.id == id } ?: WAKE_WORD

    /**
     * Quale parola usa chi aggiorna l'app: una scelta nota resta; qualsiasi altro
     * valore (assente, o una parola ritirata da una versione precedente) diventa
     * la predefinita [WAKE_WORD]. E' la migrazione una tantum del valore salvato:
     * non nomina le parole ritirate, quindi non serve ripulirla in seguito.
     */
    fun migrateWakeWordId(storedId: String?): String =
        storedId?.takeIf { id -> WAKE_WORDS.any { it.id == id } } ?: WAKE_WORD.id

    /**
     * La parola di attivazione della build: [label] e [keywords] dalle
     * impostazioni di build (`brain.wakeWord.label` / `brain.wakeWord.keywords`,
     * righe separate da `;`). Vuote = null, e vale la scelta delle impostazioni;
     * altrimenti la build impone la sua (e le impostazioni non offrono scelta).
     */
    fun buildWakeWord(label: String, keywords: String): WakeWordSpec? {
        val k = keywords.split(';', '\n').map { it.trim() }.filter { it.isNotEmpty() }
        if (k.isEmpty()) return null
        return WakeWordSpec(id = "build", label = label.trim().ifEmpty { "ERI" }, keywords = k.joinToString("\n"))
    }

    /** La parola in uso: quella della build se c'e', altrimenti quella scelta ([chosenId]). */
    fun wakeWord(label: String, keywords: String, chosenId: String?): WakeWordSpec {
        buildWakeWord(label, keywords)?.let { return it }
        val chosen = wakeWordById(chosenId)
        return if (label.isBlank()) chosen else chosen.copy(label = label.trim())
    }
}

// Spinta 3.0 e soglia 0.05 come per «Ehi ERI» (SPEC §178). «Hey ERI» e' il
// sottoinsieme inglese delle righe di «Ehi ERI»: stesse frasi misurate, ma non
// ancora tarato a parte.
private const val ERI_KEYWORDS =
    "▁HE Y ▁E RI :3.0 #0.05 @ERI\n" +
        "▁HE Y ▁ Y E RI :3.0 #0.05 @ERI\n" +
        "▁HE Y ▁A RI :3.0 #0.05 @ERI\n" +
        "▁HE Y ▁A IR Y :3.0 #0.05 @ERI\n" +
        "▁HE Y ▁ ED DI E :3.0 #0.05 @ERI"

// «hey eri», «ehi eri», «hey yeri», «hey ari», «hey airy», «hey eddie» (la r
// battuta italiana il modello inglese la sente come una d). Piu' spinta o meno
// soglia di cosi' e i falsi allarmi passano i 2 all'ora.
private const val EHI_ERI_KEYWORDS =
    "▁HE Y ▁E RI :3.0 #0.05 @EHI_ERI\n" +
        "▁E H I ▁E RI :3.0 #0.05 @EHI_ERI\n" +
        "▁HE Y ▁ Y E RI :3.0 #0.05 @EHI_ERI\n" +
        "▁HE Y ▁A RI :3.0 #0.05 @EHI_ERI\n" +
        "▁HE Y ▁A IR Y :3.0 #0.05 @EHI_ERI\n" +
        "▁HE Y ▁ ED DI E :3.0 #0.05 @EHI_ERI"

/**
 * Una parola di attivazione: [label] e' cio' che l'utente deve DIRE (lo mostra
 * la UI), [keywords] il file delle parole chiave del KWS di sherpa-onnx (token
 * BPE del bpe.model del modello, una frase per riga), [id] la chiave salvata
 * nelle impostazioni.
 */
data class WakeWordSpec(val id: String, val label: String, val keywords: String)
