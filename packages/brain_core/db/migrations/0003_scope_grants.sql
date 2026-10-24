-- 0003_scope_grants.sql
--
-- Separa i due significati che oggi convivono in `brain_user_groups`.
--
-- Oggi quella tabella ha tre righe — (alice,family), (bob,family),
-- (jarvis,family) — e con la stessa riga dice due cose diverse:
--
--   (a) "questo utente è membro dello scope condiviso `family`, quindi le sue
--       ricerche includono anche i dati di family"        -> merge_scopes()
--   (b) "questo agente AI condivide un gruppo con Alice, quindi Alice vede
--       le memorie dell'agente"                           -> il blocco
--       `pgroups = set(...)` dentro verify_mcp_token()
--
-- Il significato (b) è un effetto collaterale del (a): l'unico modo di rendere
-- visibile l'agente `jarvis` a una persona è metterlo in un gruppo con lei, e
-- il gruppo è per forza condiviso da tutti i suoi membri. Da qui il limite che
-- questa migrazione toglie di mezzo: **non si può rendere un agente visibile a
-- una persona sola**, perché iscriverlo a `family` lo rende visibile a
-- chiunque altro sia in `family`.
--
-- `brain_scope_grants` generalizza entrambi in un'unica relazione orientata
-- soggetto -> oggetto, dove `mode` dice *perché* la visibilità esiste:
--
--   mode='member' : `subject` è membro dello scope condiviso `object`.
--                   Sostituisce riga per riga brain_user_groups.
--   mode='reader' : `subject` può leggere i dati di `object`. È così che un
--                   agente AI diventa visibile a UNA persona, senza passare da
--                   un gruppo condiviso.
--
-- La colonna `mode` è testo con un CHECK e non un ENUM: aggiungere un valore a
-- un tipo enum (`ALTER TYPE ... ADD VALUE`) è l'unica DDL che non si può
-- eseguire dentro una transazione, e il runner avvolge ogni file in una
-- transazione sola. Un CHECK si allarga con un normale ALTER TABLE in una
-- migrazione futura ('writer', 'owner', ...).
--
-- QUESTA MIGRAZIONE NON TOCCA `brain_user_groups`. Resta popolata e leggibile:
-- è la rete di sicurezza per il rollback, perché registry() e verify_mcp_token()
-- continuano a leggerla e finché lo fanno cancellarla spegnerebbe la
-- condivisione `family` per tutti. La sua rimozione è una migrazione
-- successiva (0004 o oltre), da scrivere SOLO quando nessun codice la legge
-- più: prima si porta il codice a leggere brain_scope_grants, si rilascia, si
-- verifica in esercizio, e solo dopo si fa il DROP.


-- ---------------------------------------------------------------------------
-- La tabella
-- ---------------------------------------------------------------------------
--
-- Scelte, e perché:
--
-- * PRIMARY KEY (subject, object, mode) — la chiave include `mode` perché la
--   stessa coppia può legittimamente esistere in due modi diversi e non sono
--   ridondanti: `alice -> family (member)` significa "alice è dentro family",
--   `alice -> family (reader)` significherebbe "alice legge family pur non
--   essendone membro". Se il mode restasse fuori dalla chiave, concedere il
--   secondo cancellerebbe il primo. La PK dà anche l'indice su `subject`, che è
--   il verso in cui l'espansione degli scope interroga la tabella (dato un
--   utente, cosa vede).
--
-- * FOREIGN KEY su `subject` e `object` verso brain_users(user_id), entrambe
--   ON DELETE CASCADE — sono le stesse identiche di brain_user_groups, e la
--   ragione è la stessa: un grant verso un utente cancellato è un permesso
--   verso il nulla, e nel caso peggiore un permesso che si riattiva se qualcuno
--   ricrea più tardi un utente con lo stesso user_id (gli user_id sono stringhe
--   scelte a mano, il riuso è plausibile). CASCADE e non RESTRICT perché
--   cancellare un utente deve restare un'operazione che riesce.
--
-- * `granted_by` NON ha una foreign key, deliberatamente. Non è un utente: è la
--   provenienza del grant, e deve poter dire anche "l'ha creato la migrazione
--   0003" o "l'ha creato un job automatico" — valori che non esistono in
--   brain_users. Serve a rispondere a "chi ha dato questo permesso?" durante un
--   audit; è una nota, non una relazione, e non deve poter far fallire un
--   INSERT né sparire in cascata quando l'amministratore che l'ha concesso
--   viene cancellato (proprio allora servirebbe di più).
--
-- * CHECK (subject <> object) — un grant verso sé stessi. Vietato: è sempre
--   ridondante, perché merge_scopes() antepone già l'utente stesso alla lista e
--   nessun controllo di visibilità consulta la tabella per decidere se uno vede
--   i propri dati. Ammetterlo significherebbe solo avere righe inerti che un
--   giorno qualcuno interpreterà come significative, e — se l'espansione
--   diventasse ricorsiva — un cappio da riconoscere a mano. Nota che il blocco
--   in verify_mcp_token() ha già questa regola in forma implicita: la
--   condizione `a not in allowed` scarta l'agente quando è lui stesso il
--   soggetto dello scope.
--
-- * Cicli fra utenti diversi (A->B e B->A, o più lunghi): NON vietati, per
--   scelta. Un ciclo qui è legittimo e sarà comune — "alice legge bob" e
--   "bob legge alice" è esattamente la condivisione reciproca che si vuole
--   poter esprimere, e sui 'member' un ciclo è innocuo. Vietarli richiederebbe
--   un trigger con una CTE ricorsiva a ogni INSERT: costo su ogni scrittura per
--   proteggere da un problema che al momento non esiste, dato che l'espansione
--   degli scope è a UN SOLO livello (merge_scopes non ricorre, e nemmeno il
--   blocco degli agenti). Il vincolo vero è quindi sul codice, non sui dati:
--   **chi in futuro rendesse transitiva la risoluzione dei grant deve limitare
--   la profondità e tenere un insieme di nodi già visitati**, altrimenti il
--   primo ciclo diventa un loop infinito. Questo commento è quel promemoria.

