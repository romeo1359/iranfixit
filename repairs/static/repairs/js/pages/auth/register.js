/* IranFixit 3.2.0 — extracted from templates/auth/register.html (block 1). */
const cityMap=JSON.parse(document.getElementById('ifx-city-map-json')?.value || '{}');
const form=document.getElementById('registerForm');
const tokenInput=document.getElementById('otpToken');
const phoneInput=document.getElementById('phone');
const otpStatus=document.getElementById('otpStatus');
const errorSummary=document.getElementById('registerErrorSummary');
const companyRoles=new Set(['workshop_owner','supplier','warranty_company']);
let mobileCaptchaToken='';
let otpCountdownTimer=null;
let otpCountdownUntil=0;
let registerMap=null;
let registerMarker=null;
const addressInput=document.querySelector('[name=address]');

function csrf(){return form.querySelector('[name=csrfmiddlewaretoken]').value}
function selectedRole(){return document.querySelector('[name=public_role]:checked')?.value||''}
function isVisible(el){return !!(el.offsetWidth||el.offsetHeight||el.getClientRects().length)}
function removeClientError(el){
  el?.classList.remove('client-invalid');
  const group=el?.closest('.form-group,.otp-box,.role-grid,.map-box');
  group?.classList.remove('client-invalid');
  group?.querySelectorAll('.client-field-error[data-client-error]').forEach(x=>x.remove());
}
function addClientError(el,message){
  const group=el?.closest('.form-group,.otp-box,.role-grid,.map-box')||el;
  group?.classList.add('client-invalid');
  el?.classList?.add('client-invalid');
  if(group&&!group.querySelector('.client-field-error[data-client-error]')){
    const note=document.createElement('span');note.className='client-field-error';note.dataset.clientError='1';note.textContent=message;group.appendChild(note);
  }
}
function updateRequiredMarkers(){
  document.querySelectorAll('.form-group,.otp-box').forEach(x=>x.classList.remove('required-field'));
  form.querySelectorAll('[required]').forEach(el=>{if(isVisible(el))el.closest('.form-group,.otp-box')?.classList.add('required-field')});
  document.querySelector('.otp-box')?.classList.add('required-field');
}
function updateCities(){
  const p=document.getElementById('province').value,c=document.getElementById('city'),selected=c.dataset.selected||'';
  c.innerHTML='<option value="">انتخاب شهر</option>';
  (cityMap[p]||[]).forEach(x=>{const o=document.createElement('option');o.value=x;o.textContent=x;if(x===selected)o.selected=true;c.appendChild(o)});
}
function updateRoleFields(){
  const role=selectedRole();
  document.querySelectorAll('.role-card').forEach(x=>x.classList.toggle('selected',x.dataset.role===role));
  document.querySelectorAll('.company-fields').forEach(x=>x.classList.toggle('show',companyRoles.has(role)));
  document.querySelectorAll('.workshop-fields').forEach(x=>x.classList.toggle('show',role==='workshop_owner'));
  document.querySelectorAll('.courier-fields').forEach(x=>x.classList.toggle('show',role==='courier'));
  const requiredByRole={username:role==='workshop_owner',organization_name:companyRoles.has(role),address:companyRoles.has(role),vehicle_plate:role==='courier'};
  Object.entries(requiredByRole).forEach(([name,required])=>{const el=form.elements[name];if(el)el.required=required});
  updateRequiredMarkers();
  setTimeout(()=>{registerMap?.invalidateSize();centerRegisterMapByArea(true);},180);
}
async function fetchJson(url,options={}){
  const response=await fetch(url,options);
  const contentType=response.headers.get('content-type')||'';
  if(!contentType.includes('application/json'))throw new Error('پاسخ سامانه معتبر نیست؛ صفحه را تازه‌سازی کنید.');
  const data=await response.json();
  if(!response.ok||data.ok===false){const error=new Error(data.error||'عملیات انجام نشد.');Object.assign(error,data);throw error;}
  return data;
}
function otpSecondsLeft(){
  return Math.max(0,Math.ceil((otpCountdownUntil-Date.now())/1000));
}
function setOtpCountdown(seconds){
  const button=document.getElementById('sendOtpBtn');
  const total=Math.max(1,Number(seconds)||120);
  otpCountdownUntil=Date.now()+total*1000;
  clearInterval(otpCountdownTimer);
  const render=()=>{
    const left=otpSecondsLeft();
    if(left<=0){
      clearInterval(otpCountdownTimer);
      otpCountdownTimer=null;
      button.disabled=false;
      button.textContent='ارسال کد';
      return;
    }
    button.disabled=true;
    button.textContent=`ارسال مجدد تا ${left.toLocaleString('fa-IR')} ثانیه`;
  };
  render();
  otpCountdownTimer=setInterval(render,1000);
}
async function loadMobileCaptcha(){
  const question=document.getElementById('mobileCaptchaQuestion');
  const button=document.getElementById('sendOtpBtn');
  mobileCaptchaToken='';button.disabled=true;question.textContent='در حال دریافت کپچا…';
  try{const d=await fetchJson('/auth/captcha/',{cache:'no-store'});mobileCaptchaToken=d.token||'';question.textContent=d.question||'کپچا';}
  catch(e){question.textContent='دریافت کپچا ناموفق بود';otpStatus.textContent=e.message;otpStatus.className='otp-status error';}
  finally{button.disabled=otpSecondsLeft()>0;document.getElementById('mobileCaptchaAnswer').value=''}
}
async function sendOtp(){
  const source=document.getElementById('otpCode');
  const phone=(phoneInput.value||'').replace(/\D/g,'');
  const captchaAnswer=(document.getElementById('mobileCaptchaAnswer').value||'').trim();
  const remaining=otpSecondsLeft();
  if(remaining>0){otpStatus.textContent=`برای دریافت کد جدید ${remaining.toLocaleString('fa-IR')} ثانیه صبر کنید.`;otpStatus.className='otp-status error';return}
  if(!/^09\d{9}$/.test(phone)){otpStatus.textContent='شماره موبایل معتبر وارد کنید.';otpStatus.className='otp-status error';phoneInput.focus();return}
  if(!mobileCaptchaToken||!captchaAnswer){otpStatus.textContent='ابتدا پاسخ کپچا را وارد کنید.';otpStatus.className='otp-status error';document.getElementById('mobileCaptchaAnswer').focus();return}
  const button=document.getElementById('sendOtpBtn');button.disabled=true;button.textContent='در حال ارسال…';
  try{
    const body=new URLSearchParams({phone,purpose:'register',captcha_token:mobileCaptchaToken,captcha_answer:captchaAnswer});
    const d=await fetchJson('/auth/otp/send/',{method:'POST',headers:{'X-CSRFToken':csrf(),'Content-Type':'application/x-www-form-urlencoded'},body});
    tokenInput.value=d.token||'';otpStatus.textContent=d.message||'کد ارسال شد.';otpStatus.className='otp-status success';source.dispatchEvent(new Event('otpsuccess'));source.focus();
    setOtpCountdown(d.expires_in||120);
  }catch(e){otpStatus.textContent=e.message;otpStatus.className='otp-status error';source.dispatchEvent(new Event('otperror'));if(e.retry_after)setOtpCountdown(e.retry_after);await loadMobileCaptcha()}
  finally{if(otpSecondsLeft()<=0){button.disabled=false;button.textContent='ارسال کد'}}
}
async function verifyOtp(){
  const source=document.getElementById('otpCode');
  const phone=(phoneInput.value||'').replace(/\D/g,'');
  const code=(source.value||'').replace(/\D/g,'');
  if(code.length!==4||!tokenInput.value){otpStatus.textContent='کد ۴ رقمی را وارد کنید.';otpStatus.className='otp-status error';return}
  try{
    const body=new URLSearchParams({phone,purpose:'register',token:tokenInput.value,code});
    const d=await fetchJson('/auth/otp/verify/',{method:'POST',headers:{'X-CSRFToken':csrf(),'Content-Type':'application/x-www-form-urlencoded'},body});
    tokenInput.value=d.token||tokenInput.value;tokenInput.dataset.verifiedPhone=phone;otpStatus.textContent='شماره موبایل تأیید شد.';otpStatus.className='otp-status success';source.dispatchEvent(new Event('otpsuccess'));removeClientError(document.querySelector('.otp-box'));
  }catch(e){otpStatus.textContent=e.message;otpStatus.className='otp-status error';source.dispatchEvent(new Event('otperror'));await loadMobileCaptcha()}
}
function validateRegistrationForm(event){
  form.querySelectorAll('.client-invalid').forEach(x=>x.classList.remove('client-invalid'));
  form.querySelectorAll('.client-field-error[data-client-error]').forEach(x=>x.remove());
  const invalid=[];
  if(!selectedRole()){const grid=document.querySelector('.role-grid');addClientError(grid,'نوع حساب را انتخاب کنید.');invalid.push(grid)}
  form.querySelectorAll('[required]').forEach(el=>{
    if(!isVisible(el)||el.type==='radio')return;
    const value=(el.value||'').trim();
    if(!value){addClientError(el,'تکمیل این فیلد الزامی است.');invalid.push(el)}
    else if(!el.checkValidity()){addClientError(el,el.validationMessage||'مقدار این فیلد معتبر نیست.');invalid.push(el)}
  });
  const role=selectedRole();
  if(companyRoles.has(role)&&(!document.getElementById('latitude').value||!document.getElementById('longitude').value)){
    const map=document.querySelector('.map-box');addClientError(map,'موقعیت دقیق محل فعالیت را روی نقشه انتخاب کنید.');invalid.push(map)
  }
  const currentPhone=(phoneInput.value||'').replace(/\D/g,'');
  if(!tokenInput.value||tokenInput.dataset.verifiedPhone!==currentPhone){const box=document.querySelector('.otp-box');addClientError(box,'شماره موبایل را با کد پیامکی تأیید کنید.');invalid.push(box)}
  if(invalid.length){event.preventDefault();errorSummary.hidden=false;errorSummary.textContent=`${invalid.length} مورد الزامی کامل نشده است. موارد قرمز را اصلاح کنید.`;invalid[0].scrollIntoView({behavior:'smooth',block:'center'});invalid[0].focus?.();return false}
  errorSummary.hidden=true;return true;
}
function coordsText(lat,lng){return Number(lat).toFixed(7)+', '+Number(lng).toFixed(7)}
async function fillAddressFromPoint(lat,lng){const fallback='مختصات دقیق انتخاب‌شده روی نقشه: '+coordsText(lat,lng);if(!addressInput)return;addressInput.value=fallback;try{const d=await window.IranFixitMaps.reverse(lat,lng);if(d&&d.address){addressInput.value=d.address+' | مختصات: '+coordsText(lat,lng)}}catch(e){addressInput.value=fallback}}
function setPoint(lat,lng){document.getElementById('latitude').value=Number(lat).toFixed(7);document.getElementById('longitude').value=Number(lng).toFixed(7);document.getElementById('coords').textContent=Number(lat).toFixed(5)+', '+Number(lng).toFixed(5);if(registerMarker)registerMarker.setLatLng([lat,lng]);else registerMarker=L.marker([lat,lng]).addTo(registerMap);registerMap.setView([lat,lng],15);fillAddressFromPoint(Number(lat).toFixed(7),Number(lng).toFixed(7));removeClientError(document.querySelector('.map-box'))}
function resetRegisterMapPoint(){
  const lat=document.getElementById('latitude'),lng=document.getElementById('longitude');
  if(lat)lat.value='';if(lng)lng.value='';
  if(registerMarker&&registerMap){registerMap.removeLayer(registerMarker);registerMarker=null;}
  const coords=document.getElementById('coords');if(coords)coords.textContent='موقعیت انتخاب نشده';
}
async function centerRegisterMapByArea(force=false){
  if(!registerMap)return;
  if(!force&&(document.getElementById('latitude').value||document.getElementById('longitude').value))return;
  const p=document.getElementById('province')?.value||'',c=document.getElementById('city')?.value||'';
  const q=[c,p,'Iran'].filter(Boolean).join(', ');if(!q||q==='Iran')return;
  try{
    const d=await window.IranFixitMaps.search(q);
    if(d&&d[0]){registerMap.invalidateSize();registerMap.setView([Number(d[0].lat),Number(d[0].lng)],c?13:8);}
  }catch(e){}
}

