// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

import io.github.enricof64.eri.shared.assist.vision.LookIntent
import io.github.enricof64.eri.shared.model.Timings

/**
 * I quattro livelli del routing (SPEC §4.B). [level] è il numero che va in `timings.tier`.
 * [label] è il nome mostrato (pillola, guida «Come ragiona ERI», log `BrainRouter`):
 * dice DOVE gira il turno, perché è quello che l'utente vuole sapere.
 */
enum class Tier(val level: Int, val label: String) {
    /** Regole deterministiche sul telefono, niente modello. */
    RULES(0, "telefono (regole)"),
    /** Modello sul telefono (LiteRT-LM, Gemma): solo offline, server che non risponde o modalità privata. */
    LOCAL_MODEL(1, "telefono (modello)"),
    /** Server senza ragionamento (`eri-nothink` in produzione), il default. */
    CLOUD(2, "server"),
    /** Server con ragionamento (`eri-high`). */
    CLOUD_THINKING(3, "server (ragionamento)");

    companion object {
        fun ofLevel(level: Int?): Tier? = entries.firstOrNull { it.level == level }

        /**
         * Il livello di un turno servito dal server: `timings.tier` se il
         * server lo manda, altrimenti dal modello usato (`eri-high` → 3).
         */
        fun ofServer(timings: Timings?): Tier =
            ofLevel(timings?.tier) ?: when {
                // turni girati sul telefono dal trasporto locale di P4b (LocalOfflineBrain)
                timings?.model?.startsWith("locale:regole") == true -> RULES
                timings?.model?.startsWith("locale") == true -> LOCAL_MODEL
                timings?.model?.contains("high") == true -> CLOUD_THINKING
                else -> CLOUD
            }
    }
}

/** Cosa sa il router di questo turno. */
data class RouteInput(
    /** Testo scritto o trascritto. */
    val text: String,
    /** Il server è raggiungibile (rete + niente fallimenti recenti). */
    val online: Boolean,
    /** Il modello locale è scaricato, verificato e caricabile. */
    val localModelReady: Boolean,
    /** L'utente ha acceso «Ragiona» nella chat. */
    val thinkingToggle: Boolean = false,
    /** Modalità privata: tutto sul telefono anche online (SPEC §4.C). */
    val privateMode: Boolean = false,
    /** C'è un'immagine col turno: il modello locale di oggi è solo testo → cloud. */
    val hasImage: Boolean = false,
    /**
     * Perché il server non c'è, quando [online] è falso: [OfflineCause.OFFLINE]
     * (niente rete) o [OfflineCause.SERVER_NOT_RESPONDING] (rete sì, server no).
     * Cambia solo il motivo nei log, non la decisione.
     */
    val offlineCause: OfflineCause = OfflineCause.OFFLINE,
)

/** Perché si è senza server: finisce nel motivo della decisione (log `BrainRouter`). */
enum class OfflineCause(val code: String) {
    OFFLINE("offline"),
    SERVER_NOT_RESPONDING("server_non_risponde"),
    /** La voce gira sul telefono per scelta (modalità privata): il server non si interpella. */
    PRIVATE("privata"),
}

/** La decisione, con il perché (per i log, i test e la pillola). */
data class RouteDecision(
    val tier: Tier,
    /**
     * Codice breve, in italiano come i log: `regola_L0:timer`, `ragionamento_richiesto`,
     * `privata`, `dati_server`, `immagine`, `default_server`, `offline`,
     * `offline:comando_telefono`, `offline:serve_server`, `server_non_risponde:senza_modello`…
     */
    val reason: String,
    /** Livello 0: la regola che ha riconosciuto la frase. */
    val rule: LocalRuleMatch? = null,
    /** Serve il server ma non c'è: la richiesta va in coda e il telefono lo dice. */
    val deferred: Boolean = false,
    val online: Boolean = true,
) {
    /**
     * La riga di log di OGNI decisione (tag `BrainRouter`), per leggere dal
     * telefono perché un turno è finito dove è finito:
     * `livello=L2 server_raggiungibile=sì motivo=default_server`.
     */
    fun logLine(): String =
        "livello=L${tier.level} (${tier.label}) server_raggiungibile=${if (online) "sì" else "no"} motivo=$reason" +
            if (deferred) " in_coda=sì" else ""
}

