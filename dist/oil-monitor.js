/* Independent oil viewer; no strategy signals, orders or backtest. */
(function(root){
  'use strict';
  const validDate=s=>typeof s==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(s)&&!Number.isNaN(Date.parse(s));
  const validPrice=n=>typeof n==='number'&&Number.isFinite(n)&&n>0;
  const good=r=>validPrice(r.dubai_close)&&validPrice(r.wti_close)&&/^\d{4}-\d{2}$/.test(r.dubai_contract||'')&&/^C\d{2}\/JPY$/.test(r.wti_contract||'');
  const same=(a,b)=>good(a)&&good(b)&&a.dubai_contract===b.dubai_contract&&a.wti_contract===b.wti_contract&&a.time_basis===b.time_basis;
  const spread=(r,n)=>good(r)?50*r.dubai_close-100*n*r.wti_close:null;
  function prepare(rows,n,period,contract='all'){
    let window=[], prev=null;
    return rows.map(r=>{
      const visible=good(r)&&(contract==='all'||r.dubai_contract===contract);
      const connected=visible&&prev&&same(prev,r)&&(contract==='all'||prev.dubai_contract===contract);
      if(!connected)window=[];
      const s=visible?spread(r,n):null;
      if(visible){window.push(s);if(window.length>period)window.shift();}
      let ma=null,sd=null,z=null,change=connected?s-spread(prev,n):null;
      if(window.length===period){ma=window.reduce((a,b)=>a+b,0)/period;sd=Math.sqrt(window.reduce((a,b)=>a+(b-ma)**2,0)/period);z=sd>0?(s-ma)/sd:null;}
      prev=r;
      return {...r,s,connected:!!connected,ma,sd,z,change,upper1:ma===null?null:ma+sd,lower1:ma===null?null:ma-sd,upper2:ma===null?null:ma+2*sd,lower2:ma===null?null:ma-2*sd};
    });
  }
  function validate(p){
    if(p.schema_version!==1||!Array.isArray(p.rows)||!p.rows.length)throw Error('原油データ形式が不正');
    let last='';
    for(const r of p.rows){
      if(!validDate(r.date)||r.date<=last||!/^C\d{2}\/JPY$/.test(r.wti_contract||'')||!validPrice(r.wti_close)||typeof r.time_basis!=='string')throw Error('原油データの日付・WTI価格が不正');
      if(r.dubai_close!==null&&(!good(r)||!validDate(r.report_date)||r.report_date!==new Date(Date.parse(r.date+'T00:00:00Z')+86400000).toISOString().slice(0,10)))throw Error('ドバイ価格・限月・報道日の整合性エラー');
      last=r.date;
    }
    if(p.data_date!==p.rows.filter(good).at(-1)?.date||p.latest_wti_date!==p.rows.at(-1).date)throw Error('最終データ日の整合性エラー');
    return p;
  }
  const math={good,same,spread,prepare,validate};
  if(typeof module==='object'&&module.exports){module.exports=math;return;}
  const section=document.getElementById('oil-chart');
  if(!section)return;
  const nf=new Intl.NumberFormat('ja-JP',{maximumFractionDigits:0}), number=v=>Number.isFinite(v)?nf.format(v):'—';
  const signed=(v,d=0)=>Number.isFinite(v)?(v>0?'+':'')+v.toLocaleString('ja-JP',{minimumFractionDigits:d,maximumFractionDigits:d}):'—';
  const safe=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const sourceURL=(s,host)=>{try{const u=new URL(s);return u.protocol==='https:'&&u.hostname===host?s:null;}catch{return null;}};
  const sel={ratio:7,period:5,range:0,contract:'all',bands:true};
  let payload=null,activeRows=[],chosen=0,error='',busy=false;
  section.innerHTML=`
    <div class="sectionhead"><div><div class="titleline"><h2>原油サヤチャート</h2></div><p class="formula">ドバイ原油先物（TOCOM） × WTI原油ETF（くりっく株365）</p></div><div class="tools"><button type="button" id="oil-reload">データ再読み込み</button></div></div>
    <div id="oil-status" role="status" aria-live="polite" class="oil-status">データ読み込み中…</div>
    <div class="card oil-settings"><label>枚数比率 <select id="oil-ratio"><option value="5">1：5</option><option value="6">1：6</option><option value="7" selected>1：7</option></select></label><label>ドバイ限月 <select id="oil-contract"><option value="all">代表限月（全期間）</option></select></label><label>平均期間 <select id="oil-period"><option value="5" selected>5営業日</option><option value="10">10営業日</option><option value="20">20営業日</option></select></label><label class="band-toggle"><input id="oil-bands" type="checkbox" checked>±1σ / ±2σ</label><p id="oil-formula" class="formula"></p></div>
    <div class="metrics oil-metrics" id="oil-metrics"></div>
    <div class="card oil-card"><div class="cardhead"><h3>サヤ推移（1セット・円）</h3><div class="ranges" id="oil-ranges" aria-label="表示期間"><button data-oil-days="30" aria-pressed="false">30日</button><button data-oil-days="60" aria-pressed="false">60日</button><button data-oil-days="0" aria-pressed="true" class="active">全期間</button></div></div>
    <div class="legend oil-legend"><span><i style="background:#236fbd"></i>サヤ</span><span><i style="background:#26975d"></i>移動平均</span><span><i style="background:#c19e69"></i>±1σ</span><span><i style="background:#8d83c1"></i>±2σ</span></div>
    <div class="oil-canvas-wrap"><canvas id="oil-canvas" tabindex="0" aria-label="原油の円換算サヤ推移。左右キーでデータ日を選択できます。" role="img"></canvas></div>
    <div class="oil-readout" id="oil-readout" aria-live="polite"></div><p class="band-note">ドバイ限月・WTI年限・終了時刻区分が変わった日、または片脚データがない日は線と移動平均をリセットします。夏時間は終値に約1時間差、冬時間は原則同じ翌6時。短縮取引や最終約定時刻の差はあり得ます。</p></div>
    <div class="card oil-table"><div class="cardhead"><h3>直近の価格・サヤ</h3><button id="oil-csv" type="button">CSV書き出し</button></div><div class="tablewrap"><table><thead><tr><th>取引日</th><th>ドバイ限月</th><th>ドバイ終値</th><th>WTI終値</th><th>サヤ（円）</th><th>Z</th></tr></thead><tbody id="oil-rows"></tbody></table></div>
    <p class="help">日付はWTI（TFX）の取引日。ドバイは翌暦日朝6時の夜間引け報道・代表限月。鎖状の連続調整価格ではなく、実際の限月別価格を表示する監視用チャートです。売買シグナル・自動注文・バックテストはありません。</p><div class="oil-sources" id="oil-sources"></div></div>`;
  const $=id=>document.getElementById(id);
  const canvas=$('oil-canvas');
  function status(){
    const el=$('oil-status');
    if(!payload){el.className='oil-status bad';el.textContent=error||'原油データ確認中…';return;}
    const newest=payload.latest_wti_date, date=payload.data_date;
    const now=new Date(), today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Tokyo',year:'numeric',month:'2-digit',day:'2-digit'}).format(now);
    const jstHour=Number(new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Tokyo',hour:'2-digit',hourCycle:'h23'}).format(now));
    const expected=new Date(Date.parse(today+'T00:00:00Z')-86400000);while([0,6].includes(expected.getUTCDay()))expected.setUTCDate(expected.getUTCDate()-1);
    const late=jstHour>=14&&newest<expected.toISOString().slice(0,10);
    const age=(Date.parse(today)-Date.parse(newest))/86400000;
    const old=Number.isFinite(age)&&age>4;
    const healthy=!error&&!old&&!late&&date===newest&&['UPDATED','NO_NEW_DATA'].includes(payload.status);
    el.className='oil-status '+(healthy?'ok':'bad');
    el.textContent=(healthy?'確認済み日足':'保存済み価格／更新確認待ち')+'　ペア最終日 '+date+'　WTI最終日 '+newest+
      (payload.last_attempt_at?'　最終確認 '+payload.last_attempt_at.replace('T',' ').slice(0,16)+' JST':'')+
      (error?'　'+error:payload.error?'　'+payload.error:old?'　最終価格が4暦日より古いです。':late?'　前営業日相当の価格は未確認（休場の場合あり）。':'');
  }
  const metric=(label,value,sub)=>`<div class="metric"><div class="label">${safe(label)}</div><div class="value">${safe(value)}</div><div class="sub">${safe(sub)}</div></div>`;
  function render(){
    status();if(!payload)return;
    const rows=prepare(payload.rows,sel.ratio,sel.period,sel.contract);
    const goodRows=rows.filter(r=>Number.isFinite(r.s)), latest=goodRows.at(-1);
    $('oil-formula').textContent='サヤ = ドバイ終値 × 50 − WTI終値 × 100 × '+sel.ratio+'（円）　拡大：この枚数比率でドバイの相対的な強さ';
    $('oil-metrics').innerHTML=latest?
      metric('最新サヤ',signed(latest.s)+' 円',latest.date+' ｜ '+latest.dubai_contract+' 限')+
      metric('前回比（同限月）',signed(latest.change)+' 円',latest.change===null?'限月変更 / 欠損後':'連続する比較日')+
      metric('ドバイ / WTI',number(latest.dubai_close)+' / '+number(latest.wti_close),'ドバイ '+latest.dubai_contract+' ｜ '+latest.wti_contract)+
      metric('Zスコア',signed(latest.z,2),latest.ma===null?'同限月 '+sel.period+'営業日必要':'平均 '+number(latest.ma)+' 円'):'';
    const first=goodRows[0]?.date,last=latest?.date;
    activeRows=sel.contract==='all'?rows:rows.filter(r=>r.date>=first&&r.date<=last);
    if(sel.range)activeRows=activeRows.slice(-sel.range);
    chosen=Math.max(0,activeRows.map(r=>r.s!==null).lastIndexOf(true));
    $('oil-rows').innerHTML=rows.filter(r=>sel.contract==='all'||r.dubai_contract===sel.contract).slice(-12).reverse().map(r=>`<tr><td>${safe(r.date)}</td><td>${safe(r.dubai_contract||'欠損')}</td><td>${number(r.dubai_close)}</td><td>${number(r.wti_close)}</td><td>${signed(r.s)}</td><td>${signed(r.z,2)}</td></tr>`).join('');
    const du=sourceURL(latest?.dubai_source,'fu.minkabu.jp');
    $('oil-sources').innerHTML='出典：<a href="https://www.tfx.co.jp/historical/cfd/" target="_blank" rel="noopener">TFX公式・終値</a> ｜ '+(du?`<a href="${safe(du)}" target="_blank" rel="noopener">ドバイ夜間引け報道（${safe(latest.report_date)}）</a>`:'<a href="https://fu.minkabu.jp/news?category=commodity" target="_blank" rel="noopener">みんかぶ先物・商品ニュース</a>')+' ｜ <a href="https://www.jpx.co.jp/derivatives/products/energy/platts-dubai-futures/01.html" target="_blank" rel="noopener">TOCOM商品仕様</a>';
    draw();
  }
  function readout(i){
    const r=activeRows[i];if(!r){$('oil-readout').textContent='表示できるデータがありません。';return;}
    $('oil-readout').textContent=r.date+'　限月 '+(r.dubai_contract||'欠損')+'　サヤ '+signed(r.s)+' 円　ドバイ '+number(r.dubai_close)+'　WTI '+number(r.wti_close)+'　'+sel.period+'MA '+number(r.ma)+'　Z '+signed(r.z,2)+'　'+r.time_basis;
  }
  function draw(){
    const width=canvas.clientWidth,h=canvas.clientHeight,dpr=window.devicePixelRatio||1;if(!width||!h)return;
    canvas.width=Math.round(width*dpr);canvas.height=Math.round(h*dpr);
    const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);
    const pts=activeRows, left=width<500?65:85,right=width-15, top=16,bottom=h-35;
    const vals=pts.flatMap(r=>[r.s,r.ma,...(sel.bands?[r.lower2,r.upper2]:[])]).filter(Number.isFinite);
    if(!vals.length){ctx.fillStyle='#63768a';ctx.font='14px system-ui';ctx.fillText('データなし',left,top+20);readout(-1);return;}
    let min=Math.min(...vals,0),max=Math.max(...vals,0),pad=(max-min)*.08||100;min-=pad;max+=pad;
    const x=i=>left+(right-left)*i/Math.max(1,pts.length-1),y=v=>bottom-(bottom-top)*(v-min)/(max-min);
    ctx.font='11px system-ui';ctx.textAlign='right';ctx.fillStyle='#64778a';ctx.strokeStyle='#e2e9f0';ctx.lineWidth=1;
    for(let i=0;i<=4;i++){const v=min+(max-min)*i/4;ctx.beginPath();ctx.moveTo(left,y(v));ctx.lineTo(right,y(v));ctx.stroke();ctx.fillText(number(v),left-7,y(v)+4);}
    ctx.strokeStyle='#9eabb7';ctx.setLineDash([3,4]);ctx.beginPath();ctx.moveTo(left,y(0));ctx.lineTo(right,y(0));ctx.stroke();ctx.setLineDash([]);
    const ticks=Math.min(width<500?3:6,pts.length);ctx.textAlign='center';
    for(let i=0;i<ticks;i++){let n=Math.round(i*(pts.length-1)/Math.max(1,ticks-1));ctx.fillText(pts[n].date.slice(5),x(n),h-10);}
    function line(key,color,weight,dash=[]){
      ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=weight;ctx.setLineDash(dash);ctx.beginPath();let prev=null;
      pts.forEach((r,i)=>{let v=r[key];if(!Number.isFinite(v)){prev=null;return;}if(prev!==null&&r.connected)ctx.lineTo(x(i),y(v));else ctx.moveTo(x(i),y(v));prev=i;});ctx.stroke();ctx.setLineDash([]);
    }
    if(sel.bands){line('upper2','#8d83c1',1,[4,4]);line('lower2','#8d83c1',1,[4,4]);line('upper1','#c19e69',1,[3,3]);line('lower1','#c19e69',1,[3,3]);}
    line('ma','#26975d',1.6);line('s','#236fbd',2.3);
    ctx.fillStyle='#236fbd';
    pts.forEach((r,i)=>{if(Number.isFinite(r.s)){ctx.beginPath();ctx.arc(x(i),y(r.s),i===chosen?4:2.1,0,Math.PI*2);ctx.fill();}});
    const r=pts[chosen];if(r){ctx.strokeStyle='#8394a4';ctx.setLineDash([2,4]);ctx.beginPath();ctx.moveTo(x(chosen),top);ctx.lineTo(x(chosen),bottom);ctx.stroke();ctx.setLineDash([]);}readout(chosen);
    canvas.onpointermove=e=>{const rect=canvas.getBoundingClientRect();const i=Math.round((e.clientX-rect.left-left)/(right-left)*Math.max(1,pts.length-1));if(i>=0&&i<pts.length&&i!==chosen){chosen=i;draw();}};
  }
  async function load(){
    if(busy)return;busy=true;try{
      const r=await fetch('./oil-data.json',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);const fresh=validate(await r.json());payload=fresh;error='';
      const opt=$('oil-contract');const contracts=[...new Set(payload.rows.filter(good).map(r=>r.dubai_contract))].sort();
      opt.innerHTML='<option value="all">代表限月（全期間）</option>'+contracts.map(c=>`<option value="${safe(c)}">${safe(c)} 限</option>`).join('');
      if(sel.contract!=='all'&&!contracts.includes(sel.contract))sel.contract='all';opt.value=sel.contract;render();
    }catch(e){error='原油データ取得失敗：'+e.message;status();}finally{busy=false;}
  }
  for(const [id,key] of [['oil-ratio','ratio'],['oil-period','period'],['oil-contract','contract'],['oil-bands','bands']]){
    $(id).addEventListener('change',e=>{sel[key]=key==='contract'?e.target.value:key==='bands'?e.target.checked:Number(e.target.value);render();});
  }
  $('oil-ranges').addEventListener('click',e=>{const b=e.target.closest('[data-oil-days]');if(!b)return;sel.range=Number(b.dataset.oilDays);for(const el of $('oil-ranges').querySelectorAll('button')){const a=el===b;el.classList.toggle('active',a);el.setAttribute('aria-pressed',a);}render();});
  canvas.addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight'].includes(e.key))return;e.preventDefault();chosen=Math.max(0,Math.min(activeRows.length-1,chosen+(e.key==='ArrowRight'?1:-1)));draw();});
  $('oil-reload').addEventListener('click',load);
  if(typeof ResizeObserver!=='undefined')new ResizeObserver(()=>draw()).observe(canvas);
  $('oil-csv').addEventListener('click',()=>{if(!payload)return;const keys=['date','dubai_contract','dubai_close','wti_contract','wti_close','s','ma','z','dubai_source','wti_source'];const rows=prepare(payload.rows,sel.ratio,sel.period,sel.contract);const data=keys.join(',')+'\n'+rows.map(r=>keys.map(k=>r[k]??'').join(',')).join('\n');const url=URL.createObjectURL(new Blob(['\ufeff'+data],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='oil-spread-1x'+sel.ratio+'-'+payload.data_date+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)load();});setInterval(load,5*60000);load();
})(typeof globalThis!=='undefined'?globalThis:this);
