-- =============================================================================
-- Migrazione v10.10: tolte dagli intermedi le colonne di crescita del prezzo (non usate nel calcolo)
--
--   db_intermedi.proiezione_prezzo_p1, db_intermedi.proiezione_prezzo_p2
--
-- Come per i prodotti (v10.8): i ricavi si rivalutano con l'indice dei costi (v10.6).
-- Uso: anteporre  SET search_path TO <schema>;
-- =============================================================================
BEGIN;
ALTER TABLE db_intermedi DROP COLUMN IF EXISTS proiezione_prezzo_p1;
ALTER TABLE db_intermedi DROP COLUMN IF EXISTS proiezione_prezzo_p2;
COMMIT;