document.getElementById('province').addEventListener('change',()=>{
  document.getElementById('city').dataset.selected='';updateCities();resetRegisterMapPoint();
  setTimeout(()=>centerRegisterMapByArea(true),80);
});
document.getElementById('city')?.addEventListener('change',()=>{resetRegisterMapPoint();setTimeout(()=>centerRegisterMapByArea(true),80)});
document.querySelectorAll('[name=public_role]').forEach(x=>x.addEventListener('change',updateRoleFields));
document.getElementById('refreshMobileCaptcha').addEventListener('click',loadMobileCaptcha);
document.getElementById('sendOtpBtn').addEventListener('click',sendOtp);
document.getElementById('otpCode').addEventListener('otpcomplete',verifyOtp);
phoneInput.addEventListener('input',()=>{if(tokenInput.dataset.verifiedPhone&&(phoneInput.value||'').replace(/\D/g,'')!==tokenInput.dataset.verifiedPhone){tokenInput.value='';delete tokenInput.dataset.verifiedPhone;otpStatus.textContent='شماره تغییر کرد؛ دوباره کد تأیید بگیرید.';otpStatus.className='otp-status error'}});
form.addEventListener('submit',validateRegistrationForm);
form.addEventListener('input',e=>removeClientError(e.target));
form.addEventListener('change',e=>removeClientError(e.target));

