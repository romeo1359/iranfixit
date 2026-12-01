/* IranFixit 3.2.0 — extracted from templates/public_repair_request.html (block 3). */
const CITY_MAP=JSON.parse(document.getElementById('ifx-city-map-json')?.value || '{}');const fa='۰۱۲۳۴۵۶۷۸۹', ar='٠١٢٣٤٥٦٧٨٩';
function toEn(v){return (v||'').replace(/[۰-۹]/g,d=>String(fa.indexOf(d))).replace(/[٠-٩]/g,d=>String(ar.indexOf(d)));}
function toFa(v){return String(v||'').replace(/\d/g,d=>fa[d]);}
document.querySelectorAll('.digits-only').forEach(i=>i.addEventListener('input',()=>{i.value=toEn(i.value).replace(/\D/g,'');}));

const form=document.getElementById('onlineRepairForm');
document.querySelectorAll('.estimate-price-table tr').forEach(row=>row.cells[3]?.remove());
document.querySelectorAll('.estimate-price-card small').forEach(item=>item.remove());
const panels=[...document.querySelectorAll('.wizard-panel')], rails=[...document.querySelectorAll('.rail-step')], progress=document.getElementById('wizardProgress');
let currentStep=Number(form?.dataset.errorStep||0)||0;
const STORAGE_KEY='iranfixit_online_repair_draft_v3';
if(!form){try{localStorage.removeItem(STORAGE_KEY);localStorage.removeItem('iranfixit_online_repair_draft_v2');}catch(e){}}
function saveDraft(){if(!form)return;const data={};new FormData(form).forEach((v,k)=>{if(data[k]){if(!Array.isArray(data[k]))data[k]=[data[k]];data[k].push(v);}else data[k]=v;});try{localStorage.setItem(STORAGE_KEY,JSON.stringify(data));}catch(e){}}
function restoreDraft(){if(!form || form.dataset.hasServerData==='1')return;let raw=null;try{raw=JSON.parse(localStorage.getItem(STORAGE_KEY)||'null');}catch(e){}if(!raw)return;Object.entries(raw).forEach(([k,v])=>{const els=[...form.querySelectorAll(`[name="${CSS.escape(k)}"]`)];if(!els.length)return;if(Array.isArray(v)){els.forEach(el=>{if(el.type==='checkbox')el.checked=v.includes(el.value);});}else{els.forEach(el=>{if(el.type==='radio')el.checked=(el.value===v);else if(el.type==='checkbox')el.checked=(el.value===v);else if(!el.value)el.value=v;});}});}
function showStep(n,shouldScroll=true){currentStep=Math.max(0,Math.min(3,n));panels.forEach((p,i)=>p.classList.toggle('active',i===currentStep));rails.forEach((r,i)=>{r.classList.toggle('active',i===currentStep);r.classList.toggle('done',i<currentStep);});if(progress)progress.style.width=((currentStep+1)*25)+'%';document.getElementById('prevStepBtn')?.style.setProperty('display',currentStep===0?'none':'inline-flex');document.getElementById('nextStepBtn')?.style.setProperty('display',currentStep===3?'none':'inline-flex');document.getElementById('submitOnlineBtn')?.style.setProperty('display',currentStep===3?'inline-flex':'none');const target=panels[currentStep];if(shouldScroll&&target){const box=target.getBoundingClientRect();if(box.top<0||box.top>window.innerHeight*.72)target.scrollIntoView({behavior:'smooth',block:'start'});}if(window.lucide)lucide.createIcons();}
function validStep(n){let ok=true;const panel=panels[n];if(!panel)return true;panel.querySelectorAll('[required]').forEach(el=>{if(!String(el.value||'').trim()){el.focus();ok=false;}});if(n===0){for(const input of [onlineBrand,onlineModel]){if(input&&input.dataset.catalogValue!==input.value.trim()){input.focus();setOnlineImeiHint('warning','برند و مدل را از فهرست مخزن مرکزی انتخاب کنید.');ok=false;break;}}}if(n===2){const hasIssue=!!form.querySelector('input[name="issue_options"]:checked') || !!String(form.custom_issue?.value||'').trim();document.getElementById('issueClientError')?.classList.toggle('show',!hasIssue);if(!hasIssue)ok=false;}return ok;}
restoreDraft();form?.addEventListener('input',saveDraft);form?.addEventListener('change',saveDraft);document.getElementById('nextStepBtn')?.addEventListener('click',()=>{if(validStep(currentStep)){saveDraft();showStep(currentStep+1);}});document.getElementById('prevStepBtn')?.addEventListener('click',()=>showStep(currentStep-1));let onlineSubmitConfirmed=false;form?.addEventListener('submit',e=>{if(!validStep(3)){e.preventDefault();showStep(3);return;}if(!onlineSubmitConfirmed){e.preventDefault();saveDraft();openOnlineFinalReview();return;}try{localStorage.removeItem(STORAGE_KEY);localStorage.removeItem('iranfixit_online_repair_draft_v2');}catch(_){}});showStep(currentStep,false);

