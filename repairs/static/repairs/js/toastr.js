(function(){
  'use strict';
  if(window.__IFX_TOAST_LOADED__)return;
  window.__IFX_TOAST_LOADED__=true;
  const labels={success:'\u0639\u0645\u0644\u06cc\u0627\u062a \u0645\u0648\u0641\u0642',error:'\u062e\u0637\u0627',warning:'\u062a\u0648\u062c\u0647',info:'\u0627\u0637\u0644\u0627\u0639 \u0631\u0633\u0627\u0646\u06cc'};
  const icons={success:'OK',error:'!',warning:'!',info:'i'};
  function escapeHtml(value){const div=document.createElement('div');div.textContent=String(value||'');return div.innerHTML}
  function region(){let el=document.querySelector('.ifx-toast-region');if(!el){el=document.createElement('div');el.className='ifx-toast-region';el.setAttribute('role','region');el.setAttribute('aria-label','notifications');document.body.appendChild(el)}return el}
  function toast(message,type='info',options={}){
    type=['success','error','warning','info'].includes(type)?type:'info';
    const duration=Number(options.duration)||(type==='error'?7000:5000);
    const el=document.createElement('article');
    el.className=`ifx-toast ${type}`;
    el.setAttribute('role',type==='error'?'alert':'status');
    el.style.setProperty('--toast-duration',duration+'ms');
    el.innerHTML=`<span class="ifx-toast-icon" aria-hidden="true">${icons[type]}</span><div class="ifx-toast-copy"><b>${escapeHtml(options.title||labels[type])}</b><p></p></div><button class="ifx-toast-close" type="button" aria-label="close">&times;</button><span class="ifx-toast-progress"></span>`;
    el.querySelector('p').textContent=String(message||'');
    const close=()=>{if(el.classList.contains('is-leaving'))return;el.classList.add('is-leaving');setTimeout(()=>el.remove(),230)};
    el.querySelector('button').addEventListener('click',close);
    region().appendChild(el);
    setTimeout(close,duration);
    return el;
  }
  function confirmDialog(message,options={}){
    return new Promise(resolve=>{
      const layer=document.createElement('div');
      layer.className='ifx-confirm-layer';
      layer.innerHTML=`<section class="ifx-confirm-card" role="alertdialog" aria-modal="true" aria-labelledby="ifxConfirmTitle"><div class="ifx-confirm-icon" aria-hidden="true">!</div><h2 id="ifxConfirmTitle">${escapeHtml(options.title||'\u062a\u0627\u06cc\u06cc\u062f \u0639\u0645\u0644\u06cc\u0627\u062a')}</h2><p></p><div class="ifx-confirm-actions"><button type="button" data-cancel>${escapeHtml(options.cancelText||'\u0627\u0646\u0635\u0631\u0627\u0641')}</button><button class="danger" type="button" data-accept>${escapeHtml(options.acceptText||'\u0628\u0644\u0647')}</button></div></section>`;
      layer.querySelector('p').textContent=String(message||'\u0622\u06cc\u0627 \u0645\u0637\u0645\u0626\u0646 \u0647\u0633\u062a\u06cc\u062f\u061f');
      const done=value=>{document.removeEventListener('keydown',keyHandler);layer.remove();resolve(value)};
      const keyHandler=e=>{if(e.key==='Escape')done(false)};
      layer.querySelector('[data-cancel]').addEventListener('click',()=>done(false));
      layer.querySelector('[data-accept]').addEventListener('click',()=>done(true));
      layer.addEventListener('click',e=>{if(e.target===layer)done(false)});
      document.addEventListener('keydown',keyHandler);
      document.body.appendChild(layer);
      layer.querySelector('[data-cancel]').focus();
    });
  }
  window.ifxToast={show:toast,success:(m,o)=>toast(m,'success',o),error:(m,o)=>toast(m,'error',o),warning:(m,o)=>toast(m,'warning',o),info:(m,o)=>toast(m,'info',o),confirm:confirmDialog};
  window.toastr=window.ifxToast;
  document.addEventListener('DOMContentLoaded',()=>{
    document.querySelectorAll('form[onsubmit*="confirm("],button[onclick*="confirm("],a[onclick*="confirm("]').forEach(el=>{
      const source=el.getAttribute('onsubmit')||el.getAttribute('onclick')||'';
      const match=source.match(/confirm\(\s*['"]([^'"]+)['"]\s*\)/);
      if(!match)return;
      el.dataset.confirm=match[1];
      el.removeAttribute(el.hasAttribute('onsubmit')?'onsubmit':'onclick');
    });
    document.querySelectorAll('[data-toastr-message]').forEach(el=>{toast(el.textContent.trim(),el.dataset.level||'info');el.remove()});
    document.addEventListener('submit',async e=>{const form=e.target.closest('form[data-confirm]');if(!form||form.dataset.confirmed==='1')return;e.preventDefault();if(await confirmDialog(form.dataset.confirm)){form.dataset.confirmed='1';form.requestSubmit(e.submitter||undefined)}},true);
    document.addEventListener('click',async e=>{const trigger=e.target.closest('[data-confirm]:not(form)');if(!trigger||trigger.closest('form[data-confirm]'))return;e.preventDefault();if(await confirmDialog(trigger.dataset.confirm)){if(trigger.form){trigger.form.dataset.confirmed='1';trigger.form.requestSubmit(trigger)}else if(trigger.href){location.href=trigger.href}}},true);
  });
})();
