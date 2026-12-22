# MACTEE – recupero materie prime strategiche (versione di novembre 2026)

Dashboard web (FastAPI + pagina HTML) per il calcolo del recupero di materie prime
dalla dismissione degli impianti (eolico, fotovoltaico, BESS).

## Online

- **Vercel** esegue il backend e serve la dashboard (`app.py`, riconosciuto da Vercel come app FastAPI,
  e `vercel.json`); a ogni push su `main` Vercel rifà il deploy.
- **Neon** ospita il database PostgreSQL (schema `recupero_novembre`).
- I dati **non** sono in questo repository: si caricano su Neon da una copia del database locale.

Variabili d'ambiente su Vercel:

| Variabile | Valore |
|---|---|
| `DATABASE_URL` | stringa di connessione di Neon (`postgresql://…?sslmode=require`) |
| `PGSCHEMA` | `recupero_novembre` |
| `APP_PASSWORD` | password di accesso alla dashboard |
| `APP_USER` | nome utente di accesso (predefinito `mactee`) |

## In locale

Senza `DATABASE_URL` il backend usa `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`
e `PGSCHEMA` del file `.env` (vedi `.env.example`); senza `APP_PASSWORD` non chiede la password.

```
uvicorn main:app --app-dir backend --reload --port 8000
```

## Processi e sottoprocessi (schema v10)

Dalla v10 ogni processo occupa una sola riga e le sue trasformazioni stanno in una tabella collegata
(relazione 1 → N):

| Tabella | Contenuto |
|---|---|
| `db_processi` | una riga per processo: `id_processo`, tipologia, sotto-tecnologia, macrocomponente, tecnica, capex, opex, fasi, taglia di riferimento, esponente di scala, vita utile |
| `db_processi_trasformazioni` | una riga per uscita di ogni materiale in ingresso: `id_processo`, `material_id`, assieme, tipo di uscita, prodotto/intermedio/scarto, tre rese, reagente |
| `db_sottoprocessi` | una riga per sottoprocesso: intermedio in ingresso, tecnica, costi, taglia |
| `db_sottoprocessi_trasformazioni` | una riga per uscita del sottoprocesso |

Le trasformazioni referenziano la testata con `ON DELETE CASCADE`: eliminando un processo si eliminano
le sue righe. Nella dashboard il pulsante "N righe ▸" apre le trasformazioni di un processo; dopo la
creazione di un processo la finestra si apre da sola. Un processo senza trasformazioni non compare nel calcolo.

Nel file Excel ci sono i fogli `processi`, `processi_trasformazioni`, `sottoprocessi` e
`sottoprocessi_trasformazioni`. I file delle versioni precedenti, con un solo foglio `processi` che ha una
riga per trasformazione, sono ancora accettati: l'import li divide da solo (testata = prima riga di ogni processo).

Migrazione di un database esistente (v9 → v10), in una sola transazione:

```
psql "<connessione>" -v ON_ERROR_STOP=1 -c "SET search_path TO recupero_novembre" -f db/migrazione_v10_processi_testata.sql
```