if(window.L){registerMap=L.map('registerMap',{scrollWheelZoom:true}).setView([32.4279,53.6880],5);L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'© OpenStreetMap'}).addTo(registerMap);registerMap.on('click',e=>setPoint(e.latlng.lat,e.latlng.lng));const savedLat=parseFloat(document.getElementById('latitude').value),savedLng=parseFloat(document.getElementById('longitude').value);if(savedLat&&savedLng){document.getElementById('coords').textContent=Number(savedLat).toFixed(5)+', '+Number(savedLng).toFixed(5);registerMarker=L.marker([savedLat,savedLng]).addTo(registerMap);registerMap.setView([savedLat,savedLng],15)}else{setTimeout(centerRegisterMapByArea,250)}}
document.getElementById('locateBtn').addEventListener('click',()=>{if(!navigator.geolocation)return alert('مرورگر موقعیت مکانی را پشتیبانی نمی‌کند.');navigator.geolocation.getCurrentPosition(p=>setPoint(p.coords.latitude,p.coords.longitude),()=>alert('دسترسی به موقعیت مکانی داده نشد.'))});
document.addEventListener('DOMContentLoaded',()=>{updateCities();updateRoleFields();loadMobileCaptcha();if(tokenInput.value)tokenInput.dataset.verifiedPhone=(phoneInput.value||'').replace(/\D/g,'')});