function getFieldValue(name){const el=form?.querySelector(`[name="${name}"]`);return (el?.value||'').trim();}
function selectedIssueTexts(){if(!form)return [];const arr=[...form.querySelectorAll('input[name="issue_options"]:checked')].map(i=>i.closest('.issue-card')?.innerText.trim()).filter(Boolean);const custom=getFieldValue('custom_issue');if(custom)arr.push(custom);return arr;}
function renderIssueChips(target,items,emptyText){if(!target)return;target.replaceChildren();if(!items.length){target.textContent=emptyText;return;}items.forEach(text=>{const chip=document.createElement('span');chip.className='selected-issue-chip';chip.textContent=String(text||'');target.appendChild(chip);});}
function updateSelectedIssues(){renderIssueChips(document.getElementById('selectedIssuesList'),selectedIssueTexts(),'هنوز عیبی انتخاب نشده است.');}
function filterIssueCards(){const input=document.getElementById('issueSearchInput');const q=String(input?.value||'').toLocaleLowerCase('fa').replace(/[ي]/g,'ی').replace(/[ك]/g,'ک').trim();document.querySelectorAll('.issue-category').forEach(cat=>{let visible=0;cat.querySelectorAll('.issue-card').forEach(card=>{const checked=!!card.querySelector('input:checked');const ok=!q||card.innerText.toLocaleLowerCase('fa').includes(q)||checked;card.hidden=!ok;if(ok)visible+=1;});cat.hidden=visible===0;});}
form?.querySelectorAll('input[name="issue_options"], textarea[name="custom_issue"]').forEach(el=>el.addEventListener('input',updateSelectedIssues));
form?.querySelectorAll('input[name="issue_options"], textarea[name="custom_issue"]').forEach(el=>el.addEventListener('change',updateSelectedIssues));
document.getElementById('issueSearchInput')?.addEventListener('input',filterIssueCards);filterIssueCards();
function openOnlineFinalReview(){const grid=document.getElementById('onlineFinalReviewGrid');if(!grid)return;const rows=[['مالک',[getFieldValue('customer_first_name'),getFieldValue('customer_last_name')].filter(Boolean).join(' ')],['موبایل',getFieldValue('phone')],['شهر',[getFieldValue('province'),getFieldValue('city')].filter(Boolean).join('، ')],['IMEI',getFieldValue('imei')||'ثبت نشده'],['دستگاه',[getFieldValue('device_brand'),getFieldValue('device_model')].filter(Boolean).join(' / ')],['روش تحویل','حضوری']];grid.replaceChildren();rows.forEach(([key,value])=>{const item=document.createElement('div');item.className='final-review-item';const label=document.createElement('small');label.textContent=key;const content=document.createElement('b');content.textContent=value||'-';item.append(label,content);grid.appendChild(item);});renderIssueChips(document.getElementById('onlineFinalIssues'),selectedIssueTexts(),'-');const modal=document.getElementById('onlineFinalReviewModal');modal?.classList.add('show');modal?.setAttribute('aria-hidden','false');if(window.lucide)lucide.createIcons();}
document.getElementById('editOnlineRequestBtn')?.addEventListener('click',()=>{const modal=document.getElementById('onlineFinalReviewModal');modal?.classList.remove('show');modal?.setAttribute('aria-hidden','true');});
document.getElementById('confirmOnlineSubmitBtn')?.addEventListener('click',()=>{onlineSubmitConfirmed=true;const modal=document.getElementById('onlineFinalReviewModal');modal?.classList.remove('show');modal?.setAttribute('aria-hidden','true');form.requestSubmit();});
updateSelectedIssues();


