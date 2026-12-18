"""Composizione dei prodotti al variare del processo (v10.11), per una tipologia di impianti
(BESS, EOLICO, FOTOVOLTAICO).

Per ogni impianto della tipologia (o per la flotta intera), per ogni macrocomponente e per OGNI
processo che lo tratta, applica il bilancio per elemento di calc._bilancio (stesse regole
del calcolo economico) e, per ogni intermedio prodotto, ogni sottoprocesso che lo lavora
(ricorsivamente, fino a PROF_MAX livelli). Ogni uscita vendibile (prodotto o intermedio)
di ogni combinazione

    impianto x macrocomponente x percorso (processo -> intermedio -> sottoprocesso ...) x scenario

ha una composizione in massa calcolata sul prodotto come esce dall'impianto
(parte pura + impurita'):

  quota_principale     = frazione dell'elemento principale del prodotto: l'elemento di confronto
                         di db_prodotti; se manca, quello indicato dal nome del prodotto
                         ("Cu_rott_perif", "Rottame_Alluminio", "acciaio/inox/ghisa" -> Fe ...);
                         altrimenti l'elemento noto con la frazione media (pesata sulla massa,
                         scenario centrale) piu' alta in quel prodotto
  quota_altri_elementi = elementi noti diversi dal principale (contenuto estraneo noto)
  quota_non_nota       = parte senza elemento: "n.d." (composizione mancante o massa in uscita
                         oltre quella disponibile) e "(residuo non allocato)" del catalogo
  quota_impurita       = impurita' / (puro + impurita'), righe "impurita" del processo
  frazione_e           = massa dell'elemento e / massa del prodotto
  (quota_principale + quota_altri_elementi + quota_non_nota = 1)

e di queste grandezze si danno minimo e massimo (con dove si raggiungono):
  - per prodotto, su tutte le combinazioni;
  - per prodotto e percorso, cioe' al variare del solo impianto e dello scenario.

Scenari: le tre colonne di recupero (min, centrale, max) del processo; il minimo e il
massimo della composizione non coincidono per forza con lo scenario min o max.

Come nel calcolo (calc.calcola_ramo_sottoprocesso), il sottoprocesso riceve la parte pura
dell'intermedio con la sua composizione: le impurita' dell'intermedio non passano a valle.
"""
import re
from collections import OrderedDict

import calc
import chimica
from calc import ND, EPS, SEP

SCENARI = ("min", "centrale", "max")
NON_NOTI = {ND, "(residuo non allocato)"}     # pseudo-elementi: parte della massa senza elemento
PROF_MAX = 4          # livelli di sottoprocessi a valle di un processo


def _ingressi(righe_m, righe, comps):
    """ingressi del bilancio come in calc.calcola_componente (materiale, o materiale + assieme
    se il processo ha righe specifiche per quell'assieme)"""
    specifiche = {(r["material_id"], r["assieme_dettaglio"]) for r in righe if r.get("assieme_dettaglio")}
    for r in righe:
        r["chiave_ingresso"] = (r["material_id"] + SEP + r["assieme_dettaglio"]) if r.get("assieme_dettaglio") \
            else r["material_id"]
    ingressi = OrderedDict()
    for r in righe_m:
        a = r["assieme_dettaglio"] or ""
        if (r["material_id"], a) in specifiche:
            key, nome = r["material_id"] + SEP + a, f"{r['material']} [{a}]"
        else:
            key, nome = r["material_id"], r["material"]
        ing = ingressi.setdefault(key, {"nome": nome, "material_id": r["material_id"], "massa": calc.T(),
                                        "comp": comps[r["material_id"]]})
        ing["massa"] = [x + float(r["massa_kg"]) for x in ing["massa"]]
    return ingressi


