-- 0004_brain_insights.sql
--
-- Lo store degli insight del brain (docs/ui-refactor-plan.md §4.3, punto 1).
--
-- Due tabelle, e il rapporto fra le due è l'unica cosa non ovvia qui.
--
-- `brain_insights` è **rigenerabile**: il job notturno la riscrive, e una riga
-- che sparisce vuol dire che la segnalazione non vale più. `id` non è casuale —
-- è sha256(user_id || chiave) calcolato da `brain_core.facts.insights`, dove la
-- chiave deriva dal CONTENUTO nello stesso modo in cui una `fact_key` nomina un
-- fatto a valore singolo. La rigenerazione di domani ricalcola gli stessi id.
--
-- `insight_dismissals` è **permanente**, e per questo NON ha una foreign key
-- verso `brain_insights`. Sembra una svista e non lo è: il momento in cui la
-- riga di dismissal serve davvero è proprio quello in cui l'insight non esiste
-- più — cancellato dal giro notturno di ieri e ricreato con lo stesso id da
-- quello di domani. Con un vincolo referenziale (e a maggior ragione con un
-- ON DELETE CASCADE) l'«Ignora» dell'utente evaporerebbe insieme alla riga, e
-- la segnalazione scartata tornerebbe in home il mattino dopo. È esattamente il
-- guasto che §4.3 chiama «il requisito nascosto e il più insidioso».
--
-- La funzione è spenta di default (BRAIN_INSIGHTS_ENABLED=0): su
-- un'installazione che non la accende queste tabelle restano vuote, e la card in
-- home mostra lo stato vuoto che mostra già oggi.

CREATE TABLE IF NOT EXISTS brain_insights (
    -- Derivato dal contenuto, non generato: vedi sopra. TEXT e non UUID perché
    -- è un digest troncato e non un UUID — dargli il tipo sbagliato avrebbe
    -- solo invitato a generarlo con gen_random_uuid().
    id             TEXT PRIMARY KEY,
    user_id        TEXT NOT NULL,
    type           TEXT NOT NULL,
    -- La chiave in chiaro ("contradiction:salary_net_monthly"). Ridondante
    -- rispetto a `id`, e vale la ridondanza: è ciò che rende ispezionabile a
    -- mano perché due insight sono o non sono lo stesso insight.
    insight_key    TEXT NOT NULL,
    text           TEXT NOT NULL,
    action_kind    TEXT,
    action_payload JSONB NOT NULL DEFAULT '{}',
    -- Le memorie che sostengono la segnalazione. Mai vuoto: un insight senza
    -- prove non è verificabile, quindi non viene nemmeno costruito.
    evidence_ids   TEXT[] NOT NULL DEFAULT '{}',
    generated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    model          TEXT);

-- L'indice che fa la deduplica FRA esecuzioni: il generatore fa un upsert su
-- questa coppia, quindi due giri notturni non possono produrre due righe per la
-- stessa segnalazione nemmeno se il modello la riformula.
CREATE UNIQUE INDEX IF NOT EXISTS brain_insights_user_key
    ON brain_insights (user_id, insight_key);

CREATE INDEX IF NOT EXISTS brain_insights_user_generated
    ON brain_insights (user_id, generated_at DESC);

CREATE TABLE IF NOT EXISTS insight_dismissals (
    insight_id TEXT NOT NULL,
    -- Chi ha scartato, non chi possiede l'insight: su uno scope condiviso
    -- («family») due persone vedono la stessa segnalazione e ognuna decide per
    -- sé. Da qui la chiave primaria composta.
    user_id    TEXT NOT NULL,
    at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    reason     TEXT,
    PRIMARY KEY (insight_id, user_id));