const onlineImei=document.getElementById('onlineImei'), onlineBrand=document.getElementById('onlineDeviceBrand'), onlineModel=document.getElementById('onlineDeviceModel'), onlineImeiHint=document.getElementById('onlineImeiHint'), onlineImeiToken=document.getElementById('onlineImeiDetectionToken'), sideDeviceText=document.getElementById('sideDeviceText');
let onlineImeiTimer, onlineImeiRequest=0;
function setOnlineImeiHint(kind,msg){if(!onlineImeiHint)return;onlineImeiHint.classList.remove('success','warning');if(kind)onlineImeiHint.classList.add(kind);onlineImeiHint.textContent=msg;if(sideDeviceText)sideDeviceText.textContent=msg;}
async function analyzeOnlineImei(){
    const digits=toEn(onlineImei?.value||'').replace(/\D/g,'');
    const requestId=++onlineImeiRequest;
    if(onlineImeiToken)onlineImeiToken.value='';
    if(!onlineImei || !digits){setOnlineImeiHint('', 'با تکمیل ۱۵ رقم، برند و مدل از API و مخزن واحد شناسایی می‌شود.');return;}
    if(digits.length!==15){setOnlineImeiHint('warning', `IMEI باید ۱۵ رقم باشد؛ اکنون ${toFa(digits.length)} رقم وارد شده است.`);return;}
    setOnlineImeiHint('', 'در حال شناسایی برند و مدل دستگاه...');
    try{
        const imeiEndpoint=document.getElementById('ifx-public-imei-analyze-url')?.value||'/api/imei/analyze/';
        const res=await fetch(`${imeiEndpoint}?scope=online&imei=${encodeURIComponent(digits)}`,{headers:{'Accept':'application/json','X-Requested-With':'XMLHttpRequest'},credentials:'same-origin',redirect:'error',cache:'no-store'});
        const data=await res.json();
        if(requestId!==onlineImeiRequest || digits!==toEn(onlineImei?.value||'').replace(/\D/g,''))return;
        if(!res.ok)throw new Error(data.message||'خطا در بررسی IMEI');
        if(data.auto_selected && data.detection_token && data.brand && data.model){
            const brandRows=await loadDeviceCatalog('brands',data.brand);
            const brandRow=(brandRows||[]).find(item=>String(item.brand||item.text||'').toLocaleLowerCase('fa')===String(data.brand).toLocaleLowerCase('fa'));
            if(onlineBrand){onlineBrand.value=brandRow?.brand||brandRow?.text||data.brand;onlineBrand.dataset.catalogValue=onlineBrand.value;}
            if(onlineModel)onlineModel.disabled=false;
            const detectedModel=data.marketing_name||data.model;
            const modelRows=await loadDeviceCatalog('models',detectedModel);
            const modelRow=(modelRows||[]).find(item=>String(item.model||item.text||'').toLocaleLowerCase('fa')===String(detectedModel).toLocaleLowerCase('fa'));
            if(onlineModel){onlineModel.value=modelRow?.model||modelRow?.text||detectedModel;onlineModel.dataset.catalogValue=onlineModel.value;}
            if(onlineImeiToken)onlineImeiToken.value=data.detection_token||'';
            setOnlineImeiHint('success', `دستگاه شناسایی شد: ${data.brand} / ${data.marketing_name||data.model}`);
        }else{
            if(onlineImeiToken)onlineImeiToken.value='';
            setOnlineImeiHint('warning',data.message||'مدل با اطمینان کافی شناسایی نشد؛ برند و مدل را از فهرست انتخاب کنید.');
        }
    }catch(e){
        if(requestId!==onlineImeiRequest)return;
        setOnlineImeiHint('warning',e.message||'سرویس شناسایی در دسترس نیست؛ برند و مدل را از مخزن واحد انتخاب کنید.');
    }
}

