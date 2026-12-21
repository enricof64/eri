# SPDX-License-Identifier: MPL-2.0
"""Invented vocabulary and public statute text for the OCR benchmark generator (SPEC §928.1).

Everything here is invented or public domain: first names and surnames are common words combined
at random, companies are made-up trade names, addresses are made-up. No real document, person or
number of any user is, or may ever be, in this folder (docs/dev/eval.md, same rule).
"""

FIRST = ["Marco", "Giulia", "Luca", "Elena", "Paolo", "Sara", "Andrea", "Carla", "Matteo", "Laura",
         "Davide", "Marta", "Stefano", "Irene", "Fabio", "Silvia", "Nicola", "Valeria", "Simone", "Anna",
         "Claire", "Julien", "Camille", "Hugo", "Manon", "Louis", "Emma", "Antoine"]
LAST = ["Ferrante", "Colombo", "Bellini", "Moretti", "Giordano", "Fontana", "Rinaldi", "Caruso", "Marini",
        "Lombardi", "Gatti", "Serra", "Barbieri", "Orlando", "Villa", "Leone", "Costa", "Mancini",
        "Dupont", "Lefèvre", "Moreau", "Fournier", "Girard", "Rousseau", "Morel", "Garnier"]
BRAND = ["Lumeria", "Tecnovia", "Alveare", "Granito", "Nordica", "Vettore", "Oltremare", "Cordiale",
         "Pianeta", "Solstizio", "Mirabel", "Quadrante", "Altavista", "Fiorente", "Zefiro", "Orizzonte"]
KIND = ["Servizi", "Forniture", "Energia", "Consulenze", "Logistica", "Impianti", "Assicurazioni", "Costruzioni"]
STREET = ["Garibaldi", "Roma", "Verdi", "Mazzini", "Dante", "Cavour", "delle Rose", "dei Mille", "Marconi",
          "Leopardi", "della Pace", "Manzoni", "Gramsci", "Fabbri", "Nuova", "del Sole"]
STREET_FR = ["de la Paix", "des Lilas", "Victor Hugo", "du Moulin", "de la République", "des Écoles",
             "Pasteur", "du Port"]
CITY = [("00100", "Roma"), ("20100", "Milano"), ("10100", "Torino"), ("40100", "Bologna"), ("50100", "Firenze"),
        ("80100", "Napoli"), ("16100", "Genova"), ("35100", "Padova")]
CITY_FR = [("75001", "Paris"), ("69001", "Lyon"), ("13001", "Marseille"), ("31000", "Toulouse"),
           ("44000", "Nantes"), ("35000", "Rennes")]

# ---- Italian filler (contract / letter): templates with {slots}
TOPIC = ["la riservatezza dei dati", "la responsabilità per i danni", "il foro competente", "la cessione del credito",
         "le modalità di consegna", "la sospensione del servizio", "la garanzia sui beni", "le comunicazioni tra le parti",
         "la manutenzione ordinaria", "il trattamento dei dati personali", "la forza maggiore", "il recesso anticipato"]
