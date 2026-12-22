"""CRUD generico per le tabelle, basato sulla configurazione TABLES.
Ogni tabella ha una chiave primaria (singola o composita) usata per
identificare la riga da aggiornare/cancellare nelle route REST."""
from typing import Any
from sqlalchemy import text
from db import ENGINE, SCHEMA

TABLES: dict[str, dict[str, Any]] = {
    "db_impianti": {
        "pk": ["id_imp"],
        "columns": ["id_imp", "nome", "tipologia", "sotto_tecnologia", "potenza_mw",
                    "anno_installazione", "anno_dismissione", "regione", "provincia", "lat", "lon",
                    "fonte_coordinate", "fonte_anno"],
        "order": "tipologia, nome",
    },
    "db_prodotti": {
        "pk": ["prodotto"],
        "columns": ["prodotto", "nome", "categoria", "formula_chimica", "peso_molare", "elemento_confronto",
                    "parametro_equivalenza", "prezzo_attuale_eur_kg"],
    },
    "db_prodotti_storico": {
        "pk": ["prodotto", "anno"],
        "columns": ["prodotto", "anno", "prezzo_usd_t", "produzione_eu_kt", "consumo_mondiale_mt", "fonte"],
        "order": "prodotto, anno",
    },
    "db_materiali": {
        "pk": ["material_id", "elemento"],
        "columns": ["material_id", "material", "elemento", "frazione_pct"],
        "order": "material_id, frazione_pct DESC NULLS LAST",
    },
    "db_macro": {
        "pk": ["id"],
        "columns": ["id", "impianto", "id_macro", "tipologia", "sotto_tecnologia", "macro_componente",
                    "assieme_dettaglio", "material", "material_id", "massa_kg"],
    },
    "db_scarti": {
        "pk": ["scarto"],
        "columns": ["scarto", "descrizione", "costo_smaltimento_eur_ton"],
    },
    # v10: una riga per processo (testata) + N trasformazioni (ON DELETE CASCADE)
    "db_processi": {
        "pk": ["id_processo"],
        "columns": ["id_processo", "tipologia", "sotto_tecnologia", "macro_componente", "tecnica",
                    "capex_eur_ton", "opex_eur_ton", "descrizione_fasi",
                    "taglia_riferimento_t_anno", "esponente_scala", "vita_utile_anni",
                    "tasso_sconto", "taglia_minima_t_anno", "gate_fee_eur_ton",
                    "gate_fee_eur_ton_min", "gate_fee_eur_ton_max"],
        "order": "tipologia, macro_componente, id_processo",
        "detail": "db_processi_trasformazioni",
    },
    "db_processi_trasformazioni": {
        "pk": ["id"],
        "fk": "id_processo",
        "columns": ["id", "id_processo", "material_id", "assieme_dettaglio", "tipo_output", "prodotto",
                    "intermedio_output", "scarto", "recupero_pct_min", "recupero_pct", "recupero_pct_max", "reagente",
                    "opex_spec"],
        "order": "id_processo, id",
    },
    "db_reagenti": {
        "pk": ["reagente"],
        "columns": ["reagente", "nome", "formula_chimica", "peso_molare", "sale_residuo", "reagente_sale",
                    "scarto_residuo", "descrizione"],
        # prima i reagenti senza reagente_sale (es. H2SO4), referenziati dagli altri
        "order": "reagente_sale NULLS FIRST, reagente",
    },
    "db_indici_rivalutazione": {
        "pk": ["id_indice"],
        "columns": ["id_indice", "nome", "tasso_annuo"],
    },
    "db_intermedi": {
        "pk": ["intermedio"],
        "columns": ["intermedio", "nome", "prezzo_attuale_eur_kg"],
    },
    "db_sottoprocessi": {
        "pk": ["id_sottoprocesso"],
        "columns": ["id_sottoprocesso", "intermedio", "tecnica", "capex_eur_ton", "opex_eur_ton", "descrizione_fasi",
                    "taglia_riferimento_t_anno", "esponente_scala", "vita_utile_anni",
                    "tasso_sconto", "taglia_minima_t_anno"],
        "order": "intermedio, id_sottoprocesso",
        "detail": "db_sottoprocessi_trasformazioni",
    },
    "db_sottoprocessi_trasformazioni": {
        "pk": ["id"],
        "fk": "id_sottoprocesso",
        "columns": ["id", "id_sottoprocesso", "tipo_output", "prodotto", "intermedio_output", "scarto",
                    "recupero_pct_min", "recupero_pct", "recupero_pct_max", "reagente"],
        "order": "id_sottoprocesso, id",
    },
}


ALIAS_COLONNE = {"material": "material_id", "Material_ID": "material_id", "Material": "material"}


def normalizza_scarto(data: dict) -> dict:
    """Uno scarto citato in un processo viene agganciato (maiuscole/minuscole
    indifferenti) a quello esistente in db_scarti, oppure creato con costo 0."""
    nome = (data.get("scarto") or "").strip()
    if not nome:
        return data
    with ENGINE.begin() as conn:
        conn.exec_driver_sql(f"SET search_path TO {SCHEMA}")
        row = conn.execute(text(f"SELECT scarto FROM {SCHEMA}.db_scarti WHERE lower(scarto)=lower(:s)"), {"s": nome}).first()
        if row:
            nome = row[0]
        else:
            nome = nome[0].upper() + nome[1:]
            conn.execute(text(f"INSERT INTO {SCHEMA}.db_scarti (scarto, costo_smaltimento_eur_ton) VALUES (:s, 0)"),
                         {"s": nome})
    return {**data, "scarto": nome}


