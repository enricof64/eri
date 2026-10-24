-- 0001_baseline.sql
--
-- Baseline dello schema Second Brain: fotografia ESATTA di ciò che gira oggi in
-- produzione (postgresql16-mem0, database `mem0`), ricavata dal database vivo e
-- incrociata con le funzioni `_ensure_*` di mem0-api/server.py e con
-- `_ensure_schema()` di jarvis-rag-api/server.py.
--
-- REGOLA D'ORO DI QUESTO FILE: su un database già popolato non deve cambiare
-- NULLA. Per questo ogni istruzione è idempotente (IF NOT EXISTS ovunque) e i
-- vincoli PRIMARY KEY / UNIQUE / FOREIGN KEY sono dibobti *inline* dentro la
-- CREATE TABLE: se la tabella esiste già la CREATE viene saltata in blocco e
-- nessun vincolo viene toccato.
--
-- Le colonne aggiunte nel tempo dalle vecchie `_ensure_*` compaiono due volte:
-- inline nella CREATE TABLE (per le installazioni nuove) e come
-- `ADD COLUMN IF NOT EXISTS` in fondo (per le installazioni che risalgono a
-- prima di quella colonna). Entrambe le forme sono no-op su un DB aggiornato.
--
-- Tabelle coperte (18): brain_service_config, brain_user_groups,
-- brain_user_services, brain_users, distill_candidates, doc_graph_cache,
-- graph_alias, graph_node_seen, ingest_jobs, ingest_source_status,
-- ingest_tombstones, jarvis_rag, mcp_tokens, mem0_memories, mem0migrations,
-- mem_graph_cache, projects, siyuan_notebook_owners.


-- ---------------------------------------------------------------------------
-- Estensioni
-- ---------------------------------------------------------------------------

-- pgvector: serve per il tipo vector(1024) usato da jarvis_rag e mem0_memories.
CREATE EXTENSION IF NOT EXISTS vector;


-- ---------------------------------------------------------------------------
-- Identità e configurazione (mem0-api: _ensure_users_tables)
-- ---------------------------------------------------------------------------

-- Anagrafica degli utenti del brain. `user_id` è sempre minuscolo per
-- convenzione (alice, bob, family). `kind` distingue le persone dagli
-- pseudo-utenti condivisi.
CREATE TABLE IF NOT EXISTS brain_users (
    user_id        text NOT NULL,
    display_name   text NOT NULL,
    kind           text NOT NULL DEFAULT 'human',
    emails         text[] NOT NULL DEFAULT '{}'::text[],
    is_primary     boolean NOT NULL DEFAULT false,
    persona_prompt text,
    active         boolean NOT NULL DEFAULT true,
    created_at     timestamp with time zone DEFAULT now(),
    is_admin       boolean NOT NULL DEFAULT false,
    CONSTRAINT brain_users_pkey PRIMARY KEY (user_id)
);

-- Quali scope condivisi vede un utente: (alice -> family) significa che le
-- ricerche di alice includono anche le memorie di family.
CREATE TABLE IF NOT EXISTS brain_user_groups (
    user_id   text NOT NULL,
    shared_id text NOT NULL,
    CONSTRAINT brain_user_groups_pkey PRIMARY KEY (user_id, shared_id),
    CONSTRAINT brain_user_groups_user_id_fkey
        FOREIGN KEY (user_id) REFERENCES brain_users (user_id) ON DELETE CASCADE,
    CONSTRAINT brain_user_groups_shared_id_fkey
        FOREIGN KEY (shared_id) REFERENCES brain_users (user_id) ON DELETE CASCADE
);

-- Configurazione per-utente di un servizio esterno (credenziali, filtri, ...).
CREATE TABLE IF NOT EXISTS brain_user_services (
    user_id text NOT NULL,
    service text NOT NULL,
    config  jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT brain_user_services_pkey PRIMARY KEY (user_id, service),
    CONSTRAINT brain_user_services_user_id_fkey
        FOREIGN KEY (user_id) REFERENCES brain_users (user_id) ON DELETE CASCADE
);

-- Configurazione globale (non per-utente) di un servizio esterno.
CREATE TABLE IF NOT EXISTS brain_service_config (
    service    text NOT NULL,
    config     jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT brain_service_config_pkey PRIMARY KEY (service)
);

