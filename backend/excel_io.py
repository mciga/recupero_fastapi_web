"""Export/import Excel per le tabelle. Un foglio per tabella, stesso nome
delle chiavi usate nelle route REST (routers/tables.py URL_NAMES) cosi' il
frontend puo' riusare la stessa mappatura.

Export: legge da Postgres con crud.list_rows, scrive un .xlsx con openpyxl.
Import: legge un .xlsx, valida ogni riga con i modelli Pydantic di schemas.py,
poi fa un upsert (crea se la chiave non esiste, aggiorna se esiste) tabella
per tabella, in un ordine che rispetta le chiavi esterne (db_prodotti e
db_intermedi prima di chi le referenzia).
"""
import io
import re
from datetime import datetime
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

import crud
from schemas import (Impianto, Prodotto, ProdottoStorico, Materiale, Macro, Scarto, Processo,
                     ProcessoTrasformazione, IndiceRivalutazione, Intermedio, Sottoprocesso,
                     SottoprocessoTrasformazione, Reagente)

SHEET_NAMES = {
    "db_reagenti": "reagenti",
    "db_impianti": "impianti",
    "db_prodotti": "prodotti",
    "db_prodotti_storico": "prodotti_storico",
    "db_materiali": "materiali",
    "db_scarti": "scarti",
    "db_macro": "macro",
    "db_processi": "processi",
    "db_processi_trasformazioni": "processi_trasformazioni",
    "db_indici_rivalutazione": "indici_rivalutazione",
    "db_intermedi": "intermedi",
    "db_sottoprocessi": "sottoprocessi",
    "db_sottoprocessi_trasformazioni": "sottoprocessi_trasformazioni",
}
TABLE_BY_SHEET = {v: k for k, v in SHEET_NAMES.items()}

MODELS = {
    "db_impianti": Impianto,
    "db_prodotti": Prodotto,
    "db_prodotti_storico": ProdottoStorico,
    "db_materiali": Materiale,
    "db_scarti": Scarto,
    "db_macro": Macro,
    "db_processi": Processo,
    "db_processi_trasformazioni": ProcessoTrasformazione,
    "db_indici_rivalutazione": IndiceRivalutazione,
    "db_intermedi": Intermedio,
    "db_sottoprocessi": Sottoprocesso,
    "db_sottoprocessi_trasformazioni": SottoprocessoTrasformazione,
    "db_reagenti": Reagente,
}
CON_SCARTO = ("db_processi_trasformazioni", "db_sottoprocessi_trasformazioni")

# tabelle con id seriale: l'id non si esporta e non si importa (generava doppioni); la riga si
# riconosce da questi campi (unici nel database dalla v10.5). Una riga che corrisponde a una riga
# esistente la aggiorna; una riga nuova riceve l'id successivo.
CHIAVI_NATURALI = {
    "db_processi_trasformazioni": ["id_processo", "material_id", "assieme_dettaglio", "tipo_output",
                                   "prodotto", "intermedio_output", "scarto"],
    "db_sottoprocessi_trasformazioni": ["id_sottoprocesso", "tipo_output", "prodotto", "intermedio_output", "scarto"],
    "db_macro": ["id_macro", "macro_componente", "assieme_dettaglio", "material_id"],
}

# rispetta le FK: le tabelle referenziate prima di chi le referenzia
IMPORT_ORDER = ["db_prodotti", "db_prodotti_storico", "db_intermedi", "db_scarti", "db_reagenti", "db_impianti",
                "db_indici_rivalutazione", "db_materiali", "db_macro", "db_processi", "db_processi_trasformazioni",
                "db_sottoprocessi", "db_sottoprocessi_trasformazioni"]

PERCENT_COLUMNS = {
    "recupero_pct_min", "recupero_pct", "recupero_pct_max",
    "tasso_annuo",
}

HEADER_FILL = PatternFill("solid", fgColor="1F5A43")
HEADER_FONT = Font(bold=True, color="FFFFFF")

# testo UTF-8 riletto come Windows-1252 (es. passando da un CSV o da psql su Windows):
# "impurità" diventa "impuritÃ ", "Li₃PO₄" diventa "Liâ‚ƒPOâ‚„"
_CORROTTO = re.compile(r"Ã.|Â.|â€|â‚")


