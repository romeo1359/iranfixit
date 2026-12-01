/* IranFixit 3.2.0 — extracted from templates/public_auctions.html (block 2). */
document.addEventListener('DOMContentLoaded',()=>{
 if(window.lucide)lucide.createIcons();
 const form=document.getElementById('auctionCreateForm');
 const fa='۰۱۲۳۴۵۶۷۸۹',ar='٠١٢٣٤٥٦٧٨٩';
 const digits=v=>String(v||'').replace(/[۰-۹]/g,d=>fa.indexOf(d)).replace(/[٠-٩]/g,d=>ar.indexOf(d)).replace(/\D/g,'');
 const toast=(message,error=false)=>{let host=document.getElementById('localToasts');const node=document.createElement('div');node.className='local-toast'+(error?' error':'');node.textContent=message;host.append(node);setTimeout(()=>node.remove(),4800)};
 document.querySelectorAll('.amount').forEach(el=>{const n=Number(digits(el.textContent));if(Number.isFinite(n))el.textContent=n.toLocaleString('fa-IR')+' تومان'});
 document.querySelectorAll('[data-countdown]').forEach(box=>{const target=new Date(box.dataset.countdown),label=box.querySelector('[data-countdown-label]');const tick=()=>{const s=Math.max(0,Math.floor((target-Date.now())/1000)),d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60);label.textContent=s<=0?'پایان یافته':(d?d+' روز و ':'')+h+' ساعت و '+m+' دقیقه'};tick();setInterval(tick,60000)});
 if(!form)return;
 const panels=[...form.querySelectorAll('[data-wizard-panel]')].sort((a,b)=>Number(a.dataset.wizardPanel)-Number(b.dataset.wizardPanel)), indicators=[...document.querySelectorAll('[data-step-indicator]')].sort((a,b)=>Number(a.dataset.stepIndicator)-Number(b.dataset.stepIndicator));let step=0;
 const stepMeta=[
  ['تشخیص دستگاه','IMEI را وارد کنید و تا دریافت برند و مدل معتبر ادامه ندهید.'],
  ['مشخصات مزایده‌دهنده','شهر را کنترل کنید؛ اطلاعات هویتی برای کارشناسان نمایش داده نمی‌شود.'],
  ['وضعیت، تصاویر و قیمت','سه تصویر اجباری و شرایط فنی گوشی را ثبت کنید.'],
  ['تأیید نهایی','کپچای سرور و رمز یکبارمصرف را در آخرین مرحله کامل کنید.']
 ];
 const showStep=(index,scroll=true)=>{step=Math.max(0,Math.min(index,panels.length-1));panels.forEach((p,i)=>p.classList.toggle('active',i===step));indicators.forEach((x,i)=>{x.classList.toggle('active',i===step);x.classList.toggle('done',i<step)});const title=document.getElementById('wizardStepTitle'),hint=document.getElementById('wizardStepHint'),meter=document.getElementById('wizardMeterFill');if(title)title.textContent=`مرحله ${step+1} از ${panels.length}: ${stepMeta[step][0]}`;if(hint)hint.textContent=stepMeta[step][1];if(meter)meter.style.width=`${((step+1)/panels.length)*100}%`;if(scroll)document.getElementById('sell-device').scrollIntoView({behavior:'smooth',block:'start'});if(step===3&&!captchaToken)loadCaptcha();if(window.lucide)lucide.createIcons()};
 const imeiInput=document.getElementById('auctionImei'), detectionToken=document.getElementById('imeiDetectionToken'), brand=document.getElementById('detectedBrand'), model=document.getElementById('detectedModel'), result=document.getElementById('imeiDetectionResult'),sourceNote=document.getElementById('imeiApiSourceNote');
 const setDetection=(kind,message,note='')=>{result.className='detection-card '+kind;result.querySelector('span').textContent=message;if(sourceNote&&note)sourceNote.textContent=note;if(window.lucide)lucide.createIcons(result)};
 const sourceLabels={api:'Alpha IMEICheck API',cache_l1:'کش سریع Alpha IMEICheck API',cache_l2:'کش اشتراکی Alpha IMEICheck API',local_db:'مخزن تأییدشده پروژه',manual:'نامشخص'};
 const auctionImeiEndpoint=document.getElementById('ifx-auction-imei-url')?.value||'';
 const fetchAuctionImei=async(imei,retry=0)=>{
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),14000);
  try{
   const response=await fetch(`${auctionImeiEndpoint}?scope=auction&imei=${encodeURIComponent(imei)}`,{
    headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest'},
    credentials:'same-origin',cache:'no-store',redirect:'error',signal:controller.signal
   });
   const contentType=response.headers.get('content-type')||'';
   if(!contentType.includes('application/json'))return {response,data:null};
   const data=await response.json().catch(()=>null);
   if([502,503,504].includes(response.status)&&retry<1){await new Promise(resolve=>setTimeout(resolve,700));return fetchAuctionImei(imei,retry+1)}
   return {response,data};
  }finally{clearTimeout(timer)}
 };
 let auctionImeiTimer=null,auctionImeiLookup='';
 const analyzeAuctionImei=async()=>{
  const imei=digits(imeiInput.value).slice(0,15);imeiInput.value=imei;
  if(imei.length!==15){setDetection('error','IMEI باید دقیقاً ۱۵ رقم باشد.','شماره را بدون فاصله یا خط تیره وارد کنید.');return}
  if(auctionImeiLookup===imei&&detectionToken.value){showStep(1);return}
  auctionImeiLookup=imei;detectionToken.value='';brand.value='';model.value='';imeiInput.disabled=true;
  setDetection('loading','در حال شناسایی برند و مدل…','نتیجه از سرویس آنلاین و مخزن تأییدشده کنترل می‌شود.');
  try{
   const {response,data}=await fetchAuctionImei(imei);
   if(!data){setDetection('error','بررسی خودکار IMEI فعلاً در دسترس نیست.','لطفاً کمی بعد دوباره تلاش کنید.');return}
   const flow=data.flow||{},provider=data.provider||{};
   if(!response.ok||!data.ok||!data.trusted||!data.detection_token||!data.brand||!data.model){
    let note=data.message||'تشخیص دستگاه کامل نشد.';
    if(['key_required','not_configured','auth_required','captcha_challenge'].includes(provider.status)){
     note=provider.message||'سرویس آنلاین IMEI نیازمند کلید معتبر است؛ مخزن داخلی نیز نتیجه‌ای نداشت.';
    }else if(flow.api==='failed'){
     note='API آنلاین نتیجه معتبر نداد و مخزن داخلی نیز مدل تاییدشده‌ای نداشت.';
    }
    setDetection('error','برند و مدل به‌صورت قابل اعتماد شناسایی نشد؛ ثبت مزایده مجاز نیست.',note);return
   }
   if(data.theft_alert){setDetection('error','این IMEI دارای هشدار سرقت است و قابل فروش نیست.','برای ادامه باید وضعیت گزارش سرقت تعیین تکلیف شود.');return}
   detectionToken.value=data.detection_token;brand.value=data.brand;model.value=data.model;
   const title=form.querySelector('[name=title]');if(title&&!title.value)title.value=(data.brand+' '+data.model).trim();
   const label=sourceLabels[data.source]||data.source||'سامانه';
   const note=data.source==='local_db'&&flow.api==='failed'?'API آنلاین پاسخ معتبر نداد؛ نتیجه از مخزن تاییدشده پروژه بازیابی شد.':`منبع تشخیص: ${label}`;
   setDetection('ok','شناسایی معتبر: '+data.brand+' '+data.model,note);
   window.setTimeout(()=>showStep(1),260)
  }catch(error){
   const timedOut=error&&error.name==='AbortError';
   setDetection('error','بررسی خودکار IMEI فعلاً در دسترس نیست.','لطفاً کمی بعد دوباره تلاش کنید.')
  }finally{imeiInput.disabled=false;if(step===0)imeiInput.focus()}
 };
 imeiInput.addEventListener('input',()=>{imeiInput.value=digits(imeiInput.value).slice(0,15);clearTimeout(auctionImeiTimer);auctionImeiLookup='';if(detectionToken.value){detectionToken.value='';brand.value='';model.value=''}if(imeiInput.value.length===15){setDetection('','در حال آماده‌سازی استعلام خودکار…');auctionImeiTimer=setTimeout(analyzeAuctionImei,280)}else{setDetection('','با تکمیل ۱۵ رقم، استعلام خودکار انجام می‌شود.')}});
 imeiInput.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();clearTimeout(auctionImeiTimer);analyzeAuctionImei()}});
 imeiInput.addEventListener('change',()=>{if(digits(imeiInput.value).length===15){clearTimeout(auctionImeiTimer);analyzeAuctionImei()}});
 imeiInput.addEventListener('paste',()=>window.setTimeout(()=>{if(digits(imeiInput.value).length===15){clearTimeout(auctionImeiTimer);analyzeAuctionImei()}},0));
 let captchaToken='',otpRequestToken='';const captchaQuestion=document.getElementById('auctionCaptchaQuestion'),captchaAnswer=document.getElementById('auctionCaptchaAnswer');
 const loadCaptcha=async()=>{const refresh=document.getElementById('refreshAuctionCaptcha');captchaToken='';captchaQuestion.textContent='در حال دریافت کد امنیتی…';captchaAnswer.value='';refresh.disabled=true;try{const r=await fetch((document.getElementById('ifx-auction-captcha-url')?.value||'')+'?purpose=auction_seller&t='+Date.now(),{headers:{Accept:'application/json','X-Requested-With':'XMLHttpRequest'},credentials:'same-origin',cache:'no-store'});const type=r.headers.get('content-type')||'';if(!r.ok||!type.includes('application/json'))throw new Error('captcha_non_json');const d=await r.json();captchaToken=d.token||d.captcha_token||'';const question=d.question||d.captcha_question||'';if(!captchaToken||!question)throw new Error('captcha_empty');captchaQuestion.textContent=question;}catch(e){captchaQuestion.textContent='دریافت کد انجام نشد؛ برای تلاش دوباره این کلید را بزنید';toast('ارتباط با سرویس کد امنیتی برقرار نشد.',true);}finally{refresh.disabled=false}};
 document.getElementById('refreshAuctionCaptcha').addEventListener('click',loadCaptcha);
 const csrf=form.querySelector('[name=csrfmiddlewaretoken]').value;
 document.getElementById('sendAuctionOtp').addEventListener('click',async()=>{if(!captchaToken||!captchaAnswer.value.trim()){toast('پاسخ کپچا را وارد کنید.',true);return}const phone=digits(document.getElementById('sellerPhone').value);const body=new URLSearchParams({phone,purpose:'auction_seller',captcha_token:captchaToken,captcha_answer:captchaAnswer.value.trim()});try{const r=await fetch('/auth/otp/send/',{method:'POST',headers:{'X-CSRFToken':csrf,'Content-Type':'application/x-www-form-urlencoded',Accept:'application/json'},body}),d=await r.json();if(!r.ok||!d.ok){toast(d.error||'ارسال کد انجام نشد.',true);loadCaptcha();return}otpRequestToken=d.token;document.getElementById('auctionOtpSendStatus').textContent='کد ارسال شد؛ تا دو دقیقه معتبر است.';toast('کد تأیید ارسال شد.');if(d.debug_code)document.getElementById('auctionOtpCode').value=d.debug_code;}catch(e){toast('ارتباط با سرویس پیامک برقرار نشد.',true)}});
 const verifyAuctionOtp=async()=>{const code=digits(document.getElementById('auctionOtpCode').value);if(!otpRequestToken||code.length!==5){toast('کد ۵ رقمی پیامک‌شده را کامل وارد کنید.',true);return}const phone=digits(document.getElementById('sellerPhone').value);const body=new URLSearchParams({phone,purpose:'auction_seller',token:otpRequestToken,code});try{const r=await fetch('/auth/otp/verify/',{method:'POST',headers:{'X-CSRFToken':csrf,'Content-Type':'application/x-www-form-urlencoded',Accept:'application/json'},body}),d=await r.json();if(!r.ok||!d.ok){toast(d.error||'کد صحیح نیست.',true);return}document.getElementById('sellerOtpToken').value=d.token||otpRequestToken;document.getElementById('sellerOtpToken').dataset.verifiedPhone=phone;document.getElementById('auctionOtpVerifyStatus').textContent='شماره موبایل برای این درخواست تأیید شد.';document.getElementById('auctionOtpVerifyStatus').style.color='#087f5b';toast('شماره موبایل تأیید شد.')}catch(e){toast('تأیید کد انجام نشد.',true)}};document.getElementById('verifyAuctionOtp').addEventListener('click',verifyAuctionOtp);document.getElementById('auctionOtpCode').addEventListener('input',e=>{e.target.value=digits(e.target.value).slice(0,5);if(e.target.value.length===5)verifyAuctionOtp()});document.getElementById('sellerPhone').addEventListener('input',e=>{e.target.value=digits(e.target.value).slice(0,11);const verified=document.getElementById('sellerOtpToken');if(verified.dataset.verifiedPhone!==e.target.value){verified.value='';delete verified.dataset.verifiedPhone;}});
 const validateAuctionDetails=()=>{const errors=[];if(![...form.querySelectorAll('[data-fixed-photo]')].every(x=>x.files.length===1))errors.push('هر سه تصویر اجباری را انتخاب کنید.');if(!digits(form.querySelector('[name=base_price]').value))errors.push('قیمت پیشنهادی فروشنده الزامی است.');const startKey=digits(startDate.value+startTime.value),endKey=digits(endDate.value+endTime.value);if(startKey.length<12||endKey.length<12||endKey<=startKey)errors.push('تاریخ و ساعت پایان باید بعد از شروع باشد.');if(!form.querySelector('[name=ownership_confirmed]').checked||!form.querySelector('[name=terms_accepted]').checked||!form.querySelector('[name=criminal_liability_confirmed]').checked)errors.push('تأیید مالکیت، شرایط مزایده و مسئولیت قانونی الزامی است.');if(power.value==='off'){const state=form.querySelector('input[name=offline_condition]:checked')?.value;if(state==='needs_repair'&&(!form.querySelector('[name=issue_type]').value||!form.querySelector('[name=issue_description]').value.trim()))errors.push('نوع و توضیحات خرابی را کامل کنید.');if(state==='not_repairable'){if(!form.querySelector('[name=unrepaired_defect]').value.trim())errors.push('عیب تعمیر نشده را وارد کنید.');const parts=[...form.querySelectorAll('[name=healthy_parts]:checked')].map(x=>x.value);if(!parts.length)errors.push('حداقل یک قطعه سالم را انتخاب کنید.');if(parts.includes('مادربرد')&&!form.querySelector('#box-original').checked){window.alert('مادربرد باید همراه جعبه اصلی و مدارک مالکیت برای خرید یا ارسال ارائه شود. لطفاً «جعبه اصلی» را انتخاب کنید.');errors.push('فروش مادربرد فقط همراه جعبه اصلی مجاز است.');}}}errors.forEach(x=>toast(x,true));return errors.length===0};const validateStep=()=>{if(step===0&& (digits(imeiInput.value).length!==15||!detectionToken.value)){toast('IMEI را وارد و برند و مدل را با سامانه شناسایی کنید.',true);return false}if(step===1){const province=form.querySelector('[name=seller_province]'),city=form.querySelector('[name=seller_city]'),phone=digits(form.querySelector('[name=seller_phone]').value);if(phone.length!==11){toast('شماره موبایل معتبر وارد کنید.',true);return false}if(!province.value.trim()){province.focus();toast('استان مزایده‌دهنده را وارد کنید.',true);return false}if(!city.value.trim()){city.focus();toast('شهر مزایده‌دهنده را وارد کنید.',true);return false}}if(step===2&&!validateAuctionDetails())return false;return true};
 form.querySelectorAll('[data-next-step]').forEach(btn=>btn.addEventListener('click',()=>{if(validateStep())showStep(step+1)}));form.querySelectorAll('[data-prev-step]').forEach(btn=>btn.addEventListener('click',()=>showStep(step-1)));
 const power=document.getElementById('powerStatus'),online=document.getElementById('onlineFields'),offline=document.getElementById('offlineFields');document.querySelectorAll('[data-power]').forEach(btn=>btn.addEventListener('click',()=>{document.querySelectorAll('[data-power]').forEach(x=>x.classList.remove('active'));btn.classList.add('active');power.value=btn.dataset.value;online.classList.toggle('active',power.value==='on');offline.classList.toggle('active',power.value==='off')}));const repairNeeded=document.getElementById('repairNeededFields'),notRepairable=document.getElementById('notRepairableFields');document.querySelectorAll('input[name=offline_condition]').forEach(r=>r.addEventListener('change',()=>{repairNeeded.classList.toggle('active',r.value==='needs_repair'&&r.checked);notRepairable.classList.toggle('active',r.value==='not_repairable'&&r.checked)}));
 const startDate=document.getElementById('startsAtDate'),startTime=document.getElementById('startsAtTime'),endDate=document.getElementById('endsAtDate'),endTime=document.getElementById('endsAtTime');document.querySelectorAll('.money-input').forEach(input=>{const format=()=>{const n=digits(input.value);input.value=n?Number(n).toLocaleString('fa-IR'):''};input.addEventListener('input',format);format()});
 document.querySelectorAll('[data-fixed-photo]').forEach(input=>input.addEventListener('change',()=>{const file=input.files[0],label=input.closest('.fixed-photo'),preview=label.querySelector('.fixed-preview');if(!file){label.classList.remove('has-image');return}if(!['image/jpeg','image/png'].includes(file.type)||file.size>5*1024*1024){input.value='';toast('تصویر باید JPG یا PNG و حداکثر ۵ مگابایت باشد.',true);return}const url=URL.createObjectURL(file);preview.innerHTML='';const img=document.createElement('img');img.src=url;img.onload=()=>URL.revokeObjectURL(url);preview.append(img);label.classList.add('has-image')}));
 form.addEventListener('submit',e=>{const errors=[],detailsValid=validateAuctionDetails();if(!detectionToken.value)errors.push('تشخیص معتبر IMEI انجام نشده است.');if(!document.getElementById('sellerOtpToken').value)errors.push('شماره موبایل تأیید نشده است.');if(!detailsValid)errors.push('اطلاعات گوشی یا تصاویر ناقص است.');if(errors.length){e.preventDefault();errors.forEach(x=>toast(x,true));showStep(!detectionToken.value?0:(!detailsValid?2:3));return}document.querySelectorAll('.money-input').forEach(x=>x.value=digits(x.value));});
 showStep(0,false);
});