/**
 * Il router a 4 livelli (SPEC §4.B), lato telefono. Puro e deterministico:
 * niente rete, niente modello, solo il testo e lo stato.
 *
 * La regola (decisa dopo un «Ciao» servito dal modello locale sul
 * telefono in 12 s quando il server rispondeva in 2,8): **server raggiungibile →
 * server**. Il telefono risponde da solo solo con le regole deterministiche
 * (livello 0, niente LLM) o quando il server non c'è.
 *
 * Ordine delle domande:
 * 1. una regola di livello 0 riconosce la frase? → livello 0, SEMPRE, anche
 *    con «Ragiona» acceso o offline: un timer non deve mai arrivare al cloud;
 * 2. server non raggiungibile (offline, o rete sì ma server muto) → prima le
 *    domande informative di [LocalInfoRules] (meteo, ora, agenda, batteria…:
 *    livello 0, anche senza modello), poi livello 1
 *    se il modello c'è (e se serve il server: in coda); senza modello → in coda;
 * 3. «pensaci bene»/«ragiona» o il tasto «Ragiona» → livello 3;
 * 4. modalità privata (scelta esplicita: niente al server) → livello 1;
 * 5. tutto il resto → livello 2, server: chiacchiere, domande generali e anche
 *    i comandi del telefono in forma libera (il server ha gli strumenti del
 *    telefono, e risponde prima del modello locale a freddo).
 *
 * La classificazione «domanda complessa» (2→3) resta al server: il telefono
 * sale a 3 solo se l'utente lo chiede.
 */
object TierRouter {

    /** Tag di logcat delle decisioni: `adb logcat -s BrainRouter`. */
    const val LOG_TAG = "BrainRouter"

    fun route(input: RouteInput): RouteDecision {
        val text = input.text.trim()
        LocalRules.match(text)?.let { return RouteDecision(Tier.RULES, "regola_L0:${it.rule}", rule = it, online = input.online) }

        val n = " " + LocalText.normalize(text) + " "
        // «Guarda lo schermo», «cosa vedi qui?» (P3): servono gli occhi, cioè il cloud con la visione.
        val server = needsServer(n) || input.hasImage || hasProperName(text) || LookIntent.matches(text)
        if (!input.online) {
            val why = input.offlineCause.code
            // Domande a cui il telefono risponde da solo (meteo, ora, agenda, batteria…): livello 0,
            // anche senza modello. Prima finivano in coda con «per questo mi serve il server».
            if (!input.hasImage) {
                LocalInfoRules.match(text)?.let { return RouteDecision(Tier.RULES, "$why:${it.rule}", rule = it, online = false) }
            }
            return when {
                // Senza server un comando del telefono resta fattibile anche con un nome dentro
                // («manda a Bob che arrivo»: la rubrica è sul telefono).
                input.localModelReady && isPhoneCommand(n) && !input.hasImage ->
                    RouteDecision(Tier.LOCAL_MODEL, "$why:comando_telefono", online = false)
                // …e così una domanda sui dati che stanno sul telefono, detta in forma libera
                // («ho qualcosa con Marco giovedì?»): il modello locale ha gli strumenti.
                input.localModelReady && isPhoneData(n) && !input.hasImage ->
                    RouteDecision(Tier.LOCAL_MODEL, "$why:dati_telefono", online = false)
                server -> RouteDecision(Tier.LOCAL_MODEL, "$why:serve_server", deferred = true, online = false)
                input.localModelReady -> RouteDecision(Tier.LOCAL_MODEL, why, online = false)
                else -> RouteDecision(Tier.LOCAL_MODEL, "$why:senza_modello", deferred = true, online = false)
            }
        }
        if (input.thinkingToggle || wantsThinking(n)) return RouteDecision(Tier.CLOUD_THINKING, "ragionamento_richiesto")
        if (input.privateMode && input.localModelReady && !input.hasImage) return RouteDecision(Tier.LOCAL_MODEL, "privata")
        if (input.hasImage) return RouteDecision(Tier.CLOUD, "immagine")
        if (server) return RouteDecision(Tier.CLOUD, "dati_server")
        return RouteDecision(Tier.CLOUD, if (isPhoneCommand(n)) "comando_telefono_al_server" else "default_server")
    }

    /**
     * Le frasi che il SERVER riconosce da solo (`brain-assist/assist/router.py`,
     * `DEEP`): valgono ovunque — voce, pillola, chat, WhatsApp, API `eri`.
     * Copia esatta, in minuscolo e senza accenti: un test Python
     * (`tests/test_routing_help_sync.py`) la confronta con la regex del server.
     */
    val serverThinkingPhrases: List<String> = listOf(
        "pensaci bene", "pensaci", "pensa bene", "ragiona", "rifletti", "ragionaci", "con calma",
        "analizza a fondo",
    )

    /**
     * Le frasi in più che riconosce solo il telefono, quindi solo nei turni che
     * passano dal router dell'app prima del server (la chat scritta).
     */
    val phoneOnlyThinkingPhrases: List<String> = listOf(
        "pensaci su", "ragionando", "passo passo", "analizza bene", "approfondisci",
        "reflechis", "reflechis bien", "prends ton temps",
        "think hard", "think carefully", "think it through", "step by step", "reason about",
    )

    /** Tutte le frasi che fanno salire il telefono al livello 3 (le mostra anche [RoutingHelp]). */
    val thinkingPhrases: List<String> = serverThinkingPhrases + phoneOnlyThinkingPhrases

    private val thinkingPadded = thinkingPhrases.map { " $it " }

    fun wantsThinking(normalizedPadded: String): Boolean = thinkingPadded.any { normalizedPadded.contains(it) }

