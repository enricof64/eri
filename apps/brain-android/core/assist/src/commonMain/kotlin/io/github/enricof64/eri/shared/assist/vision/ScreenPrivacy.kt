// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.vision

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer

// Privacy dello schermo (P3 «Occhi»): QUANDO l'Assist può mandare al server il
// testo dello schermo o lo screenshot. Logica pura, provata dai test; Android
// le passa solo i fatti (pacchetto in primo piano, finestra protetta, cosa ha
// consegnato il sistema).

/**
 * App per cui ERI non manda MAI né testo dello schermo né screenshot.
 *
 * Modelli in stile glob, senza distinzione fra maiuscole e minuscole:
 * `fr.lcl.*` (il pacchetto e i suoi sotto-pacchetti), `*keepass*` (ovunque nel
 * nome), `com.revolut.revolut` (esatto). `*` vale una sequenza qualsiasi,
 * anche vuota; `fr.lcl.*` vale anche per `fr.lcl` nudo.
 */
object ExcludedApps {

    /** Banche e password manager: l'elenco di partenza, modificabile dall'utente. */
    val DEFAULTS: List<String> = listOf(
        "fr.creditagricole.*",
        "com.boursorama.*",
        "fr.lcl.*",
        "com.revolut.*",
        "com.x8bit.bitwarden",
        "com.x8bit.bitwarden.*",
        "com.bitwarden.*",
        "*keepass*",
        "com.agilebits.onepassword*",
        "com.lastpass.*",
        "com.google.android.apps.authenticator2",
        "com.azure.authenticator",
    )

    fun matches(packageName: String, pattern: String): Boolean {
        val p = pattern.trim().lowercase()
        if (p.isEmpty()) return false
        val pkg = packageName.trim().lowercase()
        if (p.endsWith(".*") && pkg == p.removeSuffix(".*")) return true
        return globRegex(p).matches(pkg)
    }

    fun isExcluded(packageName: String?, patterns: List<String>): Boolean =
        packageName != null && patterns.any { matches(packageName, it) }

    /** Ripulisce quello che scrive l'utente: niente spazi, niente doppioni, solo caratteri da pacchetto. */
    fun normalizePattern(raw: String): String? {
        val p = raw.trim().lowercase().replace(" ", "")
        if (p.isEmpty() || p == "*") return null
        if (!p.all { it.isLetterOrDigit() || it == '.' || it == '_' || it == '*' }) return null
        return p
    }

    private fun globRegex(p: String): Regex {
        val sb = StringBuilder()
        for (c in p) {
            when (c) {
                '*' -> sb.append(".*")
                '.', '\\', '+', '?', '(', ')', '[', ']', '{', '}', '^', '$', '|' -> sb.append('\\').append(c)
                else -> sb.append(c)
            }
        }
        return Regex(sb.toString())
    }
}

/**
 * L'elenco delle app escluse. È una scelta della persona, non del telefono: dal
 * 2026-11-08 vive sul server (`screen_excluded_apps` di `/v1/app/settings`, SPEC
 * brain-assist §182), si modifica sul web e qui in parità; questa è la copia del
 * telefono, che vale anche offline. [onUserChange] avvisa la sincronizzazione di
 * una modifica fatta qui; [applyServer] scrive il valore del server senza avvisarla.
 */
class ExcludedAppsStore(private val storage: KeyValueStorage) {
    private val ser = ListSerializer(String.serializer())
    private val _patterns = MutableStateFlow(load())
    val patterns: StateFlow<List<String>> = _patterns.asStateFlow()

    private fun load(): List<String> =
        storage.getString(KEY)?.let { runCatching { BrainJson.decodeFromString(ser, it) }.getOrNull() }
            // Vuota per scelta esplicita del proprietario (06/10): il modello gira sul telefono
            // o sul server di casa, nessuna app esclusa a priori. DEFAULTS resta come
            // elenco suggerito (tasto Ripristina → resetDefaults).
            ?: emptyList()

    var onUserChange: (() -> Unit)? = null

    /** L'elenco è stato scritto almeno una volta su questo telefono (anche vuoto). */
    val isSet: Boolean get() = storage.getString(KEY) != null