Migrazione v10.1 (fonte delle coordinate e dell'anno di dismissione in `db_impianti`):
`db/migrazione_v10_1_impianti_fonti.sql`.

Migrazione v10.2 (opex specifico per materiale, colonna `opex_spec` in `db_processi_trasformazioni`):
`db/migrazione_v10_2_opex_spec.sql`. Se `opex_spec` (EUR/t) è compilato su una riga, la massa di quel
materiale (o di quel materiale nell'assieme indicato) paga `opex_spec` al posto dell'opex del processo:
opex = (massa trattata − massa dei materiali con opex_spec) × opex_eur_ton + Σ massa × opex_spec.
Il capex non cambia. Se un materiale ha più righe basta compilarne una; con valori diversi vale la prima riga.
I sottoprocessi non hanno questa colonna.

Migrazione v10.3 (capex annualizzato con il fattore di recupero del capitale):
`db/migrazione_v10_3_capex_crf.sql` aggiunge a `db_processi` e `db_sottoprocessi` le colonne
`tasso_sconto` (predefinito 0,08) e `taglia_minima_t_anno` (soglia economica, vuota = nessun avviso);
`db/dati_v10_3_capex.sql` (solo in locale, come gli altri dati) carica i valori nuovi. Il calcolo (`_capex_taglia` in `backend/calc.py`):

```
capex impianto   = capex_eur_ton × taglia_rif × (taglia / taglia_rif)^esponente × rivalutazione
                   (senza taglia di riferimento: capex_eur_ton × taglia)
quota d'uso      = (massa trattata / taglia) × CRF,   CRF = i (1 + i)^n / [(1 + i)^n − 1]
capex attribuito = capex impianto × quota d'uso
```

`capex_eur_ton` è un'intensità di investimento (€ per t/anno di capacità). Se la taglia non è indicata
si usa la taglia di riferimento (impianto unico che riceve il flusso di più impianti); senza taglia di
riferimento, l'impianto che tratta la massa in un anno. Il calcolo segnala le taglie sotto la soglia
economica e i tempi di trattamento oltre la vita utile.

Valori caricati: BESS_LFP_IDROMET P1-P6 dalla nota sul capex dei processi LFP del 17/11/2026
(Tabella 1, base "celle", 20 000 t/anno, soglia 6 500 t/anno); eolico, fotovoltaico e sottoprocessi
riportati dai valori precedenti (costi per t trattata) dividendo per il CRF (8 %, 15 anni = 0,1168),
con taglie di riferimento di eolico e fotovoltaico da verificare.

Migrazione v10.4 (gate fee): `db/migrazione_v10_4_gate_fee.sql` aggiunge a `db_processi` la colonna
`gate_fee_eur_ton` (€ per t di macrocomponente consegnato, con segno: positivo se il proprietario paga
l'impianto di riciclo, negativo se l'impianto paga il materiale, predefinito 0). Dalla v10.4 capex, opex e gate
fee si calcolano sulla massa totale del macrocomponente in ingresso, e il margine è
ricavi dai prodotti + gate fee − costi. Nella pagina del calcolo il gate fee si modifica al clic per la singola
simulazione. `db/dati_v10_4_bess_rack.sql` (solo in locale) porta i processi BESS P1-P6 alla Tabella 2 della
nota sul capex (base "ingresso al rack", 24 240 t/anno).

Import Excel: le celle con testo vuoto o spazi valgono come celle vuote e, nei campi numerici, i numeri scritti
come testo (anche all'italiana, "7,5" o "1.234,5") diventano numeri.

Import Excel con "Sostituisci tutto" (v10.12): la pagina chiama prima la cancellazione (`/api/database/wipe`) e poi
l'import (`/api/import/excel?replace=false`) in due richieste separate, come "Cancella tutto" seguito dall'import.
In una sola richiesta, con file grandi, cancellazione e import potevano superare il tempo massimo di Vercel: la
transazione veniva annullata e nel database restavano i dati precedenti. La cancellazione usa un solo `TRUNCATE`
di tutte le tabelle. Se l'import fallisce dopo la cancellazione, la pagina avvisa che il database è vuoto; il riepilogo
segnala in rosso le righe del file che non risultano create.

I fogli `macro`, `processi_trasformazioni` e `sottoprocessi_trasformazioni` non hanno la colonna `id` (l'id
seriale resta solo nel database e nella dashboard; se nel file c'è, l'import lo ignora). Ogni riga si riconosce
dai campi che la identificano:

| Foglio | Campi chiave |
|---|---|
| `macro` | id_macro, macro_componente, assieme_dettaglio, material_id |
| `processi_trasformazioni` | id_processo, material_id, assieme_dettaglio, tipo_output, prodotto, intermedio_output, scarto |
| `sottoprocessi_trasformazioni` | id_sottoprocesso, tipo_output, prodotto, intermedio_output, scarto |

Una riga che corrisponde a una riga esistente la aggiorna (solo se cambia qualcosa), una riga nuova riceve l'id
successivo; righe ripetute nel foglio: vale l'ultima. Per cambiare un campo chiave (es. il prodotto di un'uscita)
si cancella la riga vecchia e se ne crea una nuova. La migrazione v10.5 (`db/migrazione_v10_5_trasformazioni_uniche.sql`)
impedisce nel database due trasformazioni con gli stessi campi chiave.

Capex e anno di costruzione (v10.9): il costo dell'impianto di trattamento si rivaluta all'anno di costruzione
con l'"Indice costo impianti" scelto nel menu (EDILIZIA di default); la quota d'uso attribuita al macrocomponente
(tempo × CRF) si riporta poi all'anno di trattamento con l'indice dei costi (ISTAT di default), così il capex
attribuito è in euro dello stesso anno di opex, gate fee e ricavi:

```
capex attribuito = capex impianto (anno di costruzione) × tempo × CRF × indice costi(trattamento) / indice costi(costruzione)
```

Con lo stesso indice per impianti e costi l'anno di costruzione cambia solo il costo dell'impianto mostrato;
con un indice degli impianti più alto, costruire più tardi aumenta anche la quota. Il tasso del CRF va inteso come
tasso reale. La card segnala un impianto costruito dopo l'anno di trattamento o un anno di trattamento oltre la
vita utile dell'impianto.

Sottoprocessi: capex con la stessa forma dei processi (€ per t/anno, taglia di riferimento, esponente di scala,
vita utile, tasso del CRF). La taglia dell'impianto del sottoprocesso si sceglie nella sua card; vuota = taglia di
riferimento oppure, senza taglia di riferimento, l'impianto che tratta l'intermedio nello stesso tempo
dell'impianto a monte.

Migrazioni v10.8 e v10.10: `db/migrazione_v10_8_prodotti_senza_crescita.sql` e
`db/migrazione_v10_10_intermedi_senza_crescita.sql` tolgono da `db_prodotti` e `db_intermedi` le colonne di
crescita del prezzo P1/P2, non usate nel calcolo.

Tabelle del database nella dashboard: le colonne si allargano o stringono trascinando il bordo destro
dell'intestazione (doppio clic = larghezza iniziale); "Adatta colonne" le fa entrare tutte nella larghezza della
pagina, "Larghezze iniziali" le ripristina. Le larghezze sono ricordate per tabella nel browser.

Migrazione v10.7 (campo di variazione del gate fee): `db/migrazione_v10_7_gate_fee_min_max.sql` aggiunge
`gate_fee_eur_ton_min` e `gate_fee_eur_ton_max` (vuoti = uguali al gate fee; vincolo minimo ≤ centrale ≤ massimo).
Il margine minimo usa ricavi minimi e gate fee minimo, il massimo ricavi massimi e gate fee massimo; nella
pagina del calcolo i tre valori si modificano per la singola simulazione.

Rivalutazione all'anno di trattamento (v10.6): costi (capex, opex, smaltimento), gate fee e ricavi sono espressi
all'anno di dismissione, che è l'anno in cui il macrocomponente viene trattato. I prezzi dei prodotti e degli
intermedi (del database o scritti a mano nella simulazione) sono prezzi di oggi e vengono rivalutati con lo
stesso indice dei costi scelto nel menu (ISTAT di default); lo stesso vale per il prezzo d'acquisto
dell'intermedio. Le colonne di crescita P1/P2 dei prodotti non sono usate nel calcolo.

## Composizione dei prodotti (v10.11)

Nel pannello "Schema del processo" del calcolo, accanto a "Esporta bilancio di massa", il pulsante
"Esporta composizione prodotti" scrive un file Excel per gli impianti e i macrocomponenti del calcolo
visualizzato (qualunque tipologia): per ogni prodotto e intermedio, come cambia la sua composizione al variare
del processo applicato. Per ogni macrocomponente si provano tutti i processi che lo trattano, non solo quello
scelto nel calcolo.
`backend/composizione_prodotti.py` applica a ogni macrocomponente TUTTI i processi della tipologia che lo
trattano e, per ogni intermedio prodotto, tutti i sottoprocessi che lo lavorano (ricorsivamente, fino a 4
livelli), con lo stesso bilancio per elemento del calcolo economico (`calc._bilancio`). Ogni combinazione
impianto × percorso (processo > intermedio > sottoprocesso …) × scenario di recupero dà una composizione del
prodotto in uscita (parte pura + impurità), scomposta in tre quote che sommano a 1:

| Quota | Significato |
|---|---|
| elemento principale | elemento di confronto di `db_prodotti`; se manca, quello indicato dal nome del prodotto (`Cu_…`, `…_Al`, rame, allumin…, acciaio/inox/ghisa = Fe, zinc… = Zn); altrimenti l'elemento noto con la frazione media pesata più alta (colonna `criterio_principale`) |
| altri elementi noti | contenuto estraneo noto |
| parte non nota | `n.d.` (materiale senza composizione o massa in uscita oltre quella disponibile) e `(residuo non allocato)` |

Per ogni prodotto (foglio Prodotti) e per ogni prodotto e percorso (foglio Percorsi) si danno minimo, massimo
(con impianto, percorso e scenario in cui si raggiungono) e media pesata sulla massa (scenario centrale); i fogli
Elementi ed Elementi_per_percorso danno lo stesso per i singoli elementi. Come nel calcolo economico, il
sottoprocesso riceve la parte pura dell'intermedio: le impurità dell'intermedio non passano a valle.

API: `POST /api/composizione-prodotti` con `{tipologia, id_imps, macro_componenti, per_impianto, dettaglio}`
(usato dalla pagina; elenchi vuoti = tutti gli impianti o macrocomponenti della tipologia) oppure
`GET /api/composizione-prodotti?tipologia=EOLICO&id_imps=A,B&macro_componente=…`. `per_impianto=false`: masse
sommate su tutti gli impianti; `dettaglio=true`: anche tutte le combinazioni in formato compatto. Il file è
scritto nel browser con SheetJS (`frontend/composizione.js`). Tempi in locale per un'intera tipologia: BESS
circa 2 s, eolico 4 s, fotovoltaico 12 s (1'039 impianti).

## Cruscotto territoriale

Nella sezione Calcolo economico il pulsante "Cruscotto" (tra "Da impianto" e "Intermedio acquistato")
apre il cruscotto del recupero: mappa della Puglia con selezione per provincia, cerchio o rettangolo,
metallo contenuto e recuperabile nel tempo per anno di dismissione, scenari minimo/medio/massimo,
dettaglio per macrocomponente, processo e impianto, esportazione XLSX.

I dati arrivano tutti dal database con `GET /api/cruscotto/dati` (`backend/cruscotto.py`); il calcolo
e i grafici sono in `frontend/cruscotto.js`, con le stesse regole di `MACTEE_Cruscotto_DB.html`. Gli
impianti con `fonte_coordinate = prova` hanno una posizione di prova e sulla mappa hanno il bordo tratteggiato.
`frontend/puglia_province.json`: confini provinciali semplificati (ISTAT); `frontend/vendor/xlsx.full.min.js`:
SheetJS 0.18.5 per l'esportazione, caricato solo quando serve.
