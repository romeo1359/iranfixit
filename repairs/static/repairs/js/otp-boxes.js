(()=>{
  const fa='۰۱۲۳۴۵۶۷۸۹', ar='٠١٢٣٤٥٦٧٨٩';
  const digits=v=>String(v||'').replace(/[۰-۹]/g,d=>fa.indexOf(d)).replace(/[٠-٩]/g,d=>ar.indexOf(d)).replace(/\D/g,'');
  document.querySelectorAll('input[data-otp-split]').forEach(source=>{
    if(source.dataset.otpReady==='1')return; source.dataset.otpReady='1';
    const length=Number(source.dataset.otpLength||source.maxLength||6), wrap=document.createElement('div');
    wrap.className='otp-split';wrap.setAttribute('role','group');wrap.setAttribute('aria-label',source.getAttribute('aria-label')||`کد ${length} رقمی`);
    const boxes=[];
    for(let i=0;i<length;i++){const box=document.createElement('input');box.type='text';box.inputMode='numeric';box.autocomplete=i===0?'one-time-code':'off';box.maxLength=1;box.setAttribute('aria-label',`رقم ${i+1}`);wrap.appendChild(box);boxes.push(box)}
    source.classList.add('otp-source-hidden');source.insertAdjacentElement('beforebegin',wrap);
    const setState=state=>{wrap.classList.remove('is-success','is-error');if(state)wrap.classList.add(`is-${state}`)};
    const sync=(emit=true)=>{source.value=boxes.map(x=>digits(x.value).slice(-1)).join('');source.dispatchEvent(new Event('input',{bubbles:true}));setState('');if(emit&&source.value.length===length){source.dispatchEvent(new CustomEvent('otpcomplete',{bubbles:true,detail:{code:source.value,wrap}}));if(source.dataset.otpAutoSubmit==='1')source.form?.requestSubmit()}};
    boxes.forEach((box,index)=>{box.addEventListener('input',()=>{box.value=digits(box.value).slice(-1);if(box.value&&index<boxes.length-1)boxes[index+1].focus();sync()});box.addEventListener('keydown',e=>{if(e.key==='Backspace'&&!box.value&&index>0){boxes[index-1].value='';boxes[index-1].focus();sync(false)}if(e.key==='ArrowLeft'&&index<boxes.length-1)boxes[index+1].focus();if(e.key==='ArrowRight'&&index>0)boxes[index-1].focus()});box.addEventListener('paste',e=>{e.preventDefault();const value=digits(e.clipboardData.getData('text')).slice(0,length);value.split('').forEach((d,i)=>boxes[i].value=d);boxes[Math.min(value.length,length)-1]?.focus();sync()})});
    source.addEventListener('otpsuccess',()=>setState('success'));source.addEventListener('otperror',()=>{setState('error');boxes.forEach(x=>x.value='');source.value='';boxes[0].focus()});
    const initial=digits(source.value).slice(0,length);initial.split('').forEach((d,i)=>boxes[i].value=d);sync(false);
  });
})();