class _Dati:
    """letture dal database fatte una volta sola (impianti, masse, composizioni, processi)"""

    def __init__(self, conn, tipologia, id_imps, macro):
        self.conn, self.tipologia = conn, tipologia
        self.cache = calc._Cache(conn)
        imps = calc._rows(conn, "SELECT id_imp, nome, sotto_tecnologia FROM db_impianti WHERE tipologia=:t "
                                "ORDER BY nome", t=tipologia)
        ids = calc._ids(id_imps)
        if ids:
            fuori = sorted(set(ids) - {i["id_imp"] for i in imps})
            if fuori:
                raise ValueError(f"impianti inesistenti o non della tipologia {tipologia}: {', '.join(fuori)}")
            imps = [i for i in imps if i["id_imp"] in set(ids)]
        self.impianti = imps
        righe = calc._rows(conn,
                           "SELECT id_macro AS id_imp, macro_componente, material_id, material, assieme_dettaglio, "
                           "massa_kg FROM db_macro WHERE id_macro = ANY(:i) AND massa_kg > 0 "
                           "AND (CAST(:m AS TEXT[]) IS NULL OR macro_componente = ANY(:m)) ORDER BY massa_kg DESC",
                           i=[i["id_imp"] for i in imps], m=macro)
        self.macro = OrderedDict()          # macro -> id_imp -> righe
        for r in sorted(righe, key=lambda r: r["macro_componente"]):
            self.macro.setdefault(r["macro_componente"], {}).setdefault(r["id_imp"], []).append(r)
        self.comps = calc._composizioni(conn, {r["material_id"] for r in righe})
        self._proc, self._sub, self._sub_righe = {}, {}, {}

    def processi(self, macro):
        """[(testata, righe)] dei processi della tipologia per il macrocomponente con trasformazioni"""
        if macro not in self._proc:
            ids = calc._rows(self.conn,
                             "SELECT p.id_processo FROM db_processi p WHERE p.tipologia=:t AND p.macro_componente=:m "
                             "AND EXISTS (SELECT 1 FROM db_processi_trasformazioni x WHERE x.id_processo=p.id_processo) "
                             "ORDER BY p.id_processo", t=self.tipologia, m=macro)
            self._proc[macro] = [calc._testata_e_righe(self.conn, "db_processi", "id_processo", r["id_processo"])
                                 for r in ids]
        return self._proc[macro]

    def sottoprocessi(self, intermedio):
        if intermedio not in self._sub:
            self._sub[intermedio] = [s["id_sottoprocesso"] for s in calc.sottoprocessi_disponibili(intermedio)]
        return self._sub[intermedio]

    def righe_sottoprocesso(self, id_sub):
        if id_sub not in self._sub_righe:
            self._sub_righe[id_sub] = calc._testata_e_righe(self.conn, "db_sottoprocessi", "id_sottoprocesso", id_sub)
        return self._sub_righe[id_sub]


def _voci(dati, uscite, contesto, percorso, out, prof):
    """una voce per uscita vendibile e scenario; per gli intermedi, ricorsione sui sottoprocessi"""
    cache = dati.cache
    for (tipo, codice), u in uscite.items():
        info = cache.prodotto(codice) if tipo == "prodotto" else cache.intermedio(codice)
        e_conf = info.get("elemento_confronto") if tipo == "prodotto" else None
        for k in range(3):
            puro, imp = u["massa"][k], u["impurita"][k]
            tot = puro + imp
            if tot <= EPS:
                continue
            el = dict(u["el"][k])
            calc._el_add(el, u["el_imp"][k])
            comp = calc._composizione_da_elementi(el, tot)
            out.append({**contesto, "percorso": percorso, "livello": (len(percorso) - 1) // 2,
                        "tipo": tipo, "codice": codice, "nome": info.get("nome") or codice,
                        "formula_chimica": info.get("formula_chimica"), "elemento_confronto": e_conf,
                        "scenario": SCENARI[k], "massa_pura_kg": puro, "impurita_kg": imp, "massa_kg": tot,
                        "quota_impurita": imp / tot, "composizione": comp})
        if tipo != "intermedio" or prof <= 0 or codice in percorso or u["massa"][1] <= EPS:
            continue
        # come calc.calcola_ramo_sottoprocesso: parte pura dell'intermedio con la sua composizione
        comp_in = calc._composizione_da_elementi(u["el"][1], u["massa"][1])
        for id_sub in dati.sottoprocessi(codice):
            testa, righe = dati.righe_sottoprocesso(id_sub)
            if not righe:
                continue
            for r in righe:
                r["chiave_ingresso"] = codice
            ing = OrderedDict([(codice, {"nome": info.get("nome") or codice, "massa": list(u["massa"]),
                                         "comp": comp_in})])
            usc2 = calc._bilancio(cache, righe, ing)[0]
            _voci(dati, usc2, contesto, percorso + (codice, id_sub), out, prof - 1)