    /** `false` se il modello non è valido o c'è già. */
    fun add(raw: String): Boolean {
        val p = ExcludedApps.normalizePattern(raw) ?: return false
        if (p in _patterns.value) return false
        userSave(_patterns.value + p)
        return true
    }

    fun remove(pattern: String) = userSave(_patterns.value - pattern)

    fun resetDefaults() = userSave(ExcludedApps.DEFAULTS)

    /** Il valore del server (già normalizzato da lui): nessun avviso, non torna indietro. */
    fun applyServer(list: List<String>) {
        val clean = list.mapNotNull { ExcludedApps.normalizePattern(it) }.distinct()
        if (clean != _patterns.value || !isSet) save(clean)
    }

    private fun userSave(list: List<String>) {
        save(list)
        onUserChange?.invoke()
    }

    fun isExcluded(packageName: String?): Boolean = ExcludedApps.isExcluded(packageName, _patterns.value)

    private fun save(list: List<String>) {
        _patterns.value = list
        storage.putString(KEY, BrainJson.encodeToString(ser, list))
    }

    companion object {
        const val KEY = "assist.excluded_apps"
    }
}

/** Perché l'Assist può (o non può) usare lo schermo dell'app sotto. */
enum class ScreenAccess {
    /** Testo e, su richiesta, screenshot. */
    ALLOWED,
    /** L'app è nell'elenco delle escluse. */
    EXCLUDED_APP,
    /** Finestra con FLAG_SECURE: il sistema non consegna nulla, e non si insiste. */
    SECURE_WINDOW,
    /** Non sappiamo quale app c'è sotto («Usa testo dello schermo» spento): non si può controllare l'esclusione. */
    UNKNOWN_APP,
}

/** Ciò che Android ha consegnato alla sessione dell'Assist. */
data class ScreenFacts(
    /** Pacchetto dell'attività in primo piano, da AssistStructure; null se il sistema non l'ha data. */
    val packageName: String?,
    /** La finestra sotto è protetta (FLAG_SECURE, o struttura bloccata). */
    val secure: Boolean = false,
)

object ScreenGate {
    fun decide(facts: ScreenFacts, excluded: List<String>): ScreenAccess = when {
        facts.secure -> ScreenAccess.SECURE_WINDOW
        facts.packageName == null -> ScreenAccess.UNKNOWN_APP
        ExcludedApps.isExcluded(facts.packageName, excluded) -> ScreenAccess.EXCLUDED_APP
        else -> ScreenAccess.ALLOWED
    }
}

/** Un nodo di testo dello schermo, già tolto dalla gerarchia di Android. */
data class ScreenNode(
    val text: String,
    /** Campo password (inputType o autofill hint): non esce mai. */
    val password: Boolean = false,
)

/**
 * Il testo dello schermo per `context.screen_text` (SPEC §1.3): solo i nodi
 * visibili e non password, spazi compressi, righe ripetute tolte, numeri
 * lunghi (carte, IBAN) mascherati, al massimo [maxChars] caratteri tagliati a
 * fine riga.
 */
object ScreenText {
    const val MAX_CHARS = 4_000

    // 12+ cifre, anche a gruppi separati da spazi o trattini: carte di credito, IBAN senza lettere, conti.
    private val longNumber = Regex("""\b\d(?:[ \-]?\d){11,}\b""")
    // IBAN con le lettere del paese (FR76 3000 …)
    private val iban = Regex("""\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){3,8}(?:[ ]?[A-Z0-9]{1,4})?\b""")

    fun build(nodes: List<ScreenNode>, maxChars: Int = MAX_CHARS): String {
        val seen = HashSet<String>()
        val out = StringBuilder()
        for (n in nodes) {
            if (n.password) continue
            val line = mask(n.text.replace(Regex("\\s+"), " ").trim())
            if (line.isEmpty() || !seen.add(line)) continue
            val extra = if (out.isEmpty()) line.length else line.length + 1
            if (out.length + extra > maxChars) {
                if (out.isEmpty()) out.append(line.take(maxChars))
                break
            }
            if (out.isNotEmpty()) out.append('\n')
            out.append(line)
        }
        return out.toString()
    }

    fun mask(s: String): String = s.replace(iban, "[IBAN]").replace(longNumber, "[numero]")
}