ROLE = ["Cliente", "Fornitore", "Conduttore", "Locatore", "Committente", "Appaltatore"]
IT_CLAUSE = [
    "La parte {role} dichiara di aver preso visione delle condizioni generali e di accettarle integralmente, ivi comprese le clausole relative a {topic}.",
    "Il corrispettivo pattuito è pari a {amount} EUR, oltre IVA al {pct}%, da versarsi entro il {date} mediante bonifico sul conto {iban}.",
    "In caso di ritardo nel pagamento decorreranno gli interessi di mora nella misura del {pct}% annuo sulle somme dovute, salvo il maggior danno.",
    "Il presente contratto ha durata di {qty} mesi a decorrere dal {date} e si rinnova tacitamente, salvo disdetta da comunicarsi con preavviso di {qty2} giorni.",
    "Per quanto non previsto si applicano le disposizioni del codice civile; per ogni controversia relativa a {topic} sarà competente il foro di {city}.",
    "La penale per l'inadempimento è fissata in {amount} EUR per ciascun giorno di ritardo, fino a un massimo del {pct}% del corrispettivo.",
    "Il {role} si impegna a mantenere riservate le informazioni ricevute e a non divulgarle a terzi senza il consenso scritto dell'altra parte.",
    "La garanzia ha efficacia fino al {date} e copre i vizi occulti denunciati entro {qty} giorni dalla scoperta, con il limite massimo di {amount} EUR.",
    "Le comunicazioni tra le parti avvengono per iscritto all'indirizzo indicato in epigrafe; il codice fiscale del {role} è {cf}.",
    "Il deposito cauzionale di {amount} EUR sarà restituito entro {qty} giorni dalla riconsegna, previa verifica dello stato dei luoghi.",
]
IT_HEAD = ["Oggetto", "Durata", "Corrispettivo", "Pagamento", "Penali", "Recesso", "Riservatezza", "Garanzia", "Foro competente"]
IT_LETTER_OPEN = [
    "con riferimento alla Vostra comunicazione del {date}, protocollo n. {qty}, Vi confermiamo quanto segue.",
    "facciamo seguito al colloquio telefonico del {date} per precisare le condizioni dell'accordo.",
]
IT_LETTER_BODY = [
    "L'importo ancora dovuto ammonta a {amount} EUR e deve essere saldato entro il {date}; trascorso tale termine saremo costretti ad addebitare gli interessi.",
    "Il pagamento potrà essere effettuato sul conto {iban} intestato alla nostra società, indicando nella causale il numero di pratica {code}.",
    "Per l'intestatario, codice fiscale {cf}, risultano {qty} rate scadute per un totale di {amount} EUR, pari al {pct}% del debito iniziale.",
    "Restiamo a disposizione per ogni chiarimento e Vi preghiamo di voler indicare il riferimento {code} in ogni successiva comunicazione.",
    "Vi ricordiamo che il termine per presentare osservazioni scade il {date}; oltre tale data la pratica sarà considerata definita.",
]
IT_NOTE = [
    "Il referto è stato validato dal responsabile del laboratorio; i valori fuori intervallo sono evidenziati e vanno valutati dal medico curante.",
    "Il campione è stato conservato a temperatura controllata e analizzato entro {qty} ore dal prelievo.",
    "Si consiglia di ripetere l'esame dopo {qty} giorni qualora i valori risultino ancora alterati.",
]

# ---- French filler
FR_CLAUSE = [
    "Le présent contrat est conclu pour une durée de {qty} mois à compter du {date}, renouvelable par tacite reconduction sauf dénonciation avec un préavis de {qty2} jours.",
    "Le prix convenu est de {amount} EUR hors taxes, majoré de la TVA au taux de {pct}%, payable avant le {date} par virement sur le compte {iban}.",
    "En cas de retard de paiement, des pénalités au taux de {pct}% par an seront dues de plein droit, sans mise en demeure préalable.",
    "Le {role} s'engage à garder confidentielles les informations reçues et à ne pas les communiquer à des tiers sans l'accord écrit de l'autre partie.",
    "Tout litige relatif à {topic} sera soumis aux tribunaux compétents de {city}; le dépôt de garantie de {amount} EUR sera restitué dans un délai de {qty} jours.",
]
FR_TOPIC = ["la confidentialité des données", "la responsabilité des parties", "la résiliation anticipée", "les modalités de livraison"]
FR_ROLE = ["Client", "Fournisseur", "Locataire", "Bailleur"]
FR_LETTER_OPEN = ["suite à votre courrier du {date}, référence {code}, nous vous confirmons ce qui suit."]
FR_LETTER_BODY = [
    "Le montant restant dû s'élève à {amount} EUR et doit être réglé avant le {date}, faute de quoi des intérêts de retard au taux de {pct}% seront appliqués.",
    "Le règlement peut être effectué sur le compte {iban}, en rappelant le numéro de dossier {code} dans le libellé du virement.",
    "Nous restons à votre disposition pour tout renseignement complémentaire et vous prions d'agréer nos salutations distinguées.",
]

ITEMS_IT = ["Consulenza tecnica", "Canone mensile", "Materiale di consumo", "Trasporto merci", "Manutenzione impianto",
            "Licenza software", "Formazione del personale", "Noleggio attrezzatura", "Assistenza remota", "Spese di istruttoria",
            "Imballaggio", "Verifica periodica", "Montaggio", "Smaltimento rifiuti", "Fornitura energia"]
ITEMS_FR = ["Conseil technique", "Abonnement mensuel", "Matériel consommable", "Transport de marchandises", "Maintenance",
            "Licence logicielle", "Formation du personnel", "Location de matériel", "Assistance à distance", "Frais de dossier"]