def _estremi(voci, campo):
    """(minimo, massimo, voce del minimo, voce del massimo) di un campo numerico"""
    vv = [v for v in voci if v[campo] is not None]
    if not vv:
        return None
    lo = min(vv, key=lambda v: v[campo])
    hi = max(vv, key=lambda v: v[campo])
    return lo[campo], hi[campo], lo, hi


# elemento principale dal nome del prodotto (quando db_prodotti non ha l'elemento di confronto):
# simbolo iniziale ("Cu_rott_perif", "Al_rott_trit") o parola chiave, nell'ordine
NOME_ELEMENTO = [(re.compile(p, re.I), e) for p, e in (
    (r"zinc", "Zn"), (r"ottone|bronzo|cupronichel|cuni|rame|copper|cavi", "Cu"), (r"allumin|alumin", "Al"),
    (r"acciaio|inox|ghisa|ferros|steel|iron", "Fe"), (r"piombo", "Pb"), (r"nichel", "Ni"), (r"argento", "Ag"),
    (r"stagno", "Sn"), (r"grafite", "C"), (r"silicio", "Si"), (r"litio", "Li"), (r"cobalto", "Co"),
    (r"manganese", "Mn"), (r"neodimio|ndfeb", "Nd"))]
SIMBOLO_INIZIALE = re.compile(r"^([A-Z][a-z]?)(?:_|$)")
SIMBOLO_PAROLA = re.compile(r"(?:^|[_\s])([A-Z][a-z])(?=[_\s]|$)")     # "Rottami_Al": simbolo di due lettere


def _elemento_da_nome(codice, nome):
    m = SIMBOLO_INIZIALE.match(codice or "")
    if m and m.group(1) in chimica.PESI_ATOMICI:
        return m.group(1)
    testo = f"{codice or ''} {nome or ''}"
    da_parola = next((e for rx, e in NOME_ELEMENTO if rx.search(testo)), None)
    if da_parola:
        return da_parola
    m = SIMBOLO_PAROLA.search(codice or "")
    return m.group(1) if m and m.group(1) in chimica.PESI_ATOMICI else None


CRITERI = {"confronto": "elemento di confronto (db_prodotti)", "nome": "dal nome del prodotto",
           "prevalente": "elemento noto prevalente"}


def _principali(voci):
    """(tipo, codice) -> (elemento principale, criterio): elemento di confronto di db_prodotti; se
    manca, l'elemento indicato dal nome del prodotto; altrimenti l'elemento noto con la frazione
    media pesata piu' alta (scenario centrale)"""
    pesi, conf = {}, {}
    for v in voci:
        key = (v["tipo"], v["codice"])
        if v["elemento_confronto"]:
            conf[key] = v["elemento_confronto"]
        if v["scenario"] != "centrale":
            continue
        p = pesi.setdefault(key, {})
        for e, f in v["composizione"].items():
            if e not in NON_NOTI:
                p[e] = p.get(e, 0.0) + f * v["massa_kg"]
    nomi = {(v["tipo"], v["codice"]): v["nome"] for v in voci}
    out = {}
    for key in nomi:
        da_nome = _elemento_da_nome(key[1], nomi[key])
        p = pesi.get(key) or {}
        if key in conf:
            out[key] = (conf[key], "confronto")
        elif da_nome:
            out[key] = (da_nome, "nome")
        else:
            out[key] = (max(p, key=p.get), "prevalente") if p else (None, "prevalente")
    return out