-- Mappa notebook SiYuan -> proprietario, più il flag che decide se il
-- contenuto va distillato in memorie.
CREATE TABLE IF NOT EXISTS siyuan_notebook_owners (
    notebook_id        text NOT NULL,
    owner_id           text NOT NULL,
    distill_to_memory  boolean NOT NULL DEFAULT false,
    updated_at         timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT siyuan_notebook_owners_pkey PRIMARY KEY (notebook_id),
    CONSTRAINT siyuan_notebook_owners_owner_id_fkey
        FOREIGN KEY (owner_id) REFERENCES brain_users (user_id)
);


-- ---------------------------------------------------------------------------
-- Token MCP (mem0-api: _ensure_mcp_tokens_table)
-- ---------------------------------------------------------------------------

-- Bearer token per i due MCP server. Si salva solo l'hash; `token_prefix`
-- serve a riconoscere il token nella UI senza poterlo ricostruire.
CREATE TABLE IF NOT EXISTS mcp_tokens (
    -- serial e non identity: in produzione la colonna ha il default
    -- nextval('mcp_tokens_id_seq'), il baseline deve riprodurlo identico.
    id           serial,
    name         text NOT NULL,
    token_hash   text NOT NULL,
    token_prefix text NOT NULL,
    created_at   timestamp with time zone NOT NULL DEFAULT now(),
    last_used_at timestamp with time zone,
    user_scope   text NOT NULL DEFAULT 'all',
    expires_at   timestamp with time zone,
    created_by   text NOT NULL DEFAULT '',
    CONSTRAINT mcp_tokens_pkey PRIMARY KEY (id),
    CONSTRAINT mcp_tokens_name_key UNIQUE (name),
    CONSTRAINT mcp_tokens_token_hash_key UNIQUE (token_hash)
);


-- ---------------------------------------------------------------------------
-- Progetti (mem0-api: _ensure_projects_table)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS projects (
    slug          text NOT NULL,
    name          text NOT NULL,
    description   text,
    forgejo_url   text,
    github_url    text,
    language      text,
    status        text NOT NULL DEFAULT 'active',
    created_at    timestamp with time zone NOT NULL DEFAULT now(),
    updated_at    timestamp with time zone NOT NULL DEFAULT now(),
    siyuan_doc_id text,
    CONSTRAINT projects_pkey PRIMARY KEY (slug)
);


-- ---------------------------------------------------------------------------
-- Cache del grafo semantico (mem0-api: _ensure_graph_cache, _ensure_graph_alias)
-- ---------------------------------------------------------------------------

-- Entità e relazioni estratte da una memoria, indicizzate per content_hash:
-- se il testo non cambia non si richiama l'LLM.
CREATE TABLE IF NOT EXISTS mem_graph_cache (
    memory_id    text NOT NULL,
    user_id      text,
    content_hash text,
    entities     jsonb,
    relations    jsonb,
    updated_at   timestamp with time zone DEFAULT now(),
    CONSTRAINT mem_graph_cache_pkey PRIMARY KEY (memory_id)
);

-- Stessa cosa per i documenti RAG.
CREATE TABLE IF NOT EXISTS doc_graph_cache (
    doc_id       text NOT NULL,
    user_id      text,
    title        text,
    hpath        text,
    content_hash text,
    entities     jsonb,
    relations    jsonb,
    updated_at   timestamp with time zone DEFAULT now(),
    CONSTRAINT doc_graph_cache_pkey PRIMARY KEY (doc_id)
);

-- Primo/ultimo avvistamento di un nodo del grafo: serve a distinguere le
-- entità nuove da quelle storiche.
CREATE TABLE IF NOT EXISTS graph_node_seen (
    name       text NOT NULL,
    user_id    text,
    first_seen timestamp with time zone DEFAULT now(),
    last_seen  timestamp with time zone DEFAULT now(),
    CONSTRAINT graph_node_seen_pkey PRIMARY KEY (name)
);

-- Normalizzazione dei nomi: "Anna B." -> "Anna Bianchi".
CREATE TABLE IF NOT EXISTS graph_alias (
    alias      text NOT NULL,
    canonical  text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    CONSTRAINT graph_alias_pkey PRIMARY KEY (alias)
);


-- ---------------------------------------------------------------------------
-- RAG documentale (jarvis-rag-api: _ensure_schema)
-- ---------------------------------------------------------------------------

-- Un record per chunk (~800 caratteri). Tutti i metadati vivono dentro
-- `payload` jsonb; gli indici sotto sono quindi indici su espressione.
CREATE TABLE IF NOT EXISTS jarvis_rag (
    id         uuid NOT NULL DEFAULT gen_random_uuid(),
    embedding  vector(1024),
    payload    jsonb,
    created_at timestamp with time zone DEFAULT now(),
    CONSTRAINT jarvis_rag_pkey PRIMARY KEY (id)
);

