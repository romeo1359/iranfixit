(()=>{
  const initialNode=document.getElementById('catalogPickerInitial');
  let initial={};
  try{initial=JSON.parse(initialNode?.textContent||'{}')}catch{}
  document.querySelectorAll('[data-catalog-picker]').forEach(box=>{
    const input=box.querySelector('[data-catalog-search]');
    const selected=box.querySelector('[data-catalog-selected]');
    const results=box.querySelector('[data-catalog-results]');
    const hiddenName=box.dataset.fieldName;
    if(!input||!selected||!results||!hiddenName)return;
    let timer=0;
    const values=new Map((initial[hiddenName]||[]).map(row=>[String(row.id),row]));
    const hiddenInputs=()=>[...box.querySelectorAll('input[type="hidden"]')].filter(el=>el.name===hiddenName);
    const draw=()=>{
      selected.replaceChildren();
      for(const [id,row] of values){
        const chip=document.createElement('span');chip.className='blog-catalog-chip';
        chip.append(document.createTextNode((row.parent?row.parent+' · ':'')+row.name));
        const remove=document.createElement('button');remove.type='button';remove.textContent='×';remove.setAttribute('aria-label','حذف '+row.name);
        remove.addEventListener('click',()=>{values.delete(id);hiddenInputs().filter(el=>el.value===id).forEach(el=>el.remove());draw()});
        chip.append(remove);selected.append(chip);
      }
    };
    const ensureHidden=(id)=>{if(!hiddenInputs().some(el=>el.value===String(id))){const el=document.createElement('input');el.type='hidden';el.name=hiddenName;el.value=String(id);box.append(el)}};
    const add=(row)=>{const id=String(row.id);if(!values.has(id))values.set(id,row);ensureHidden(id);draw()};
    draw();
    const fetchRows=async params=>{
      const url=new URL(box.dataset.endpoint,location.origin);url.searchParams.set('type',box.dataset.type);
      for(const [key,value] of Object.entries(params)){if(Array.isArray(value))value.forEach(v=>url.searchParams.append(key,v));else url.searchParams.set(key,value)}
      const response=await fetch(url,{credentials:'same-origin',headers:{'X-Requested-With':'XMLHttpRequest'}});
      if(!response.ok)throw new Error('catalog lookup failed');return (await response.json()).results||[];
    };
    const hydrate=async()=>{
      const ids=hiddenInputs().map(el=>el.value).filter(id=>!values.has(String(id)));
      if(!ids.length)return;
      try{for(const row of await fetchRows({id:ids}))values.set(String(row.id),row);draw()}catch{}
    };
    hydrate();
    input.addEventListener('input',()=>{
      clearTimeout(timer);timer=setTimeout(async()=>{
        const query=input.value.trim();results.replaceChildren();if(query.length<2)return;
        try{for(const row of await fetchRows({q:query})){if(values.has(String(row.id)))continue;const option=document.createElement('button');option.type='button';option.className='blog-catalog-option';option.textContent=(row.parent?row.parent+' · ':'')+row.name;option.addEventListener('click',()=>{add(row);input.value='';results.replaceChildren()});results.append(option)}}
        catch{const message=document.createElement('small');message.textContent='بارگذاری گزینه‌ها انجام نشد؛ دوباره تلاش کنید.';results.append(message)}
      },220);
    });
    document.addEventListener('click',event=>{if(!box.contains(event.target))results.replaceChildren()});
  });
})();