def list_rows(table: str, order_by: str | None = None, filtro: dict | None = None) -> list[dict]:
    """filtro: {colonna: valore} (es. le trasformazioni di un processo: {"id_processo": "P_X"})."""
    cfg = TABLES[table]
    order = order_by or cfg.get("order") or cfg["pk"][0]
    filtro = {k: v for k, v in (filtro or {}).items() if k in cfg["columns"]}
    where = (" WHERE " + " AND ".join(f"{k} = :{k}" for k in filtro)) if filtro else ""
    with ENGINE.connect() as conn:
        conn.exec_driver_sql(f"SET search_path TO {SCHEMA}")
        rows = conn.execute(text(f"SELECT {','.join(cfg['columns'])} FROM {SCHEMA}.{table}{where} ORDER BY {order}"),
                            filtro)
        return [dict(r._mapping) for r in rows]


def conta_dettaglio(table: str) -> dict[str, int]:
    """Numero di trasformazioni per ogni processo/sottoprocesso (tabella di testata)."""
    det = TABLES[table].get("detail")
    if not det:
        return {}
    fk = TABLES[det]["fk"]
    with ENGINE.connect() as conn:
        rows = conn.execute(text(f"SELECT {fk}, COUNT(*) FROM {SCHEMA}.{det} GROUP BY {fk}"))
        return {r[0]: r[1] for r in rows}


def get_row(table: str, pk_values: list[str]) -> dict | None:
    cfg = TABLES[table]
    where = " AND ".join(f"{c} = :{c}" for c in cfg["pk"])
    params = dict(zip(cfg["pk"], pk_values))
    with ENGINE.connect() as conn:
        conn.exec_driver_sql(f"SET search_path TO {SCHEMA}")
        row = conn.execute(text(f"SELECT {','.join(cfg['columns'])} FROM {SCHEMA}.{table} WHERE {where}"), params).first()
        return dict(row._mapping) if row else None


def create_row(table: str, data: dict) -> dict:
    cfg = TABLES[table]
    # scarta colonne None (es. chiave seriale non fornita: la genera il DB;
    # oppure prodotto/intermedio_output quando l'altro e' valorizzato)
    cols = [c for c in cfg["columns"] if data.get(c) is not None]
    collist = ",".join(cols)
    vallist = ",".join(f":{c}" for c in cols)
    pk_cols = cfg["pk"]
    with ENGINE.begin() as conn:
        conn.exec_driver_sql(f"SET search_path TO {SCHEMA}")
        result = conn.execute(
            text(f"INSERT INTO {SCHEMA}.{table} ({collist}) VALUES ({vallist}) RETURNING {','.join(pk_cols)}"),
            data)
        pk_values = list(result.first())
    return get_row(table, pk_values)


def update_row(table: str, pk_values: list[str], data: dict) -> dict | None:
    cfg = TABLES[table]
    set_cols = [c for c in cfg["columns"] if c not in cfg["pk"]]
    setlist = ",".join(f"{c}=:{c}" for c in set_cols)
    where = " AND ".join(f"{c}=:pk_{c}" for c in cfg["pk"])
    params = {**{c: data[c] for c in set_cols}, **{f"pk_{c}": v for c, v in zip(cfg["pk"], pk_values)}}
    with ENGINE.begin() as conn:
        conn.exec_driver_sql(f"SET search_path TO {SCHEMA}")
        conn.execute(text(f"UPDATE {SCHEMA}.{table} SET {setlist} WHERE {where}"), params)
    new_pk = [data[c] if data.get(c) is not None else v for c, v in zip(cfg["pk"], pk_values)]
    return get_row(table, new_pk)


def delete_row(table: str, pk_values: list[str]) -> None:
    cfg = TABLES[table]
    where = " AND ".join(f"{c} = :{c}" for c in cfg["pk"])
    params = dict(zip(cfg["pk"], pk_values))
    with ENGINE.begin() as conn:
        conn.exec_driver_sql(f"SET search_path TO {SCHEMA}")
        conn.execute(text(f"DELETE FROM {SCHEMA}.{table} WHERE {where}"), params)


# ordine di cancellazione sicuro per le chiavi esterne: le tabelle che
# referenziano le altre vengono svuotate per prime (l'esatto contrario
# dell'ordine di import, che invece crea prima le tabelle referenziate)
WIPE_ORDER = ["db_sottoprocessi_trasformazioni", "db_sottoprocessi", "db_processi_trasformazioni", "db_processi", "db_reagenti", "db_macro", "db_materiali", "db_scarti",
              "db_prodotti_storico", "db_indici_rivalutazione", "db_impianti", "db_intermedi", "db_prodotti"]


def wipe_all_tables() -> dict[str, int]:
    """Cancella TUTTE le righe di TUTTE le tabelle (non le tabelle stesse:
    lo schema resta intatto). Operazione distruttiva e irreversibile."""
    counts: dict[str, int] = {}
    with ENGINE.begin() as conn:
        conn.exec_driver_sql(f"SET search_path TO {SCHEMA}")
        # conteggi prima, poi un solo TRUNCATE di tutte le tabelle (piu' rapido dei DELETE)
        for table in WIPE_ORDER:
            counts[table] = conn.execute(text(f"SELECT count(*) FROM {SCHEMA}.{table}")).scalar()
        conn.execute(text("TRUNCATE " + ", ".join(f"{SCHEMA}.{t}" for t in WIPE_ORDER)))
    return counts