-- Ricerca vettoriale (coseno) sui chunk.
CREATE INDEX IF NOT EXISTS jarvis_rag_hnsw
    ON jarvis_rag USING hnsw (embedding vector_cosine_ops);

CREATE INDEX IF NOT EXISTS jarvis_rag_user_idx
    ON jarvis_rag ((payload->>'user_id'));

CREATE INDEX IF NOT EXISTS jarvis_rag_doc_idx
    ON jarvis_rag ((payload->>'doc_id'));

CREATE INDEX IF NOT EXISTS jarvis_rag_source_idx
    ON jarvis_rag ((payload->>'source'));

-- Metà lessicale della ricerca ibrida (fusa con la vettoriale via RRF).
-- Due configurazioni: 'simple' per i nomi propri, 'italian' per lo stemming.
CREATE INDEX IF NOT EXISTS jarvis_rag_fts
    ON jarvis_rag USING gin (to_tsvector('simple', payload->>'text'));

CREATE INDEX IF NOT EXISTS jarvis_rag_fts_it
    ON jarvis_rag USING gin (to_tsvector('italian', payload->>'text'));

-- Deduplica: un chunk è identificato da (utente, sorgente, documento, indice).
CREATE UNIQUE INDEX IF NOT EXISTS jarvis_rag_user_source_doc_chunk_uq
    ON jarvis_rag (
        (payload->>'user_id'),
        (payload->>'source'),
        (payload->>'doc_id'),
        (payload->>'chunk_index')
    );


-- ---------------------------------------------------------------------------
-- Coda di ingest (jarvis-rag-api: _ensure_schema)
-- ---------------------------------------------------------------------------

-- Coda di lavoro dell'ingest. `job_key` è la chiave di deduplica,
-- `lease_until` implementa il lease sul worker che ha preso il job.
CREATE TABLE IF NOT EXISTS ingest_jobs (
    id           uuid NOT NULL DEFAULT gen_random_uuid(),
    job_key      text NOT NULL,
    kind         text NOT NULL,
    payload      jsonb NOT NULL,
    status       text NOT NULL DEFAULT 'queued',
    attempts     integer NOT NULL DEFAULT 0,
    run_after    timestamp with time zone NOT NULL DEFAULT now(),
    lease_until  timestamp with time zone,
    last_error   text,
    created_at   timestamp with time zone NOT NULL DEFAULT now(),
    updated_at   timestamp with time zone NOT NULL DEFAULT now(),
    completed_at timestamp with time zone,
    logical_key  text,
    priority     integer NOT NULL DEFAULT 100,
    CONSTRAINT ingest_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT ingest_jobs_job_key_key UNIQUE (job_key)
);

-- Indice parziale: il worker interroga solo i job ancora vivi, quindi
-- l'indice non porta il peso dello storico completato.
CREATE INDEX IF NOT EXISTS ingest_jobs_ready_idx
    ON ingest_jobs (status, run_after)
    WHERE status IN ('queued', 'running');

-- Documenti cancellati a monte: evita che l'ingest successivo li reinserisca.
CREATE TABLE IF NOT EXISTS ingest_tombstones (
    user_id    text NOT NULL,
    source     text NOT NULL,
    doc_id     text NOT NULL,
    reason     text NOT NULL DEFAULT 'stale',
    deleted_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ingest_tombstones_pkey PRIMARY KEY (user_id, source, doc_id)
);

-- Ultimo esito per sorgente (paperless, nextcloud, siyuan, ...), letto dal
-- tab Sistema della dashboard.
CREATE TABLE IF NOT EXISTS ingest_source_status (
    source     text NOT NULL,
    status     text NOT NULL,
    details    jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamp with time zone NOT NULL DEFAULT now(),
    CONSTRAINT ingest_source_status_pkey PRIMARY KEY (source)
);


-- ---------------------------------------------------------------------------
-- Distillazione documento -> memoria (jarvis-rag-api: _ensure_schema)
-- ---------------------------------------------------------------------------

-- Coda dei documenti candidati a diventare memorie durevoli.
-- `logical_key` raggruppa le versioni successive dello stesso documento.
CREATE TABLE IF NOT EXISTS distill_candidates (
    id            uuid NOT NULL DEFAULT gen_random_uuid(),
    candidate_key text NOT NULL,
    logical_key   text NOT NULL,
    user_id       text NOT NULL,
    source        text NOT NULL,
    doc_id        text NOT NULL,
    title         text NOT NULL,
    content_hash  text NOT NULL,
    source_date   text NOT NULL DEFAULT '',
    status        text NOT NULL DEFAULT 'queued',
    attempts      integer NOT NULL DEFAULT 0,
    lease_until   timestamp with time zone,
    last_error    text,
    created_at    timestamp with time zone NOT NULL DEFAULT now(),
    updated_at    timestamp with time zone NOT NULL DEFAULT now(),
    completed_at  timestamp with time zone,
    CONSTRAINT distill_candidates_pkey PRIMARY KEY (id),
    CONSTRAINT distill_candidates_candidate_key_key UNIQUE (candidate_key)
);