def ripara_testo(v):
    """Ripara le lettere accentate e i pedici corrotti; lascia invariato il resto.
    Ripete la conversione (al massimo 3 volte) per i testi corrotti piu' volte."""
    if not isinstance(v, str) or not _CORROTTO.search(v):
        return v
    # "à" corrotta diventa "Ã" + spazio speciale; copiando il testo lo spazio speciale diventa normale
    s = re.sub(r"Ã[ \xa0]", "à", v)
    for _ in range(3):
        if not _CORROTTO.search(s):
            break
        try:
            s2 = s.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            try:   # caratteri non mappati in cp1252 (es. \xa0 di "impuritÃ ")
                s2 = s.encode("latin-1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                break
        if s2 == s:
            break
        s = s2
    return s


def export_workbook(tables: list[str] | None = None) -> bytes:
    tables = tables or list(SHEET_NAMES.keys())
    wb = Workbook()
    wb.remove(wb.active)
    for table in tables:
        cfg = crud.TABLES[table]
        ws = wb.create_sheet(SHEET_NAMES[table])
        # l'id seriale non va nel file: la riga si riconosce dai campi chiave (CHIAVI_NATURALI)
        cols = [c for c in cfg["columns"] if not (table in CHIAVI_NATURALI and c == "id")]
        ws.append(cols)
        for c in range(1, len(cols) + 1):
            cell = ws.cell(row=1, column=c)
            cell.font = HEADER_FONT
            cell.fill = HEADER_FILL
        rows = crud.list_rows(table)
        for row in rows:
            # nel database "impurita" e' senza accento; nel file Excel lo scriviamo come "impurità"
            # (l'import accetta entrambe le forme). I testi sono riparati se corrotti.
            ws.append([("impurità" if (c == "tipo_output" and row[c] == "impurita") else ripara_testo(row[c]))
                       for c in cols])
        for c_idx, col in enumerate(cols, start=1):
            if col in PERCENT_COLUMNS:
                for r_idx in range(2, len(rows) + 2):
                    ws.cell(row=r_idx, column=c_idx).number_format = "0.00%"
            width = max(12, min(40, len(col) + 4))
            ws.column_dimensions[ws.cell(row=1, column=c_idx).column_letter].width = width
        ws.freeze_panes = "A2"

    wb.properties.creator = "MACTEE"
    wb.properties.title = "MACTEE - export database"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


_NUMERO_TESTO = re.compile(r"^[+-]?(\d{1,3}(\.\d{3})+|\d+)(,\d+)?$|^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$")


def _campi_numerici(model) -> set:
    """Campi del modello di tipo numerico (float/int, anche facoltativi)."""
    out = set()
    for nome, f in model.model_fields.items():
        tipi = getattr(f.annotation, "__args__", None) or (f.annotation,)
        if any(t in (float, int) for t in tipi):
            out.add(nome)
    return out


def _pulisci(rec: dict, numerici: set) -> dict:
    """Celle "vuote" che contengono testo vuoto o spazi (copia-incolla, LibreOffice) = cella vuota;
    nei campi numerici un numero scritto come testo, anche all'italiana ("7,5", "1.234,5"), diventa numero.
    Senza questa pulizia la riga era scartata come errore e non veniva aggiornata."""
    out = {}
    for k, v in rec.items():
        if isinstance(v, str):
            s = v.strip()
            if s == "":
                v = None
            elif k in numerici and _NUMERO_TESTO.match(s.replace(" ", "")):
                s = s.replace(" ", "")
                v = s.replace(".", "").replace(",", ".") if "," in s else s
        out[k] = v
    return out


def _row_from_sheet(ws, header: list[str], riparati: list) -> list[dict]:
    records = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if all(v is None for v in row):
            continue
        rec = {}
        for h, v in zip(header, row):
            r = ripara_testo(v)
            if r != v:
                riparati.append(v)
            rec[h] = r
        records.append(rec)
    return records


def import_workbook(file_bytes: bytes, dry_run: bool = False, replace: bool = False) -> dict:
    """replace=True: cancella TUTTE le righe di TUTTE le tabelle prima di
    importare (usato solo se dry_run=False: in anteprima non si cancella
    mai nulla, si simula soltanto cosa accadrebbe)."""
    wb = load_workbook(io.BytesIO(file_bytes), data_only=True)
    report = {}

    sheets_by_table = {}
    riparati = []
    for sheet_name in wb.sheetnames:
        table = TABLE_BY_SHEET.get(sheet_name)
        if table:
            ws = wb[sheet_name]
            header = [ripara_testo(c.value) for c in ws[1]]
            sheets_by_table[table] = _row_from_sheet(ws, header, riparati)
        else:
            report.setdefault("_fogli_ignorati", []).append(sheet_name)
    if riparati:
        report["_testi_riparati"] = {"celle": len(riparati),
                                     "esempi": sorted({str(v)[:60] for v in riparati})[:5]}

    for testata, det, segno in (("db_processi", "db_processi_trasformazioni", "material_id"),
                                ("db_sottoprocessi", "db_sottoprocessi_trasformazioni", "tipo_output")):
        if _dividi_formato_v9(sheets_by_table, testata, det, segno):
            report.setdefault("_formato_v9_diviso", []).append(SHEET_NAMES[testata])

    if "db_reagenti" in sheets_by_table:
        # i reagenti usati come reagente_sale (es. H2SO4) vanno creati prima di chi li cita
        sheets_by_table["db_reagenti"].sort(key=lambda r: bool(r.get("reagente_sale")))

    # Tutto l'import usa una sola connessione e una sola transazione e scrive a blocchi:
    # con il database in rete (Neon) ogni scambio costa decine di millisecondi, e la
    # vecchia scrittura riga per riga (3-4 scambi a riga) superava il tempo massimo.
    # Anteprima (dry_run): l'import si esegue davvero dentro un savepoint che alla fine si
    # annulla, cosi' i conteggi (creati, aggiornati, invariati, errori del database) sono
    # quelli reali e nel database non resta nulla.
    from db import ENGINE
    with ENGINE.begin() as conn:
        cur = conn.connection.cursor()
        if dry_run:
            cur.execute("SAVEPOINT anteprima")
        if replace:
            cancellati = _svuota_tabelle(cur)
            if not dry_run:
                report["_cancellati"] = cancellati

        for table in IMPORT_ORDER:
            if table not in sheets_by_table:
                continue
            cfg = crud.TABLES[table]
            model = MODELS[table]
            errors = []
            validi = []   # (numero riga Excel, dati validati)
            numerici = _campi_numerici(model)
            for i, raw in enumerate(sheets_by_table[table], start=2):
                try:
                    raw = {crud.ALIAS_COLONNE.get(k, k) if crud.ALIAS_COLONNE.get(k, k) not in raw else k: v
                           for k, v in raw.items()}
                    clean = _pulisci({k: v for k, v in raw.items() if k in cfg["columns"]}, numerici)
                    validi.append((i, model(**clean).model_dump()))
                except Exception as e:  # noqa: BLE001
                    errors.append(f"riga {i}: {e}")
            if table in CON_SCARTO:
                validi = _normalizza_scarti(cur, validi)
            ripetute = []
            if table in CHIAVI_NATURALI:
                validi, ripetute, ambigue = _riconosci_da_chiave(cur, table, validi)
                errors += ambigue

            # esito di ogni riga: "c" creata, "u" aggiornata (almeno un valore diverso),
            # "=" invariata (nessuna scrittura), "d" chiave ripetuta nel foglio (vale l'ultima)
            esito, errori_db = _scrivi(cur, table, validi)
            for i in ripetute:
                esito[i] = "d"
            errors += errori_db
            conta = {s: sum(1 for v in esito.values() if v == s) for s in ("c", "u", "=", "d")}
            report[table] = {"creati": conta["c"], "aggiornati": conta["u"], "invariati": conta["="],
                             "duplicati": conta["d"], "errori": errors,
                             "totale_foglio": len(sheets_by_table[table])}

        _riallinea_sequenze(cur)
        if dry_run:
            cur.execute("ROLLBACK TO SAVEPOINT anteprima")
    return report


def _dividi_formato_v9(sheets: dict, testata: str, det: str, segno: str) -> bool:
    """File delle versioni precedenti (un solo foglio "processi"/"sottoprocessi" con una riga per
    trasformazione e i dati del processo ripetuti): si divide in testata + trasformazioni. La testata
    prende i valori della prima riga di ogni processo, come faceva il calcolo."""
    righe = sheets.get(testata)
    if not righe or det in sheets:
        return False
    if not any(segno in r or (segno == "material_id" and "material" in r) for r in righe):
        return False
    chiave = crud.TABLES[testata]["pk"][0]
    col_t = crud.TABLES[testata]["columns"]
    col_d = crud.TABLES[det]["columns"] + ["material"]
    teste = {}
    for r in righe:
        k = r.get(chiave)
        if k is not None and k not in teste:
            teste[k] = {c: r.get(c) for c in col_t}
    sheets[testata] = list(teste.values())
    sheets[det] = [{c: r.get(c) for c in col_d if c in r} for r in righe]
    return True


def _svuota_tabelle(cur) -> dict[str, int]:
    """Svuota tutte le tabelle con un solo TRUNCATE (molto piu' rapido dei DELETE riga per riga,
    che con decine di migliaia di righe allungavano la richiesta verso il tempo massimo di Vercel).
    I conteggi delle righe cancellate si leggono prima. TRUNCATE e' transazionale: in anteprima
    (savepoint annullato) le righe tornano tutte."""
    from db import SCHEMA
    counts = {}
    for table in crud.WIPE_ORDER:
        cur.execute(f"SELECT count(*) FROM {SCHEMA}.{table}")
        counts[table] = cur.fetchone()[0]
    cur.execute("TRUNCATE " + ", ".join(f"{SCHEMA}.{t}" for t in crud.WIPE_ORDER))
    return counts


def _chiave_nat(d: dict, campi: list) -> tuple:
    out = []
    for c in campi:
        v = d.get(c)
        if isinstance(v, str):
            v = v.strip() or None
            if c == "tipo_output" and v == "impurità":
                v = "impurita"
        out.append(None if v is None else str(v))
    return tuple(out)


def _riconosci_da_chiave(cur, table: str, validi: list):
    """Tabelle con id seriale (macro, trasformazioni): l'id non e' nel file e, se c'e', si ignora.
    Ogni riga si riconosce dai campi chiave (CHIAVI_NATURALI): se corrisponde a una riga del database
    ne prende l'id e la aggiorna, altrimenti e' una riga nuova (id successivo). Righe con gli stessi
    campi chiave ripetute nel foglio: vale l'ultima, le altre si contano come chiavi ripetute.
    Restituisce (validi, numeri di riga ripetuti, errori per righe ambigue)."""
    from db import SCHEMA
    campi = CHIAVI_NATURALI[table]
    cur.execute(f"SELECT id, {', '.join(campi)} FROM {SCHEMA}.{table}")
    per_chiave = {}
    for r in cur.fetchall():
        per_chiave.setdefault(_chiave_nat(dict(zip(campi, r[1:])), campi), []).append(r[0])
    ultima = {}   # chiave -> (numero riga, dati), vale l'ultima occorrenza nel foglio
    ripetute = []
    for i, d in validi:
        k = _chiave_nat(d, campi)
        if k in ultima:
            ripetute.append(ultima[k][0])
        ultima[k] = (i, {**d, "id": None})
    out, ambigue = [], []
    for k, (i, d) in ultima.items():
        ids = per_chiave.get(k, [])
        if len(ids) == 1:
            d["id"] = ids[0]
        elif len(ids) > 1:
            # piu' righe uguali nel database (non dovrebbe succedere: vincolo di unicita' v10.5)
            ambigue.append(f"riga {i}: {len(ids)} righe uguali nel database (id {', '.join(map(str, sorted(ids)[:6]))})")
            continue
        out.append((i, d))
    out.sort(key=lambda x: x[0])
    return out, ripetute, ambigue


def _normalizza_scarti(cur, validi: list) -> list:
    """Come crud.normalizza_scarto, ma per tutte le righe insieme: lo scarto citato si aggancia
    (maiuscole/minuscole indifferenti) a quello esistente, altrimenti si crea con costo 0."""
    from db import SCHEMA
    cur.execute(f"SELECT scarto FROM {SCHEMA}.db_scarti")
    noti = {r[0].lower(): r[0] for r in cur.fetchall()}
    nuovi = []
    out = []
    for i, data in validi:
        nome = (data.get("scarto") or "").strip()
        if nome:
            if nome.lower() not in noti:
                noti[nome.lower()] = nome[0].upper() + nome[1:]
                nuovi.append(noti[nome.lower()])
            data = {**data, "scarto": noti[nome.lower()]}
        out.append((i, data))
    for nome in nuovi:
        cur.execute(f"INSERT INTO {SCHEMA}.db_scarti (scarto, costo_smaltimento_eur_ton) VALUES (%s, 0)", (nome,))
    return out


def _scrivi(cur, table: str, validi: list, blocco: int = 1000) -> tuple[dict, list[str]]:
    """Inserisce o aggiorna (upsert sulla chiave primaria) a blocchi, scrivendo solo cio' che cambia:
    una riga esistente si aggiorna solo se almeno una colonna e' diversa (IS DISTINCT FROM, con i
    valori gia' convertiti al tipo della colonna, quindi arrotondati alla sua precisione).
    Le righe scritte tornano con RETURNING: (xmax = 0) vero = creata, falso = aggiornata; le righe
    con chiave esistente che non tornano sono invariate.
    Se il database rifiuta un blocco, quel blocco viene ripreso riga per riga per indicare le
    righe con errore. Restituisce ({numero riga: "c"/"u"/"="/"d"}, errori)."""
    from psycopg2.extras import execute_values
    from db import SCHEMA
    cfg = crud.TABLES[table]
    pk = cfg["pk"]
    errori, esito = [], {}
    # righe con chiave: l'ultima occorrenza di una chiave ripetuta vince (come gli aggiornamenti in sequenza)
    con_chiave, senza_chiave = {}, []
    for i, data in validi:
        if any(data.get(k) is None for k in pk):
            senza_chiave.append((i, data))
        else:
            k = tuple(str(data[c]) for c in pk)
            if k in con_chiave:
                esito[con_chiave[k][0]] = "d"
            con_chiave[k] = (i, data)

    altre = [c for c in cfg["columns"] if c not in pk]
    if altre:
        set_sql = ", ".join(f"{c}=EXCLUDED.{c}" for c in altre)
        diverso = (f"({', '.join('t.' + c for c in altre)}) IS DISTINCT FROM "
                   f"({', '.join('EXCLUDED.' + c for c in altre)})")
        coda_upsert = f" ON CONFLICT ({','.join(pk)}) DO UPDATE SET {set_sql} WHERE {diverso}"
    else:
        coda_upsert = f" ON CONFLICT ({','.join(pk)}) DO NOTHING"
    ritorno = f" RETURNING (xmax = 0), {','.join(pk)}"
    gruppi = [(list(con_chiave.values()), cfg["columns"], coda_upsert + ritorno, True),
              (senza_chiave, altre, ritorno, False)]

    def segna(parte, risultato, con_k):
        if not con_k:
            for i, _ in parte:
                esito[i] = "c"
            return
        scritti = {tuple(str(v) for v in r[1:]): ("c" if r[0] else "u") for r in risultato}
        for i, d in parte:
            esito[i] = scritti.get(tuple(str(d[c]) for c in pk), "=")

    for righe, colonne, coda, con_k in gruppi:
        sql = f"INSERT INTO {SCHEMA}.{table} AS t ({','.join(colonne)}) VALUES %s{coda}"
        for s in range(0, len(righe), blocco):
            parte = righe[s:s + blocco]
            valori = [tuple(d.get(c) for c in colonne) for _, d in parte]
            cur.execute("SAVEPOINT blocco")
            try:
                risultato = execute_values(cur, sql, valori, page_size=blocco, fetch=True)
                cur.execute("RELEASE SAVEPOINT blocco")
                segna(parte, risultato, con_k)
                continue
            except Exception:  # noqa: BLE001
                cur.execute("ROLLBACK TO SAVEPOINT blocco")
            for riga, v in zip(parte, valori):
                cur.execute("SAVEPOINT riga")
                try:
                    risultato = execute_values(cur, sql, [v], fetch=True)
                    cur.execute("RELEASE SAVEPOINT riga")
                    segna([riga], risultato, con_k)
                except Exception as e:  # noqa: BLE001
                    cur.execute("ROLLBACK TO SAVEPOINT riga")
                    errori.append(f"riga {riga[0]}: " + " ".join(str(e).strip().splitlines()[:2]))
    return esito, errori


def _riallinea_sequenze(cur):
    """Dopo un import con id espliciti (colonna "id" seriale compilata), le
    sequenze Postgres vanno riallineate al massimo id presente, altrimenti
    il prossimo inserimento senza id collide con una riga esistente."""
    from db import SCHEMA
    for table, cfg in crud.TABLES.items():
        if cfg["pk"] == ["id"]:
            cur.execute(
                f"SELECT setval(pg_get_serial_sequence('{SCHEMA}.{table}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {SCHEMA}.{table}), 0) + 1, false)")


def export_filename() -> str:
    return f"MACTEE_export_{datetime.now():%Y%m%d_%H%M}.xlsx"
