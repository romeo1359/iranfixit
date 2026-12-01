document.addEventListener('DOMContentLoaded',function(){
  if(window.lucide)window.lucide.createIcons();
  const faDigits='۰۱۲۳۴۵۶۷۸۹';
  const arDigits='٠١٢٣٤٥٦٧٨٩';
  const toEnDigits=(value)=>String(value||'').replace(/[۰-۹]/g,d=>faDigits.indexOf(d)).replace(/[٠-٩]/g,d=>arDigits.indexOf(d));
  const formatMoneyValue=(raw)=>{const digits=toEnDigits(raw).replace(/\D/g,'');return digits?Number(digits).toLocaleString('fa-IR'):''};
  document.querySelectorAll('input.money-input,input[name*="amount"],input[name*="price"],input[name*="toman"],input[data-money-input="true"]').forEach(input=>{
    if(input.type==='hidden')return;
    input.addEventListener('input',()=>{input.value=formatMoneyValue(input.value)});
    if(input.value)input.value=formatMoneyValue(input.value);
  });

  document.addEventListener('keydown',function(e){if(e.key==='Escape')document.querySelectorAll('.sa-modal.open').forEach(x=>x.classList.remove('open'))});
  document.querySelectorAll('[data-modal-open]').forEach(btn=>btn.addEventListener('click',function(){document.getElementById(this.dataset.modalOpen)?.classList.add('open')}));
  document.querySelectorAll('[data-modal-close]').forEach(btn=>btn.addEventListener('click',function(){this.closest('.sa-modal')?.classList.remove('open')}));
  document.querySelectorAll('.sa-modal').forEach(modal=>modal.addEventListener('click',function(e){if(e.target===modal)modal.classList.remove('open')}));
  document.querySelectorAll('[data-confirm]').forEach(el=>el.addEventListener('click',function(e){if(!confirm(this.dataset.confirm||'آیا مطمئن هستید؟'))e.preventDefault()}));
});

// v27.0.11: filter a large admin menu without navigating away.
document.addEventListener('DOMContentLoaded',function(){
  const input=document.getElementById('saNavSearch');
  if(!input)return;
  const normalize=value=>String(value||'').toLocaleLowerCase('fa').normalize('NFKC').replace(/[ي]/g,'ی').replace(/[ك]/g,'ک').replace(/[\s‌_-]+/g,' ');
  input.addEventListener('input',()=>{
    const query=normalize(input.value).trim();
    document.querySelectorAll('.sa-nav-direct').forEach(link=>link.classList.toggle('nav-filter-hidden',Boolean(query)&&!normalize(link.textContent).includes(query)));
    document.querySelectorAll('[data-nav-section]').forEach(section=>{
      let matched=!query;
      section.querySelectorAll('.sa-nav-panel a').forEach(link=>{const hit=!query||normalize(link.textContent).includes(query);link.hidden=!hit;if(hit)matched=true;});
      if(query&&normalize(section.querySelector('.sa-nav-toggle')?.textContent).includes(query)){matched=true;section.querySelectorAll('.sa-nav-panel a').forEach(link=>link.hidden=false);}
      section.classList.toggle('nav-filter-hidden',!matched);section.classList.toggle('nav-filter-match',Boolean(query)&&matched);
    });
  });
});

// v18.18: make legacy SaaS tables usable on mobile by attaching header labels.
document.addEventListener('DOMContentLoaded',function(){
  document.querySelectorAll('.sa-table-wrap table,.table-shell table').forEach(table=>{
    const headers=Array.from(table.querySelectorAll('thead th')).map(th=>th.textContent.trim());
    table.querySelectorAll('tbody tr').forEach(row=>{
      Array.from(row.children).forEach((cell,index)=>{
        if(!cell.getAttribute('data-label') && headers[index])cell.setAttribute('data-label',headers[index]);
      });
    });
  });
});

// v20.0.10: categorized notifications and Persian UI counters.
document.addEventListener('DOMContentLoaded',function(){
  const faDigits='\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9';
  const toFaDigits=(value)=>String(value||'').replace(/[0-9]/g,d=>faDigits[Number(d)]);
  document.querySelectorAll('.sa-top-badge,.sa-nav-badge,.sa-notify-item strong,.sa-notify-head small,.sa-btn .label').forEach(el=>{
    el.textContent=toFaDigits(el.textContent);
  });
  const menu=document.querySelector('.sa-notify-menu');
  const toggle=menu?.querySelector('[data-saas-notify-toggle]');
  const panel=menu?.querySelector('[data-saas-notify-panel]');
  if(!menu || !toggle || !panel)return;
  const close=()=>{
    menu.classList.remove('open');
    toggle.setAttribute('aria-expanded','false');
  };
  toggle.addEventListener('click',event=>{
    event.preventDefault();
    const open=!menu.classList.contains('open');
    menu.classList.toggle('open',open);
    toggle.setAttribute('aria-expanded',open?'true':'false');
  });
  document.addEventListener('click',event=>{if(!menu.contains(event.target))close();});
  document.addEventListener('keydown',event=>{if(event.key==='Escape')close();});
});

// v20.25.4: delegated, idempotent mobile sidebar controls.
(function(){
  function boot(){
    const sidebar=document.getElementById('saSidebar');
    let overlay=document.getElementById('saOverlay');
    let toggle=document.getElementById('saMenuToggle');
    if(!sidebar||!toggle)return;

    const isMobile=()=>matchMedia('(max-width:920px)').matches;
    const setOpen=open=>{
      sidebar.classList.toggle('open',open);
      overlay?.classList.toggle('open',open);
      document.body.classList.toggle('sa-sidebar-open',open);
      toggle.setAttribute('aria-expanded',String(open));
      sidebar.setAttribute('aria-hidden',String(!open&&isMobile()));
      toggle.setAttribute('aria-label',open?'بستن منو':'باز کردن منو');
    };
    // One capture-phase controller owns both the mobile drawer and nav groups.
    document.addEventListener('click',e=>{
      if(e.target.closest('#saMenuToggle')){
        e.preventDefault();
        e.stopImmediatePropagation();
        setOpen(!sidebar.classList.contains('open'));
        return;
      }
      if(e.target.closest('#saOverlay')){
        e.preventDefault();
        e.stopImmediatePropagation();
        setOpen(false);
        return;
      }
      if(e.target.closest('#saSidebarClose')){
        e.preventDefault();
        e.stopImmediatePropagation();
        setOpen(false);
        return;
      }
      const btn=e.target.closest('[data-nav-section]>.sa-nav-toggle');
      if(!btn)return;
      e.preventDefault();
      e.stopImmediatePropagation();
      const section=btn.closest('[data-nav-section]');
      const open=!section.classList.contains('open');
      document.querySelectorAll('[data-nav-section].open').forEach(other=>{if(other!==section)other.classList.remove('open');});
      section.classList.toggle('open',open);
      btn.setAttribute('aria-expanded',String(open));
    },true);

    sidebar.querySelectorAll('a').forEach(a=>a.addEventListener('click',()=>{if(isMobile())setOpen(false);}));
    window.addEventListener('resize',()=>{if(!isMobile())setOpen(false);},{passive:true});
    document.addEventListener('keydown',event=>{if(event.key==='Escape')setOpen(false)});
    setOpen(false);
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',boot);else boot();
})();