CREATE TABLE IF NOT EXISTS brain_scope_grants (
    subject    text NOT NULL,
    object     text NOT NULL,
    mode       text NOT NULL,
    granted_by text,
    created_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT brain_scope_grants_pkey PRIMARY KEY (subject, object, mode),
    CONSTRAINT brain_scope_grants_mode_chk
        CHECK (mode IN ('member', 'reader')),
    CONSTRAINT brain_scope_grants_no_self_chk
        CHECK (subject <> object),
    CONSTRAINT brain_scope_grants_subject_fkey
        FOREIGN KEY (subject) REFERENCES brain_users (user_id) ON DELETE CASCADE,
    CONSTRAINT brain_scope_grants_object_fkey
        FOREIGN KEY (object) REFERENCES brain_users (user_id) ON DELETE CASCADE
);

-- Verso inverso: "chi può leggere i dati di X?". Serve alla UI di
-- amministrazione (la scheda di un utente elenca chi lo vede) e al futuro
-- controllo di revoca. La PK non copre questo verso perché `object` non è il
-- suo prefisso. `mode` in coda rende l'indice utile anche filtrando per modo.
CREATE INDEX IF NOT EXISTS brain_scope_grants_object_idx
    ON brain_scope_grants (object, mode);


-- ---------------------------------------------------------------------------
-- 1) Travaso: brain_user_groups -> mode='member'
-- ---------------------------------------------------------------------------
--
-- Copia uno-a-uno. Il filtro `user_id <> shared_id` c'è solo per non far
-- fallire il CHECK di non-auto-grant su un'ipotetica riga degenere: oggi non ce
-- ne sono, ma la tabella di partenza non lo vieta e una migrazione non deve
-- poter esplodere per un dato che non controlla.
-- ON CONFLICT DO NOTHING: la migrazione resta ri-eseguibile a vuoto.

INSERT INTO brain_scope_grants (subject, object, mode, granted_by)
SELECT g.user_id, g.shared_id, 'member', 'migration:0003_scope_grants'
  FROM brain_user_groups g
 WHERE g.user_id <> g.shared_id
    ON CONFLICT DO NOTHING;


-- ---------------------------------------------------------------------------
-- 2) Derivazione: la visibilità implicita degli agenti -> mode='reader'
-- ---------------------------------------------------------------------------
--
-- Questa query riproduce ALLA LETTERA il blocco di verify_mcp_token():
--
--     pgroups = set(reg["groups"].get(part, []))
--     for a, d in reg["users"].items():
--         if (d["kind"] == "agent" and d["active"] and a not in allowed
--                 and set(reg["groups"].get(a, [])) & pgroups):
--             allowed.append(a)
--
-- tradotto condizione per condizione:
--
--   `pgroups` non vuoto            -> il JOIN su brain_user_groups p; un utente
--                                     senza gruppi non genera nessuna riga.
--                                     Per questo `family`, che non è membro di
--                                     niente, NON riceve nessun grant reader:
--                                     oggi un token con scope `family` non vede
--                                     jarvis, e dopo il travaso nemmeno.
--   `set(groups[a]) & pgroups`     -> ag.shared_id = p.shared_id.
--   `kind='agent' AND active`      -> il JOIN su brain_users a.
--   `a not in allowed`             -> le due condizioni finali. `allowed` a quel
--                                     punto contiene `part` e i suoi scope
--                                     condivisi attivi: quindi si esclude
--                                     l'agente quando è lui stesso il soggetto
--                                     (a.user_id <> p.user_id, che è anche il
--                                     CHECK della tabella) e quando l'agente è
--                                     già uno scope condiviso del soggetto (il
--                                     NOT EXISTS). Il NOT EXISTS non filtra il
--                                     "solo se attivo" dell'originale perché
--                                     l'agente qui è già attivo per costruzione,
--                                     quindi le due formulazioni coincidono.
--
-- Si noti che `part`/`p.user_id` non è filtrato per `active` né per `kind`:
-- nemmeno l'originale lo fa, e aggiungere il filtro cambierebbe il
-- comportamento del primo giorno. È una derivazione, non una pulizia.
--
-- Sui dati odierni (alice, bob, jarvis tutti in family; jarvis unico
-- kind='agent') questo produce esattamente due righe:
--     alice -> jarvis (reader)
--     bob -> jarvis (reader)
-- e nessun'altra: jarvis->jarvis è escluso come auto-grant, family->jarvis non
-- nasce perché family non appartiene a nessun gruppo. Che è, riga per riga, la
-- visibilità implicita di oggi.

INSERT INTO brain_scope_grants (subject, object, mode, granted_by)
SELECT DISTINCT p.user_id, a.user_id, 'reader', 'migration:0003_scope_grants'
  FROM brain_user_groups p
  JOIN brain_user_groups ag
    ON ag.shared_id = p.shared_id
  JOIN brain_users a
    ON a.user_id = ag.user_id
   AND a.kind = 'agent'
   AND a.active
 WHERE a.user_id <> p.user_id
   AND NOT EXISTS (
           SELECT 1
             FROM brain_user_groups x
            WHERE x.user_id = p.user_id
              AND x.shared_id = a.user_id
       )
    ON CONFLICT DO NOTHING;