    /**
     * Parole che chiedono un dato che sta solo sul server: memorie, diario,
     * documenti, persone, casa, web, agenda/task del Brain, meteo, notizie.
     * Prefissi: «ricord» prende ricordi/ricordami/ricordati.
     */
    private val serverStems = listOf(
        // Second Brain
        "ricord", "memori", "diario", "journal", "document", "fattur", "contratt", "bollett", "ricevut", "scontrin",
        "brain", "nota ", "note ", "appunt", "wiki", "task", "attivita", "promemoria", "agenda", "calendario",
        "appuntament", "impegn", "riunion", "compleann", "anniversar", "contatt", "rubrica", "foto ", "photo",
        "souvenir", "rappel", "facture", "rendez vous", "reminder", "remember", "memory", "meeting", "birthday",
        // casa (Home Assistant)
        "luce ", "luci ", "lampad", "termostat", "riscaldament", "condizionator", "tapparell", "allarme di casa",
        // telecamere e allarme di casa (SPEC §187): privacy on/off and «l'allarme è inserito?»
        // live in Home Assistant, never on the phone (the phone alarm is «sveglia», L0)
        "telecamer", "videocamer", "antifurt", "modalita privacy", "allarme e inserit", "allarme inserit",
        "allarme e attiv", "allarme di casa e",
        "lumiere", "chauffage", "volet", "lights", "thermostat", "heating",
        // web, meteo, notizie
        "meteo", "che tempo", "piove", "pioggia", "notizi", "cerca ", "cercami", "google", "internet", "web",
        "weather", "news", "search", "recherche", "actualite", "quel temps",
        // persone e cose «mie»
        " mio ", " mia ", " miei ", " mie ", " nostro ", " nostra ", " nostri ", " my ", " our ", " mon ", " mes ", " notre ",
        " chi e ", " chi era ", " qui est ", " who is ", " quando ho ", " dove ho ", " cosa ho ", " ho fatto ", " ho detto ",
        // posta e messaggi del server
        "email", "mail", "whatsapp",
    )

    fun needsServer(normalizedPadded: String): Boolean = serverStems.any { normalizedPadded.contains(it) }

    /**
     * Un nome proprio a metà frase («manda a Bob…», «quando è il compleanno
     * di Marco»): lo STT del server e la tastiera mettono la maiuscola ai nomi.
     * Le persone stanno nel Second Brain → cloud. Le sigle tutte maiuscole
     * (ERI, SMS, GPS) e la prima parola non contano.
     */
    fun hasProperName(raw: String): Boolean {
        val words = raw.split(' ', '\n', '\t').filter { it.isNotEmpty() }
        for (i in 1 until words.size) {
            val prev = words[i - 1]
            if (prev.endsWith('.') || prev.endsWith('!') || prev.endsWith('?')) continue
            val w = words[i].trimStart('"', '«', '(', '\'')
            if (w.length < 2 || !w[0].isUpperCase()) continue
            if (w.all { !it.isLetter() || it.isUpperCase() }) continue // sigla
            if (w.trimEnd(',', '.', '!', '?', ':', ';', '»', ')').lowercase() in properNameExceptions) continue
            return true
        }
        return false
    }

    // il nome dell'assistente e la parola di attivazione predefinita (VoicePacks.WAKE_WORD):
    // in testa a una frase non sono il nome di un contatto
    private val properNameExceptions = setOf("eri", "jarvis", "ok")

    /** Verbi da comando del telefono che le regole non hanno preso (forme libere, nomi di contatti, orari relativi). */
    private val phoneVerbs = listOf(
        " manda ", " mandami ", " scrivi ", " invia ", " chiama ", " telefona ", " richiama ", " sms ", " messaggio ",
        " timer ", " sveglia ", " svegliami ", " torcia ", " volume ", " non disturbare ", " dnd ", " apri ", " avvia ",
        " naviga ", " portami ", " musica ", " canzone ", " brano ", " pausa ", " suoneria ", " silenzioso ", " vibrazione ",
        " envoie ", " appelle ", " ecris ", " minuteur ", " reveil ", " ouvre ", " send ", " text ", " call ", " alarm ",
        " flashlight ", " open ", " navigate ", " music ",
    )

    fun isPhoneCommand(normalizedPadded: String): Boolean = phoneVerbs.any { normalizedPadded.contains(it) }

    /**
     * Argomenti che il telefono sa leggere da solo (strumenti del Device Agent e
     * di [LocalInfoRules]): senza server non sono «dati del server».
     */
    private val phoneDataStems = listOf(
        "meteo", "che tempo", "piove", "pioggia", "previsioni", "temperatura", "weather", "quel temps",
        "agenda", "calendario", "appuntament", "impegn", "riunion", "evento", "eventi", "meeting", "rendez vous",
        "contatt", "rubrica", "numero di", "compleann", "notific", "batteria", "battery", "sveglia", "che ore", "che giorno",
        " wifi ", "internet", "connession",
    )

    fun isPhoneData(normalizedPadded: String): Boolean = phoneDataStems.any { normalizedPadded.contains(it) }
}