CREATE INDEX IF NOT EXISTS distill_candidates_ready_idx
    ON distill_candidates (status, created_at)
    WHERE status IN ('queued', 'running');


-- ---------------------------------------------------------------------------
-- Store vettoriale di mem0
-- ---------------------------------------------------------------------------
--
-- ATTENZIONE: `mem0_memories` e `mem0migrations` sono create a runtime dalla
-- libreria mem0 (provider pgvector, collection_name=mem0_memories). Le
-- ripetiamo qui per due motivi: (a) su un'installazione nuova la migrazione
-- deve produrre uno schema completo senza dover far partire prima mem0;
-- (b) gli indici sotto NON sono creati da mem0 ma sono stati aggiunti a mano
-- in produzione, e senza di essi la ricerca ibrida fa seq scan.
-- Le definizioni sono allineate a quelle emesse da mem0; se una futura
-- versione della libreria le cambia, la divergenza va gestita con una nuova
-- migrazione, non modificando questo file.

CREATE TABLE IF NOT EXISTS mem0_memories (
    id      uuid NOT NULL,
    vector  vector(1024),
    payload jsonb,
    CONSTRAINT mem0_memories_pkey PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS mem0_memories_hnsw_idx
    ON mem0_memories USING hnsw (vector vector_cosine_ops);

CREATE INDEX IF NOT EXISTS mem0_memories_user_idx
    ON mem0_memories ((payload->>'user_id'));

CREATE INDEX IF NOT EXISTS mem0_memories_type_idx
    ON mem0_memories ((payload->>'type'));

CREATE INDEX IF NOT EXISTS mem0_memories_project_idx
    ON mem0_memories ((payload->>'project'));

-- Ricerca lessicale sulle memorie: si indicizza il testo già lemmatizzato,
-- perciò la configurazione è 'simple' (lo stemming è già stato applicato).
CREATE INDEX IF NOT EXISTS mem0_memories_text_lemmatized_idx
    ON mem0_memories USING gin (to_tsvector('simple', payload->>'text_lemmatized'));

-- Collection secondaria di mem0 (storico delle migrazioni interne alla
-- libreria: nulla a che vedere con schema_migrations di questo runner).
CREATE TABLE IF NOT EXISTS mem0migrations (
    id      uuid NOT NULL,
    vector  vector(1024),
    payload jsonb,
    CONSTRAINT mem0migrations_pkey PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS mem0migrations_hnsw_idx
    ON mem0migrations USING hnsw (vector vector_cosine_ops);

CREATE INDEX IF NOT EXISTS mem0migrations_text_lemmatized_idx
    ON mem0migrations USING gin (to_tsvector('simple', payload->>'text_lemmatized'));


-- ---------------------------------------------------------------------------
-- Colonne aggiunte dopo la prima versione delle tabelle
-- ---------------------------------------------------------------------------
--
-- Su un DB creato dalle CREATE TABLE qui sopra queste righe sono no-op.
-- Servono a chi ha un'installazione anteriore all'introduzione della colonna:
-- riproducono esattamente gli ALTER che le vecchie `_ensure_*` eseguivano a
-- ogni avvio.

ALTER TABLE brain_users
    ADD COLUMN IF NOT EXISTS is_admin boolean NOT NULL DEFAULT false;

ALTER TABLE mcp_tokens
    ADD COLUMN IF NOT EXISTS user_scope text NOT NULL DEFAULT 'all';
ALTER TABLE mcp_tokens
    ADD COLUMN IF NOT EXISTS expires_at timestamp with time zone;
ALTER TABLE mcp_tokens
    ADD COLUMN IF NOT EXISTS created_by text NOT NULL DEFAULT '';

ALTER TABLE projects
    ADD COLUMN IF NOT EXISTS siyuan_doc_id text;

ALTER TABLE ingest_jobs
    ADD COLUMN IF NOT EXISTS logical_key text;
ALTER TABLE ingest_jobs
    ADD COLUMN IF NOT EXISTS priority integer NOT NULL DEFAULT 100;