let deviceCatalogTimer;const catalogRequestIds={brands:0,models:0};
function catalogStatus(mode,message,state='info'){
  const combo=deviceCombos[mode];if(!combo)return;
  combo.list.replaceChildren();
  const row=document.createElement('div');row.className=`estimate-options-status is-${state}`;row.setAttribute('role',state==='error'?'alert':'status');row.textContent=message;combo.list.appendChild(row);combo.list.hidden=false;combo.input.setAttribute('aria-expanded','true');
}
async function loadDeviceCatalog(mode, query=''){
  const requestId=++catalogRequestIds[mode];
  const selectedBrand=String(onlineBrand?.value||'').trim();
  if(mode==='models'&&!selectedBrand){catalogStatus(mode,'ابتدا برند دستگاه را انتخاب کنید.','empty');return [];}
  const params=new URLSearchParams({mode,limit:'60',source:'master'});
  if(mode==='brands') params.set('q',query); else {params.set('brand',selectedBrand);params.set('q',query);}
  catalogStatus(mode,'در حال دریافت فهرست از مخزن مرکزی…','loading');
  const configured=document.getElementById('ifx-public-device-catalog-url')?.value?.trim()||'';
  const candidates=[configured,'/repairs/devices/catalog-search/'].filter((url,index,array)=>url&&array.indexOf(url)===index);
  let lastError=null;
  for(const endpoint of candidates){
    try{
      const url=new URL(endpoint,window.location.origin);url.search=params.toString();
      const response=await fetch(url.toString(),{headers:{'Accept':'application/json','X-Requested-With':'XMLHttpRequest'},credentials:url.origin===window.location.origin?'same-origin':'omit',redirect:'error',cache:'no-store'});
      const contentType=response.headers.get('content-type')||'';
      if(!response.ok||!contentType.toLowerCase().includes('application/json'))throw new Error('پاسخ معتبر JSON از مخزن دریافت نشد.');
      const data=await response.json();
      if(!data?.ok||!Array.isArray(data.results))throw new Error(data?.message||'ساختار پاسخ مخزن معتبر نیست.');
      if(requestId!==catalogRequestIds[mode])return [];
      if(mode==='models'&&selectedBrand!==String(onlineBrand?.value||'').trim())return [];
      renderDeviceOptions(mode,data.results);
      if(!data.results.length)catalogStatus(mode,mode==='brands'?'برندی با این عبارت پیدا نشد.':'برای این برند مدلی پیدا نشد؛ عبارت جستجو را کوتاه‌تر کنید.','empty');
      return data.results;
    }catch(error){lastError=error;}
  }
  if(requestId===catalogRequestIds[mode]&&(mode!=='models'||selectedBrand===String(onlineBrand?.value||'').trim()))catalogStatus(mode,'بارگذاری فهرست ناموفق بود. اتصال را بررسی کنید یا دوباره جستجو کنید.','error');
  return [];
}
const deviceCombos={};
function renderDeviceOptions(mode,items){
  const combo=deviceCombos[mode];if(!combo)return;
  combo.list.replaceChildren();
  items.slice(0,30).forEach((item,index)=>{
    const value=String(mode==='brands'?(item.brand||item.text||''):(item.model||item.text||''));
    if(!value)return;
    const option=document.createElement('button');option.type='button';option.role='option';option.id=`${combo.list.id}-option-${index}`;
    option.className='estimate-option';option.textContent=String(item.label||item.text||value);option.dataset.value=value;option.setAttribute('aria-selected',value===String(combo.input.value||'').trim()?'true':'false');
    option.addEventListener('pointerdown',event=>event.preventDefault());
    option.addEventListener('click',()=>selectDeviceOption(mode,option));
    combo.list.appendChild(option);
  });
  if(!combo.list.children.length){catalogStatus(mode,mode==='brands'?'برندی با این عبارت پیدا نشد.':'برای این برند مدلی پیدا نشد؛ عبارت جستجو را کوتاه‌تر کنید.','empty');return;}
  combo.input.setAttribute('aria-expanded',combo.list.children.length?'true':'false');
  combo.list.hidden=!combo.list.children.length;
}
function selectDeviceOption(mode,option){
  const combo=deviceCombos[mode];if(!combo)return;
  combo.input.value=option.dataset.value||option.textContent||'';
  combo.input.dispatchEvent(new Event('input',{bubbles:true}));
  combo.input.dispatchEvent(new Event('change',{bubbles:true}));
  combo.input.dataset.catalogValue=combo.input.value.trim();
  combo.list.hidden=true;combo.input.setAttribute('aria-expanded','false');combo.input.focus();
}
function setupDeviceCombobox(mode,input,listId){
  if(!input)return;
  const wrap=input.closest('.estimate-device-picker');if(!wrap)return;
  input.removeAttribute('list');input.setAttribute('role','combobox');input.setAttribute('aria-autocomplete','list');input.setAttribute('aria-expanded','false');
  const list=document.createElement('div');list.id=`${listId}-popup`;list.className='estimate-options';list.setAttribute('role','listbox');list.hidden=true;wrap.appendChild(list);
  deviceCombos[mode]={input,list,active:-1};
  input.setAttribute('aria-controls',list.id);
  input.addEventListener('focus',()=>{loadDeviceCatalog(mode,input.value);});
  input.addEventListener('keydown',event=>{
    const options=[...list.querySelectorAll('[role="option"]')];
    if(event.key==='ArrowDown'||event.key==='ArrowUp'){
      if(!options.length){loadDeviceCatalog(mode,input.value);return;}
      event.preventDefault();const delta=event.key==='ArrowDown'?1:-1;deviceCombos[mode].active=(deviceCombos[mode].active+delta+options.length)%options.length;
      options.forEach((option,index)=>{option.setAttribute('aria-selected',index===deviceCombos[mode].active?'true':'false');if(index===deviceCombos[mode].active)option.scrollIntoView({block:'nearest'});});
    }else if(event.key==='Enter'&&deviceCombos[mode].active>=0&&options[deviceCombos[mode].active]){
      event.preventDefault();selectDeviceOption(mode,options[deviceCombos[mode].active]);
    }else if(event.key==='Escape'){list.hidden=true;input.setAttribute('aria-expanded','false');deviceCombos[mode].active=-1;}
  });
}
setupDeviceCombobox('brands',onlineBrand,'onlineBrandList');
setupDeviceCombobox('models',onlineModel,'onlineModelList');
document.addEventListener('pointerdown',event=>Object.values(deviceCombos).forEach(combo=>{if(!combo.input.closest('.estimate-device-picker')?.contains(event.target)){combo.list.hidden=true;combo.input.setAttribute('aria-expanded','false');}}));
onlineBrand?.addEventListener('input',()=>{delete onlineBrand.dataset.catalogValue;if(onlineImeiToken)onlineImeiToken.value='';clearTimeout(deviceCatalogTimer);deviceCatalogTimer=setTimeout(()=>loadDeviceCatalog('brands',onlineBrand.value),220);});
onlineBrand?.addEventListener('change',()=>{if(onlineModel){onlineModel.value='';delete onlineModel.dataset.catalogValue;onlineModel.disabled=!onlineBrand.value.trim();if(onlineModel.disabled)deviceCombos.models.list.hidden=true;else loadDeviceCatalog('models','');}});
onlineModel?.addEventListener('input',()=>delete onlineModel.dataset.catalogValue);
if(onlineBrand?.value.trim()){onlineModel.disabled=false;loadDeviceCatalog('models',onlineModel.value);}
onlineModel?.addEventListener('input',()=>{if(onlineImeiToken)onlineImeiToken.value='';clearTimeout(deviceCatalogTimer);deviceCatalogTimer=setTimeout(()=>loadDeviceCatalog('models',onlineModel.value),220);});
document.querySelectorAll('[data-clear-device-field]').forEach(button=>button.addEventListener('click',()=>{const field=document.getElementById(button.dataset.clearDeviceField);if(!field)return;field.value='';field.dispatchEvent(new Event('input',{bubbles:true}));field.focus();if(field===onlineBrand&&onlineModel){onlineModel.value='';onlineModel.dispatchEvent(new Event('input',{bubbles:true}));}}));
onlineImei?.addEventListener('input',()=>{clearTimeout(onlineImeiTimer);onlineImeiTimer=setTimeout(analyzeOnlineImei,450);});
if(onlineImei && onlineImei.value.replace(/\D/g,'').length===15) setTimeout(analyzeOnlineImei,250);