LAB = [("Emoglobina", "g/dL", (12.0, 17.5)), ("Glicemia", "mg/dL", (70, 99)), ("Colesterolo totale", "mg/dL", (120, 200)),
       ("Creatinina", "mg/dL", (0.6, 1.2)), ("Sodio", "mmol/L", (135, 145)), ("Potassio", "mmol/L", (3.5, 5.1)),
       ("Ferro", "ug/dL", (60, 170)), ("Ferritina", "ng/mL", (15, 200)), ("TSH", "uIU/mL", (0.4, 4.0)),
       ("Trigliceridi", "mg/dL", (40, 150)), ("Globuli bianchi", "x10^3/uL", (4.0, 10.0)), ("Piastrine", "x10^3/uL", (150, 400)),
       ("Calcio", "mg/dL", (8.5, 10.5)), ("Acido urico", "mg/dL", (2.4, 7.0)), ("Vitamina D", "ng/mL", (30, 100))]
DEPT = ["Acquisti", "Logistica", "Vendite", "Magazzino", "Amministrazione", "Qualità", "Manutenzione", "Ricerca"]
MONTH_NAMES_IT = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre",
                  "ottobre", "novembre", "dicembre"]
MONTH_NAMES_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
                  "novembre", "décembre"]
PRICE_ITEM = ["Vite zincata", "Dado esagonale", "Rondella piana", "Cavo schermato", "Guarnizione", "Connettore",
              "Sensore di livello", "Valvola a sfera", "Raccordo", "Staffa di fissaggio", "Filtro", "Cuscinetto"]
PRICE_SPEC = ["M4", "M6", "M8", "10mm", "25mm", "1/2 pollice", "acciaio", "ottone", "nylon", "inox"]

# ---- public statute text (Italian Constitution, Codice civile; Code civil), public domain
STATUTE = {
    "costituzione": ("Costituzione della Repubblica Italiana", [
        ("Art. 1", "L'Italia è una Repubblica democratica, fondata sul lavoro. La sovranità appartiene al popolo, che la esercita nelle forme e nei limiti della Costituzione."),
        ("Art. 2", "La Repubblica riconosce e garantisce i diritti inviolabili dell'uomo, sia come singolo sia nelle formazioni sociali ove si svolge la sua personalità, e richiede l'adempimento dei doveri inderogabili di solidarietà politica, economica e sociale."),
        ("Art. 3", "Tutti i cittadini hanno pari dignità sociale e sono eguali davanti alla legge, senza distinzione di sesso, di razza, di lingua, di religione, di opinioni politiche, di condizioni personali e sociali. È compito della Repubblica rimuovere gli ostacoli di ordine economico e sociale, che, limitando di fatto la libertà e l'eguaglianza dei cittadini, impediscono il pieno sviluppo della persona umana e l'effettiva partecipazione di tutti i lavoratori all'organizzazione politica, economica e sociale del Paese."),
        ("Art. 4", "La Repubblica riconosce a tutti i cittadini il diritto al lavoro e promuove le condizioni che rendano effettivo questo diritto. Ogni cittadino ha il dovere di svolgere, secondo le proprie possibilità e la propria scelta, un'attività o una funzione che concorra al progresso materiale o spirituale della società."),
    ]),
    "codice-civile": ("Codice civile, libro quarto, titolo II", [
        ("Art. 1321", "Il contratto è l'accordo di due o più parti per costituire, regolare o estinguere tra loro un rapporto giuridico patrimoniale."),
        ("Art. 1322", "Le parti possono liberamente determinare il contenuto del contratto nei limiti imposti dalla legge. Le parti possono anche concludere contratti che non appartengono ai tipi aventi una disciplina particolare, purché siano diretti a realizzare interessi meritevoli di tutela secondo l'ordinamento giuridico."),
        ("Art. 1325", "I requisiti del contratto sono: l'accordo delle parti; la causa; l'oggetto; la forma, quando risulta che è prescritta dalla legge sotto pena di nullità."),
        ("Art. 1372", "Il contratto ha forza di legge tra le parti. Non può essere sciolto che per mutuo consenso o per cause ammesse dalla legge."),
    ]),
    "code-civil": ("Code civil, livre troisième, titre III", [
        ("Article 1101", "Le contrat est un accord de volontés entre deux ou plusieurs personnes destiné à créer, modifier, transmettre ou éteindre des obligations."),
        ("Article 1102", "Chacun est libre de contracter ou de ne pas contracter, de choisir son cocontractant et de déterminer le contenu et la forme du contrat dans les limites fixées par la loi. La liberté contractuelle ne permet pas de déroger aux règles qui intéressent l'ordre public."),
        ("Article 1103", "Les contrats légalement formés tiennent lieu de loi à ceux qui les ont faits."),
        ("Article 1104", "Les contrats doivent être négociés, formés et exécutés de bonne foi. Cette disposition est d'ordre public."),
    ]),
}
