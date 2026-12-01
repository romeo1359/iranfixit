(function(){
  'use strict';
  const escapeHtml=value=>String(value??'').replace(/[&<>"]/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[ch]));
  function init(root){
    if(root.dataset.ajaxReady==='1')return;root.dataset.ajaxReady='1';
    const input=root.querySelector('[data-ajax-input]'),value=root.querySelector('[data-ajax-value]'),results=root.querySelector('[data-ajax-results]');
    if(!input||!value||!results)return;
    let timer=null,controller=null,rows=[],active=-1;
    const close=()=>{results.hidden=true;active=-1;};
    const choose=row=>{input.value=row.text||'';value.value=row.id||'';close();input.dispatchEvent(new CustomEvent('ajax:select',{bubbles:true,detail:row}));root.dispatchEvent(new CustomEvent('ajax-combobox:selected',{bubbles:true,detail:row}));};
    const render=()=>{results.innerHTML=rows.length?rows.map((row,i)=>`<button type="button" class="ajax-result${i===active?' active':''}" data-index="${i}"><b>${escapeHtml(row.text)}</b>${row.code?`<small>${escapeHtml(row.code)}</small>`:''}</button>`).join(''):'<div class="ajax-empty">نتیجه‌ای پیدا نشد.</div>';results.hidden=false;results.querySelectorAll('[data-index]').forEach(btn=>btn.addEventListener('mousedown',e=>{e.preventDefault();choose(rows[Number(btn.dataset.index)]);}));};
    const search=async()=>{const q=input.value.trim();value.value='';controller?.abort();controller=new AbortController();results.innerHTML='<div class="ajax-empty">در حال جست‌وجو…</div>';results.hidden=false;try{const params=new URLSearchParams({q});const brandSelector=root.dataset.extraBrand,modelSelector=root.dataset.extraModel;if(brandSelector){const v=document.querySelector(brandSelector)?.value||'';if(v)params.set('brand',v);}if(modelSelector){const v=document.querySelector(modelSelector)?.value||'';if(v)params.set('model',v);}const sep=root.dataset.url.includes('?')?'&':'?';const r=await fetch(root.dataset.url+sep+params.toString(),{headers:{Accept:'application/json'},signal:controller.signal,cache:'no-store'});const d=await r.json();rows=Array.isArray(d.results)?d.results:[];active=-1;render();}catch(e){if(e.name!=='AbortError'){rows=[];results.innerHTML='<div class="ajax-empty">خطا در دریافت فهرست</div>';}}};
    input.addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(search,220);});
    input.addEventListener('focus',search);
    input.addEventListener('keydown',e=>{if(results.hidden)return;if(e.key==='ArrowDown'){e.preventDefault();active=Math.min(active+1,rows.length-1);render();}else if(e.key==='ArrowUp'){e.preventDefault();active=Math.max(active-1,0);render();}else if(e.key==='Enter'&&active>=0){e.preventDefault();choose(rows[active]);}else if(e.key==='Escape')close();});
    document.addEventListener('mousedown',e=>{if(!root.contains(e.target))close();});
  }
  function start(){if(!document.getElementById('ifx-ajax-combobox-style')){const style=document.createElement('style');style.id='ifx-ajax-combobox-style';style.textContent='.ajax-combobox{position:relative}.ajax-results{position:absolute;z-index:1200;top:calc(100% - 2px);right:0;left:0;max-height:260px;overflow:auto;background:var(--surface,#fff);border:1px solid var(--line,#dbe3ee);border-radius:13px;box-shadow:0 18px 45px rgba(15,23,42,.16);padding:6px}.ajax-result{width:100%;border:0;background:transparent;color:var(--text);display:flex;align-items:center;justify-content:space-between;gap:8px;text-align:right;padding:9px;border-radius:9px;font:inherit;cursor:pointer}.ajax-result:hover,.ajax-result.active{background:var(--surface-2,#f5f7fb)}.ajax-result small,.ajax-empty{color:var(--muted);padding:8px}.ajax-empty{text-align:center}';document.head.appendChild(style);}document.querySelectorAll('[data-ajax-combobox]').forEach(init);}
  document.readyState==='loading'?document.addEventListener('DOMContentLoaded',start):start();
})();