const provinceSelect=document.getElementById('provinceSelect'), citySelect=document.getElementById('citySelect');
function fillCities(){if(!provinceSelect||!citySelect)return;const selected=citySelect.dataset.selected||citySelect.value||'';const cities=CITY_MAP[provinceSelect.value]||[];citySelect.replaceChildren();const placeholder=document.createElement('option');placeholder.value='';placeholder.textContent='انتخاب شهر';citySelect.appendChild(placeholder);cities.forEach(name=>{const option=document.createElement('option');option.value=String(name);option.textContent=String(name);option.selected=String(name)===selected;citySelect.appendChild(option);});}
provinceSelect?.addEventListener('change',()=>{citySelect.dataset.selected='';fillCities();saveDraft();});fillCities();
(function(){const el=document.getElementById('otpCountdown'),btn=document.getElementById('resendOtpBtn');if(!el)return;const wasSent=document.getElementById('ifx-otp-was-sent')?.value==='1';if(!wasSent){el.textContent='ارسال انجام نشد';if(btn)btn.disabled=false;return;}let left=120;const tick=()=>{const m=String(Math.floor(left/60)).padStart(2,'0'),sec=String(left%60).padStart(2,'0');el.textContent=`${m}:${sec}`;if(left<=0){if(btn)btn.disabled=false;return;}left-=1;setTimeout(tick,1000);};tick();})();
