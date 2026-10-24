-- 0005_agent_owner.sql
--
-- Le memorie degli agenti appartengono alla persona che fa girare gli agenti.
--
-- Una scope agente è una riga di brain_users con kind='agent'. Fin qui non
-- diceva DI CHI fosse: la visibilità passava solo dai grant `reader`, e un
-- grant reader fa leggere — non scrivere (audit 2026-10-11 #11). Così il
-- proprietario stesso dei propri agenti risultava un semplice lettore.
--
-- `owner_id` lo dice esplicitamente. Le regole (brain_core.scopes.ownership):
--   * il proprietario legge e scrive sempre le proprie scope agente;
--   * chiunque altro solo con un grant `reader`, che resta in sola lettura;
--   * un token emesso per un agente è legato a UNA scope agente del suo
--     proprietario (creata al primo uso, `<owner>-agents`), mai 'all'.
--
-- Solo lo schema: QUALE agente appartenga a CHI è un dato dell'installazione
-- e lo assegna scripts/migrate-agent-owner.py (dry-run di default) o la
-- pagina «Accessi alle memorie». Nessun grant viene toccato.
--
-- ON DELETE SET NULL e non CASCADE: cancellare una persona non deve cancellare
-- le scope dei suoi agenti (le memorie restano, l'amministratore le riassegna).
-- Una scope agente senza proprietario la legge solo l'amministratore.

ALTER TABLE brain_users ADD COLUMN IF NOT EXISTS owner_id text;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'brain_users_owner_id_fkey') THEN
        ALTER TABLE brain_users
            ADD CONSTRAINT brain_users_owner_id_fkey
            FOREIGN KEY (owner_id) REFERENCES brain_users (user_id) ON DELETE SET NULL;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS brain_users_owner_idx
    ON brain_users (owner_id) WHERE owner_id IS NOT NULL;