def _quote(voci):
    """aggiunge a ogni voce elemento principale, quota principale, altri elementi e parte non nota"""
    princ = _principali(voci)
    for v in voci:
        e, criterio = princ[(v["tipo"], v["codice"])]
        c = v["composizione"]
        nn = sum(c.get(x, 0.0) for x in NON_NOTI)
        fp = c.get(e, 0.0) if e else 0.0
        v.update({"elemento_principale": e, "criterio_principale": CRITERI[criterio], "quota_principale": fp,
                  "quota_non_nota": nn, "quota_altri_elementi": max(0.0, 1 - fp - nn)})


def _dove(v):
    return {"impianto": v["impianto"], "percorso": " > ".join(v["percorso"]), "scenario": v["scenario"]}


def _riassunto(voci, chiave):
    """min/max per gruppo di voci (chiave: funzione voce -> tupla)"""
    gruppi = OrderedDict()
    for v in voci:
        gruppi.setdefault(chiave(v), []).append(v)
    out = []
    for key, vv in gruppi.items():
        v0 = vv[0]
        elementi = sorted({e for v in vv for e in v["composizione"]})
        centr = [v for v in vv if v["scenario"] == "centrale"]
        m_c = sum(v["massa_kg"] for v in centr)
        riga = {"tipo": v0["tipo"], "codice": v0["codice"], "nome": v0["nome"],
                "formula_chimica": v0["formula_chimica"], "elemento_confronto": v0["elemento_confronto"],
                "elemento_principale": v0["elemento_principale"], "criterio_principale": v0["criterio_principale"],
                "n_combinazioni": len(vv), "n_impianti": len({v["impianto"] for v in vv}),
                "percorsi": sorted({" > ".join(v["percorso"]) for v in vv}),
                "macro_componenti": sorted({v["macro_componente"] for v in vv}),
                "massa_kg_centrale": m_c}
        for campo in ("quota_principale", "quota_altri_elementi", "quota_non_nota", "quota_impurita", "massa_kg"):
            x = _estremi(vv, campo)
            riga[campo] = None if x is None else {"min": x[0], "max": x[1], "dove_min": _dove(x[2]),
                                                  "dove_max": _dove(x[3])}
            if x is not None and campo != "massa_kg":
                # media pesata sulla massa (scenario centrale), per confronto con i due estremi
                riga[campo]["media_pesata"] = (sum(v[campo] * v["massa_kg"] for v in centr) / m_c
                                               if m_c > EPS else None)
        # una sola passata sulle voci: un elemento assente in una voce vale 0 (minimo)
        acc = {}                                    # elemento -> [min, max, n voci con l'elemento, somma pesata]
        for v in vv:
            centrale = v["scenario"] == "centrale"
            for e, f in v["composizione"].items():
                a = acc.get(e)
                if a is None:
                    acc[e] = a = [f, f, 0, 0.0]
                elif f < a[0]:
                    a[0] = f
                elif f > a[1]:
                    a[1] = f
                a[2] += 1
                if centrale:
                    a[3] += f * v["massa_kg"]
        el = []
        for e in elementi:
            lo, hi, n, s = acc[e]
            if hi <= 1e-12:
                continue
            el.append({"elemento": e, "min": lo if n == len(vv) else min(lo, 0.0), "max": hi,
                       "media_pesata": s / m_c if m_c > EPS else None})
        el.sort(key=lambda x: (x["elemento"] in NON_NOTI, -(x["media_pesata"] or x["max"])))
        riga["elementi"] = el
        out.append(riga)
    return out


