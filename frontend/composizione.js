/* Esportazione "Composizione prodotti" (pulsante accanto a "Esporta bilancio di massa").
   Usa gli impianti e i macrocomponenti del calcolo economico visualizzato (lastCalc / lastCalcBody di
   index.html) e chiede POST /api/composizione-prodotti (backend/composizione_prodotti.py): per ogni
   macrocomponente si provano TUTTI i processi che lo trattano, non solo quello scelto nel calcolo.
   Per ogni prodotto e intermedio, minimo e massimo su impianti x
   percorsi (processo -> intermedio -> sottoprocesso ...) x scenari di recupero della quota dell'elemento
   principale, degli altri elementi noti (contenuto estraneo), della parte non nota, delle impurita' e
   dei singoli elementi. Il file Excel e' scritto nel browser con SheetJS. Espone solo window.Composizione. */
(function(){
"use strict";

function caricaXLSX(){
  if(window.XLSX) return Promise.resolve();
  return new Promise((ok,ko)=>{ const sc=document.createElement('script'); sc.src='/assets/vendor/xlsx.full.min.js'; sc.onload=ok; sc.onerror=()=>ko(new Error('SheetJS non caricato')); document.head.appendChild(sc); });
}

async function leggi(tipologia, id_imps, macro_componenti){
  const r=await fetch('/api/composizione-prodotti',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({tipologia, id_imps, macro_componenti, per_impianto:true})});
  if(!r.ok) throw new Error((await r.json().catch(()=>({}))).detail||r.statusText);
  return r.json();
}

// calcolo visualizzato: variabili globali di index.html (let al livello dello script)
function calcoloCorrente(){
  const calc=(typeof lastCalc!=='undefined')?lastCalc:null, body=(typeof lastCalcBody!=='undefined')?lastCalcBody:null;
  if(!calc||!body||!calc.tipologia) return null;
  const id_imps=(body.id_imps&&body.id_imps.length)?body.id_imps:(calc.impianti||[]).map(i=>i.id_imp);
  const macro=[...new Set((body.componenti||[]).map(c=>c.macro_componente))];
  return {tipologia:calc.tipologia, id_imps, macro, nomi:(calc.impianti||[]).map(i=>i.nome)};
}

const r6=v=>v==null?null:Math.round(v*1e6)/1e6;
const q3=(r,k,l)=>r[k]?{[l+' min']:r6(r[k].min),[l+' media pesata']:r6(r[k].media_pesata),[l+' max']:r6(r[k].max)}:{};
const dove=(r,k,l)=>r[k]?{['min '+l+' (impianto | percorso | scenario)']:[r[k].dove_min.impianto,r[k].dove_min.percorso,r[k].dove_min.scenario].join(' | '),
  ['max '+l+' (impianto | percorso | scenario)']:[r[k].dove_max.impianto,r[k].dove_max.percorso,r[k].dove_max.scenario].join(' | ')}:{};
const base=(t,r)=>({tipologia:t,tipo:r.tipo,codice:r.codice,nome:r.nome,formula_chimica:r.formula_chimica,
  elemento_principale:r.elemento_principale,criterio_principale:r.criterio_principale,
  ...q3(r,'quota_principale','principale'),...q3(r,'quota_altri_elementi','altri elementi'),
  ...q3(r,'quota_non_nota','non nota'),...q3(r,'quota_impurita','impurita'),
  n_impianti:r.n_impianti,n_combinazioni:r.n_combinazioni,massa_t_centrale:r6(r.massa_kg_centrale/1000)});

async function esporta(btn){
  const testo=btn?btn.textContent:''; if(btn) btn.disabled=true;
  try{
    await caricaXLSX();
    const sel=calcoloCorrente();
    if(!sel||!sel.id_imps.length||!sel.macro.length) throw new Error('esegui prima un calcolo');
    const tip=[sel.tipologia];
    const prod=[], perc=[], el=[], elp=[], proc=[], info=[];
    for(let i=0;i<tip.length;i++){
      const t=tip[i];
      if(btn) btn.textContent='Calcolo della composizione…';
      const d=await leggi(t, sel.id_imps, sel.macro);
      info.push(['Tipologia',t],
        ['Impianti',`${d.n_impianti}: ${sel.nomi.slice(0,40).join(', ')}${sel.nomi.length>40?' …':''}`],
        ['Macrocomponenti',sel.macro.join(' ; ')],
        ['Processi provati',`${d.processi.length}: tutti quelli dei macrocomponenti, non solo quelli scelti nel calcolo`],
        ['N. combinazioni',d.n_voci]);
      for(const r of d.per_prodotto){
        prod.push({...base(t,r),percorsi:r.percorsi.join(' ; '),...dove(r,'quota_altri_elementi','altri elementi'),...dove(r,'quota_non_nota','non nota')});
        for(const e of r.elementi) el.push({tipologia:t,tipo:r.tipo,codice:r.codice,elemento:e.elemento,min:r6(e.min),media_pesata:r6(e.media_pesata),max:r6(e.max)});
      }
      for(const r of d.per_percorso){
        perc.push({percorso:r.percorso,macro_componenti:r.macro_componenti.join(' ; '),...base(t,r),
          ...dove(r,'quota_altri_elementi','altri elementi'),...dove(r,'quota_non_nota','non nota')});
        for(const e of r.elementi) elp.push({tipologia:t,tipo:r.tipo,codice:r.codice,percorso:r.percorso,elemento:e.elemento,min:r6(e.min),media_pesata:r6(e.media_pesata),max:r6(e.max)});
      }
      for(const p of d.processi) proc.push({tipologia:t,...p});
    }
    const wb=XLSX.utils.book_new();
    const add=(rows,nome,larg)=>{ const ws=XLSX.utils.json_to_sheet(rows); if(rows.length){ ws['!cols']=Object.keys(rows[0]).map(k=>({wch:larg[k]||Math.max(10,Math.min(k.length+2,26))})); ws['!autofilter']={ref:ws['!ref']}; } XLSX.utils.book_append_sheet(wb,ws,nome); };
    const L={codice:28,nome:40,percorso:60,percorsi:60,macro_componenti:40};
    add(prod,'Prodotti',L); add(perc,'Percorsi',L); add(el,'Elementi',L); add(elp,'Elementi_per_percorso',L); add(proc,'Processi',{macro_componente:40,tecnica:40});
    const note=[['Contenuto','Composizione dei prodotti e degli intermedi al variare del processo (MACTEE, composizione_prodotti.py), per gli impianti e i macrocomponenti del calcolo economico visualizzato.'],
      ...info,
      ['Combinazioni','impianto × percorso × prodotto × scenario di recupero (min, centrale, max); ogni impianto è calcolato da solo'],
      ['Percorso','processo > intermedio > sottoprocesso (> intermedio > sottoprocesso ...): una riga per ogni alternativa'],
      ['Quote','frazioni in massa sul prodotto in uscita (parte pura + impurità); principale + altri elementi + non nota = 1'],
      ['Elemento principale','elemento di confronto di db_prodotti; se manca, quello indicato dal nome del prodotto (Cu_..., rame, allumin..., acciaio/inox/ghisa = Fe, zinc... = Zn); altrimenti l\'elemento noto con la frazione media pesata più alta (colonna criterio_principale)'],
      ['Altri elementi','elementi noti diversi dal principale: contenuto estraneo noto'],
      ['Parte non nota','n.d. (materiale senza composizione, o massa in uscita oltre quella disponibile) e "(residuo non allocato)" del catalogo materiali'],
      ['Media pesata','media sulla massa, scenario centrale'],
      ['Prodotti','foglio Prodotti: range su tutti i percorsi; foglio Percorsi: range per percorso, al variare di impianto e scenario'],
      ['Sottoprocessi','come nel calcolo economico, il sottoprocesso riceve la parte pura dell\'intermedio: le impurità dell\'intermedio non passano a valle'],
      ['Generato',new Date().toLocaleString('it-IT')]];
    const ws=XLSX.utils.aoa_to_sheet([['Voce','Descrizione'],...note]); ws['!cols']=[{wch:22},{wch:130}]; XLSX.utils.book_append_sheet(wb,ws,'Note');
    const z=n=>String(n).padStart(2,'0'), d=new Date();
    XLSX.writeFile(wb,`Composizione_prodotti_${tip[0]}_${d.getFullYear()}${z(d.getMonth()+1)}${z(d.getDate())}_${z(d.getHours())}${z(d.getMinutes())}.xlsx`);
  }catch(e){ alert('Esportazione della composizione non riuscita: '+e.message); }
  finally{ if(btn){ btn.disabled=false; btn.textContent=testo; } }
}
window.Composizione={esporta};
})();
