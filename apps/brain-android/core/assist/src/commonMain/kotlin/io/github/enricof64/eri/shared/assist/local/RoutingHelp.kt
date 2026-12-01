// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

/**
 * La guida «Come ragiona ERI» (scheda nel foglio dei profili), costruita
 * dalle STESSE costanti che usa [TierRouter]: le frasi e gli esempi mostrati
 * non possono divergere dal comportamento, e `RoutingHelpTest` fa passare
 * ogni esempio e ogni frase dal router vero.
 *
 * Latenze: obiettivi del SPEC §4.B confermati dalle misure in PROGRESS.md.
 */
object RoutingHelp {

    data class Level(
        val tier: Tier,
        val title: String,
        /** Dove gira e con che modello. */
        val engine: String,
        val latency: String,
        /** Quando ci si arriva. */
        val whenUsed: String,
        /** Frasi d'esempio: `RoutingHelpTest` verifica che finiscano proprio a [tier]. */
        val examples: List<String>,
        /** Gli esempi valgono SENZA server (il livello 1 esiste solo lì): il test li prova offline. */
        val examplesWithoutServer: Boolean = false,
    )

    val levels: List<Level> = listOf(
        Level(
            Tier.RULES, "Telefono, regole", "Nessun modello, nessuna rete", "< 0,1 s",
            "Comandi chiusi del telefono, riconosciuti senza intelligenza artificiale. Vince sempre, anche col server " +
                "raggiungibile, offline e con «Ragiona» acceso.",
            listOf("Metti un timer di 5 minuti", "Svegliami alle 7", "Accendi la torcia"),
        ),
        Level(
            Tier.LOCAL_MODEL, "Modello sul telefono", "Gemma sul telefono (se scaricato), tenuto in memoria", "~1–5 s",
            "Solo quando il server non c'è: sei offline, o la rete c'è ma il server non risponde. " +
                "Oppure sempre, se hai scelto la modalità privata.",
            listOf("Quanto fa 17 per 23?", "Ciao, come stai?", "Manda ad Anna che arrivo"),
            examplesWithoutServer = true,
        ),
        Level(
            Tier.CLOUD, "Server, senza ragionamento", "Server, modello eri-nothink — il default", "1–3 s",
            "Sempre, quando il server risponde: chiacchiere, domande generali, i tuoi dati (memorie, documenti, " +
                "persone, agenda), la casa, il web, le immagini e anche i comandi del telefono detti a parole tue.",
            listOf(
                "Ciao", "Quanto fa 17 per 23?", "Che tempo fa domani?", "Quando scade il mio passaporto?",
                "Accendi le luci del salotto", "Mettimi la suoneria in silenzioso",
            ),
        ),
        Level(
            Tier.CLOUD_THINKING, "Server, con ragionamento", "Server, modello eri-high", "5–30 s",
            "Solo quando lo chiedi tu: una frase qui sotto o il tasto «Ragiona» nella chat.",
            listOf("Pensaci bene: conviene il mutuo fisso o variabile?", "Ragiona sul piano delle vacanze"),
        ),
    )

    /** Funzionano ovunque: voce, pillola dell'Assist, chat, WhatsApp, API `eri`. */
    val phrasesEverywhere: List<String> get() = TierRouter.serverThinkingPhrases

    /** Funzionano solo nella chat scritta dell'app (le riconosce il telefono, non il server). */
    val phrasesChatOnly: List<String> get() = TierRouter.phoneOnlyThinkingPhrases

    /** Cose che non ragionano mai (livello 0): esempi verificati dal test. */
    val neverThinks: List<String> = listOf(
        "Metti un timer di 10 minuti",
        "Svegliami alle 6:30",
        "Spegni la torcia",
        "Lumos",
        "Nox",
        "Alza il volume",
        "Metti in pausa la musica",
        "Attiva non disturbare",
        "Apri Spotify",
    )

    /** Le note per canale e modalità: testo fisso, ma descrive rami di [TierRouter.route] coperti dai test. */
    val notes: List<Pair<String, String>> = listOf(
        "Voce e pillola dell'Assist" to
            "Il telefono intercetta solo i comandi del livello 0; il resto lo decide il server, che riconosce " +
            "solo le frasi «ovunque». Il tasto «Ragiona» della chat qui non vale.",
        "Chat scritta" to
            "Valgono tutte le frasi e il tasto «Ragiona» sopra il campo di testo. In ERI Chat c'è un solo ERI nel menu " +
            "«chi risponde»: il tasto vale per ERI e per qualunque agente, parte spento e resta acceso solo per quella " +
            "conversazione (nella chat dell'Assist resta acceso finché non lo spegni o chiudi l'app). La risposta ragionata è " +
            "firmata «ERI · ragionato» e mentre pensa vedi «ERI ci sta pensando bene…».",
        "Server raggiungibile" to
            "Risponde il server. Il telefono fa da solo solo i comandi del livello 0 (regole, niente modello).",
        "Offline o server che non risponde" to
            "Solo livelli 0 e 1, niente ragionamento. Il telefono risponde da solo a meteo (Open-Meteo diretto se " +
            "c'è internet, altrimenti le ultime previsioni salvate), ora e data, agenda e rubrica del telefono, " +
            "notifiche, batteria e rete, prossima sveglia; e fa timer, sveglie, chiamate, SMS e apre le app. " +
            "Le richieste che servono il server (memorie, documenti, casa, web) vanno in coda e la " +
            "risposta arriva come notifica quando torna la rete.",
        "Modalità privata" to
            "Tutto sul telefono (livello 1) anche online, tranne le regole, le immagini e una richiesta " +
            "esplicita di ragionamento: quella va comunque al cloud.",
        "WhatsApp" to
            "Risponde sempre il server con eri-nothink; ragiona solo con le frasi «ovunque».",
        "API (Open WebUI, altri client)" to
            "Modello «eri» come WhatsApp; modello «eri-high» ragiona sempre.",
    )
}
