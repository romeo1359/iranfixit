(function(){
  'use strict';
  const body=document.body;
  if(!body || body.dataset.realtimeAuth!=='1') return;
  const supported=('serviceWorker' in navigator)&&('PushManager' in window)&&('Notification' in window);
  const buttons=()=>Array.from(document.querySelectorAll('[data-web-push-toggle]'));
  let registration=null,config=null,subscription=null,busy=false;

  function csrfToken(){
    if(config?.csrf_token) return config.csrf_token;
    const item=document.cookie.split(';').map(v=>v.trim()).find(v=>v.startsWith('csrftoken='));
    return item?decodeURIComponent(item.split('=').slice(1).join('=')):'';
  }
  function toast(level,message,title){
    const api=window.ifxToast||window.toastr;
    if(api&&typeof api[level]==='function') api[level](message,{title:title||'اعلان مرورگر',duration:6500});
  }
  function permissionSettingsUrl(){
    const agent=navigator.userAgent||'';
    if(/Edg\//.test(agent)) return 'edge://settings/content/notifications';
    if(/Firefox\//.test(agent)) return 'about:preferences#privacy';
    return 'chrome://settings/content/notifications';
  }
  function showPermissionHelp(){
    if(document.querySelector('.ifx-push-help')) return;
    const layer=document.createElement('div');
    layer.className='ifx-push-help';
    layer.setAttribute('role','dialog');
    layer.setAttribute('aria-modal','true');
    layer.setAttribute('aria-labelledby','ifx-push-help-title');
    layer.innerHTML='<div class="ifx-push-help-card"><div class="ifx-push-help-icon" aria-hidden="true">i</div><h2 id="ifx-push-help-title">مجوز اعلان مسدود است</h2><p>در تنظیمات این سایت، گزینه اعلان‌ها را روی «مجاز» قرار دهید و سپس صفحه را تازه‌سازی کنید.</p><div class="ifx-push-help-actions"><button type="button" data-push-help-close>بستن</button><button type="button" class="primary" data-push-help-settings>باز کردن تنظیمات اعلان</button></div><small>اگر مرورگر صفحه تنظیمات را باز نکرد، روی آیکون کنار نشانی سایت بزنید و اعلان‌ها را فعال کنید.</small></div>';
    const close=()=>layer.remove();
    layer.querySelector('[data-push-help-close]').addEventListener('click',close);
    layer.addEventListener('click',event=>{if(event.target===layer) close();});
    layer.querySelector('[data-push-help-settings]').addEventListener('click',()=>{
      const opened=window.open(permissionSettingsUrl(),'_blank','noopener');
      if(!opened) toast('info','روی آیکون کنار نشانی سایت بزنید، «اعلان‌ها» را روی مجاز قرار دهید و صفحه را تازه‌سازی کنید.','تنظیمات اعلان');
    });
    document.body.appendChild(layer);
  }
  function b64ToUint8(value){
    const padding='='.repeat((4-value.length%4)%4);
    const raw=atob((value+padding).replace(/-/g,'+').replace(/_/g,'/'));
    return Uint8Array.from([...raw].map(ch=>ch.charCodeAt(0)));
  }
  function syncButtons(){
    buttons().forEach(btn=>{
      btn.disabled=busy||!supported||!config?.enabled;
      btn.classList.toggle('is-active',!!subscription);
      btn.classList.toggle('is-denied',supported&&Notification.permission==='denied');
      btn.setAttribute('aria-pressed',subscription?'true':'false');
      btn.title=!supported?'مرورگر اعلان پس‌زمینه را پشتیبانی نمی‌کند':!config?.enabled?'کلید Web Push روی سرور تنظیم نشده است':Notification.permission==='denied'?'باز کردن راهنمای تنظیمات اعلان':subscription?'اعلان پس‌زمینه فعال است؛ برای ارسال اعلان آزمایشی کلیک کنید':'فعال‌سازی اعلان در حالت آماده‌به‌کار';
      const icon=btn.querySelector('[data-push-icon]');
      if(icon) icon.setAttribute('data-lucide',subscription?'smartphone-nfc':'smartphone');
      const label=btn.querySelector('[data-push-label]');
      if(label) label.textContent=subscription?'اعلان پس‌زمینه فعال':'فعال‌سازی اعلان پس‌زمینه';
    });
    if(window.lucide) window.lucide.createIcons();
  }
  async function post(url,payload){
    const response=await fetch(url,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':csrfToken(),'Accept':'application/json'},body:JSON.stringify(payload||{})});
    const data=await response.json().catch(()=>({}));
    if(!response.ok||!data.ok) throw new Error(data.error||'عملیات اعلان انجام نشد.');
    return data;
  }
  function serialize(sub){
    const value=sub.toJSON();
    return {endpoint:value.endpoint,keys:value.keys||{}};
  }
  async function syncSubscription(){
    subscription=await registration.pushManager.getSubscription();
    if(subscription) await post('/account/push/subscribe/',serialize(subscription));
    syncButtons();
  }
  async function enable(){
    if(!supported) throw new Error('این مرورگر از اعلان پس‌زمینه پشتیبانی نمی‌کند.');
    if(!config?.enabled||!config.public_key) throw new Error('Web Push روی سرور فعال نشده است.');
    if(Notification.permission==='denied'){
      showPermissionHelp();
      throw new Error('مجوز اعلان این سایت در مرورگر مسدود است.');
    }
    const permission=await Notification.requestPermission();
    if(permission!=='granted'){
      if(permission==='denied') showPermissionHelp();
      throw new Error('اجازه اعلان داده نشد. تنظیمات اعلان این سایت را بررسی کنید.');
    }
    subscription=await registration.pushManager.getSubscription();
    if(!subscription){
      subscription=await registration.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:b64ToUint8(config.public_key)});
    }
    await post('/account/push/subscribe/',serialize(subscription));
    toast('success','از این پس اعلان‌ها در حالت آماده‌به‌کار نیز توسط سیستم‌عامل نمایش داده می‌شوند.','اعلان فعال شد');
  }
  async function test(){
    await post('/account/push/test/',{});
    toast('info','اعلان آزمایشی ارسال شد. ممکن است نمایش آن چند ثانیه زمان ببرد.','آزمون اعلان');
  }
  async function handleClick(){
    if(busy)return;busy=true;syncButtons();
    try{
      if(subscription) await test(); else await enable();
    }catch(error){
      let message=error.message||'فعال‌سازی اعلان انجام نشد.';
      if(/iPhone|iPad|iPod/.test(navigator.userAgent)&&!window.matchMedia('(display-mode: standalone)').matches){
        message+=' در آیفون ابتدا سایت را به Home Screen اضافه و از همان نسخه باز کنید.';
      }
      toast('warning',message,'اعلان پس‌زمینه');
    }finally{busy=false;syncButtons();}
  }
  async function init(){
    buttons().forEach(btn=>btn.addEventListener('click',handleClick));
    syncButtons();
    if(!supported)return;
    try{
      const response=await fetch('/account/push/config/',{credentials:'same-origin',headers:{Accept:'application/json'},cache:'no-store'});
      config=await response.json();
      registration=await navigator.serviceWorker.register('/service-worker.js',{scope:'/'});
      await navigator.serviceWorker.ready;
      await syncSubscription();
      navigator.serviceWorker.addEventListener('message',event=>{
        if(event.data?.type==='iranfixit-push-subscription-change') syncSubscription().catch(()=>{});
      });
    }catch(error){
      config={enabled:false};
      syncButtons();
    }
  }
  init();
})();