def calcola(tipologia: str, id_imps=None, macro_componente: str | list[str] | None = None,
            per_impianto: bool = True, dettaglio: bool = False, profondita: int = PROF_MAX) -> dict:
    """id_imps: impianti (None = tutti quelli della tipologia); macro_componente: uno o piu'
    macrocomponenti (None = tutti). Per ogni macrocomponente si provano TUTTI i suoi processi.
    per_impianto=True: ogni impianto e' una combinazione a se' (il range comprende le
    differenze di composizione fra impianti); False: masse sommate su tutti gli impianti
    selezionati (un solo "impianto", la flotta).
    dettaglio=True: restituisce anche tutte le voci (impianto x percorso x prodotto x scenario)."""
    with calc._conn() as conn:
        if tipologia not in calc.TIPOLOGIE:
            raise ValueError(f"tipologia non valida: {tipologia} (ammesse: {', '.join(calc.TIPOLOGIE)})")
        macro = [macro_componente] if isinstance(macro_componente, str) else list(macro_componente or [])
        dati = _Dati(conn, tipologia, id_imps, macro or None)
        nomi = {i["id_imp"]: i["nome"] for i in dati.impianti}
        voci, processi = [], []
        for macro, per_imp in dati.macro.items():
            gruppi = ([(i, nomi.get(i, i), rr) for i, rr in per_imp.items()] if per_impianto else
                      [("FLOTTA", f"{len(per_imp)} impianti {tipologia}", [r for rr in per_imp.values() for r in rr])])
            for testa, righe in dati.processi(macro):
                n_ok = 0
                for id_imp, nome, righe_m in gruppi:
                    sotto = next((i["sotto_tecnologia"] for i in dati.impianti if i["id_imp"] == id_imp), None)
                    if not calc._sotto_ok(testa["sotto_tecnologia"], sotto):
                        continue
                    ingressi = _ingressi(righe_m, righe, dati.comps)
                    uscite, scarti, trattati, _, _ = calc._bilancio(dati.cache, righe, ingressi)
                    if not trattati:
                        continue
                    n_ok += 1
                    contesto = {"id_imp": id_imp, "impianto": nome, "macro_componente": macro,
                                "id_processo": testa["id_processo"], "tecnica": testa["tecnica"]}
                    _voci(dati, uscite, contesto, (testa["id_processo"],), voci, profondita)
                processi.append({"macro_componente": macro, "id_processo": testa["id_processo"],
                                 "tecnica": testa["tecnica"], "n_impianti": n_ok})
    _quote(voci)
    per_prodotto = _riassunto(voci, lambda v: (v["tipo"], v["codice"]))
    per_percorso = _riassunto(voci, lambda v: (v["tipo"], v["codice"], v["percorso"]))
    for r in per_percorso:
        r["percorso"] = r["percorsi"][0]
    ordina = lambda r: (r["tipo"] != "prodotto", r["codice"].lower())
    out = {"tipologia": tipologia, "per_impianto": per_impianto, "macro_componenti": sorted(dati.macro),
           "n_impianti": len(dati.impianti), "n_voci": len(voci), "processi": processi,
           "per_prodotto": sorted(per_prodotto, key=ordina),
           "per_percorso": sorted(per_percorso, key=lambda r: (*ordina(r), r["percorso"]))}
    if dettaglio:
        # formato compatto (righe come liste, frazioni a 6 decimali, solo elementi presenti): la
        # risposta per tutti gli impianti e' grande, la pagina la chiede un macrocomponente alla volta
        out["voci"] = {"colonne": VOCI_COLONNE,
                       "righe": [[v["id_imp"], v["impianto"], v["macro_componente"], " > ".join(v["percorso"]),
                                  v["livello"], v["tipo"], v["codice"], v["scenario"], round(v["massa_kg"], 6),
                                  round(v["impurita_kg"], 6), v["elemento_principale"],
                                  round(v["quota_principale"], 6), round(v["quota_altri_elementi"], 6),
                                  round(v["quota_non_nota"], 6),
                                  {e: round(f, 6) for e, f in v["composizione"].items() if f >= 5e-7}]
                                 for v in voci]}
    return out


VOCI_COLONNE = ["id_imp", "impianto", "macro_componente", "percorso", "livello", "tipo", "codice", "scenario",
                "massa_kg", "impurita_kg", "elemento_principale", "quota_principale", "quota_altri_elementi",
                "quota_non_nota", "composizione"]
