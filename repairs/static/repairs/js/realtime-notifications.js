(function(){
  'use strict';
  const body=document.body;
  if(!body||body.dataset.realtimeAuth!=='1'||!('WebSocket' in window))return;
  let socket=null,retry=1000,heartbeat=null,stopped=false,audioContext=null,audioUnlocked=false,pendingAlert=false,lastSoundAt=0;
  const currentUserId=Number(body.dataset.realtimeUserId||0);
  const url=(location.protocol==='https:'?'wss://':'ws://')+location.host+'/ws/notifications/';
  const faDigits='۰۱۲۳۴۵۶۷۸۹',arDigits='٠١٢٣٤٥٦٧٨٩';
  const toEnDigits=value=>String(value||'').replace(/[۰-۹]/g,d=>String(faDigits.indexOf(d))).replace(/[٠-٩]/g,d=>String(arDigits.indexOf(d)));
  const toFaDigits=value=>String(value||'').replace(/[0-9]/g,d=>faDigits[Number(d)]);
  const CHAT_PREF_KEY='iranfixit_chat_preferences_v1';
  const NOTIFICATION_PREF_KEY='iranfixit_notification_preferences_v2';
  const chatPrefs=()=>{try{return Object.assign({sound:true,vibration:false,desktop:true},JSON.parse(localStorage.getItem(CHAT_PREF_KEY)||'{}'));}catch(_){return {sound:true,vibration:false,desktop:true};}};
  const notificationPrefs=()=>{try{return Object.assign({desktopTheme:'classic',mobileTheme:'chime',mobileVibration:true},JSON.parse(localStorage.getItem(NOTIFICATION_PREF_KEY)||'{}'));}catch(_){return {desktopTheme:'classic',mobileTheme:'chime',mobileVibration:true};}};
  const isMobileDevice=()=>window.matchMedia('(max-width: 768px)').matches||/Android|iPhone|iPad|Mobile/i.test(navigator.userAgent||'');
  const cta=()=>document.getElementById('floatingPartChatCta');
  const currentChatCount=()=>Math.max(0,parseInt(toEnDigits(cta()?.dataset.chatCount||'0').replace(/\D/g,''),10)||0);
  function setPartChatCount(count,requestId,sellerId){
    const el=cta();if(!el)return;
    const safe=Math.max(0,Number(count)||0),label=el.querySelector('[data-chat-label]');
    el.dataset.chatCount=String(safe);el.classList.toggle('blink',safe>0);el.classList.toggle('no-unread',safe===0);
    if(requestId)el.href='/repairs/parts-market/?chat='+encodeURIComponent(requestId)+(sellerId?'&chat_seller='+encodeURIComponent(sellerId):'')+'#supplierRequests';
    if(label)label.textContent=safe>0?'پیام جدید رسید':'پیام‌های قطعه';
    let badge=el.querySelector('[data-chat-badge]');
    if(safe>0){if(!badge){badge=document.createElement('b');badge.className='badge-dot';badge.dataset.chatBadge='';el.appendChild(badge);}badge.textContent=toFaDigits(safe);}else if(badge){badge.remove();}
    document.dispatchEvent(new CustomEvent('iranfixit:part-chat-unread',{detail:{count:safe,part_request_id:requestId||'',seller_id:sellerId||''}}));
  }
  window.iranfixitUpdatePartChatCount=setPartChatCount;
  async function refreshPartChatCount(){try{const response=await fetch('/repairs/parts-market/chat/unread-count/',{headers:{Accept:'application/json'},cache:'no-store'}),data=await response.json();if(data.ok)setPartChatCount(data.count,data.part_request_id,data.seller_id);}catch(_){}}
  function syncSoundButtons(){document.querySelectorAll('[data-notification-sound-toggle]').forEach(btn=>{btn.classList.toggle('is-active',audioUnlocked);btn.title=audioUnlocked?'صدای اعلان فعال است؛ برای تست کلیک کنید':'برای فعال‌سازی صدای اعلان کلیک کنید';btn.setAttribute('aria-pressed',audioUnlocked?'true':'false');const icon=btn.querySelector('[data-sound-icon]');if(icon)icon.setAttribute('data-lucide',audioUnlocked?'volume-2':'volume-x');});if(window.lucide)window.lucide.createIcons();}
  async function unlockAudio(){
    try{
      const AudioCtor=window.AudioContext||window.webkitAudioContext;if(!AudioCtor)return false;
      audioContext=audioContext||new AudioCtor();
      if(audioContext.state==='suspended')await audioContext.resume();
      audioUnlocked=audioContext.state==='running';
      if(audioUnlocked&&chatPrefs().sound){try{localStorage.setItem('iranfixit_notification_sound','enabled');}catch(_){}}
      syncSoundButtons();
      if(audioUnlocked&&pendingAlert){pendingAlert=false;playAlert(true);}
      return audioUnlocked;
    }catch(_){audioUnlocked=false;syncSoundButtons();return false;}
  }
  ['pointerdown','keydown','touchstart'].forEach(name=>document.addEventListener(name,unlockAudio,{passive:true,once:true}));
  document.querySelectorAll('[data-notification-sound-toggle]').forEach(btn=>btn.addEventListener('click',async()=>{const ok=await unlockAudio();if(ok)playAlert(true);else window.ifxToast?.warning('مرورگر اجازه پخش صدا نداد؛ تنظیم صدای سایت را بررسی کنید.');}));
  try{if(chatPrefs().sound&&localStorage.getItem('iranfixit_notification_sound')!=='disabled')unlockAudio();else syncSoundButtons();}catch(_){syncSoundButtons();}
  document.addEventListener('iranfixit:chat-preferences',e=>{const prefs=e.detail||{};if(prefs.sound)unlockAudio();syncSoundButtons();});
  function playAlert(force,themeOverride){
    const nowMs=Date.now();if(!force&&nowMs-lastSoundAt<800)return;
    if(!audioUnlocked||!audioContext||audioContext.state!=='running'){pendingAlert=true;return;}
    try{
      lastSoundAt=nowMs;
      const now=audioContext.currentTime;
      const prefs=notificationPrefs(),mobile=isMobileDevice();
      const theme=themeOverride||(mobile?prefs.mobileTheme:prefs.desktopTheme);
      if(theme==='mute')return;
      const patterns={
        classic:[[0,690,.16],[.16,920,.16]],
        chime:[[0,523,.20],[.13,659,.20],[.27,784,.24]],
        soft:[[0,440,.28],[.20,554,.30]],
        pulse:[[0,780,.10],[.12,780,.10],[.24,980,.14]],
      };
      (patterns[theme]||patterns.classic).forEach(([offset,frequency,duration])=>{const osc=audioContext.createOscillator(),gain=audioContext.createGain();osc.type=theme==='soft'?'sine':'triangle';osc.frequency.setValueAtTime(frequency,now+offset);gain.gain.setValueAtTime(.0001,now+offset);gain.gain.exponentialRampToValueAtTime(theme==='soft'?.08:.14,now+offset+.02);gain.gain.exponentialRampToValueAtTime(.0001,now+offset+duration);osc.connect(gain);gain.connect(audioContext.destination);osc.start(now+offset);osc.stop(now+offset+duration+.02);});
      if(mobile&&prefs.mobileVibration&&navigator.vibrate)navigator.vibrate([90,55,90]);
      else if(chatPrefs().vibration&&navigator.vibrate)navigator.vibrate([90,55,90]);
    }catch(_){pendingAlert=true;}
  }
  document.addEventListener('iranfixit:test-notification-sound',async event=>{const ok=await unlockAudio();if(ok)playAlert(true,event.detail?.theme||'classic');});
  window.IranFixitNotificationSound={read:notificationPrefs,playTest:async theme=>{const ok=await unlockAudio();if(ok)playAlert(true,theme);return ok;}};
  function bumpBadges(){document.querySelectorAll('[data-realtime-badge]').forEach(el=>{const current=parseInt(toEnDigits(el.textContent||'0').replace(/\D/g,''),10)||0;el.textContent=toFaDigits(current+1);el.hidden=false;});}
  function show(data){
    if(!data||data.event==='connected'||data.event==='pong')return;
    const ownMessage=Number(data.sender_id||0)>0&&Number(data.sender_id||0)===currentUserId;
    if(data.event==='part_chat'){
      if(ownMessage)return;
      setPartChatCount(currentChatCount()+Math.max(1,Number(data.unread_delta)||1),data.part_request_id,data.seller_id);
    }else if(data.event==='part_chat_state'){
      refreshPartChatCount();return;
    }
    if(!ownMessage&&data.silent!==true&&(!data.event.startsWith('part_chat')||chatPrefs().sound))playAlert();
    const level=['success','error','warning','info'].includes(data.level)?data.level:'info',toast=window.ifxToast||window.toastr;
    if(toast&&typeof toast[level]==='function')toast[level](String(data.message||''),{title:String(data.title||'اعلان جدید'),duration:6500});
    bumpBadges();
    document.dispatchEvent(new CustomEvent('iranfixit:notification',{detail:data}));
  }
  function connect(){
    if(stopped||document.visibilityState==='hidden')return;
    socket=new WebSocket(url);
    socket.onopen=()=>{retry=1000;clearInterval(heartbeat);heartbeat=setInterval(()=>{if(socket&&socket.readyState===WebSocket.OPEN)socket.send(JSON.stringify({event:'ping'}));},25000);refreshPartChatCount();};
    socket.onmessage=e=>{try{show(JSON.parse(e.data));}catch(_){}};
    socket.onclose=e=>{clearInterval(heartbeat);if(e.code===4401){stopped=true;return;}setTimeout(connect,retry);retry=Math.min(retry*2,30000);};
    socket.onerror=()=>{if(socket)socket.close();};
  }
  document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible'){refreshPartChatCount();if(!socket||socket.readyState>1)connect();}});
  window.addEventListener('beforeunload',()=>{stopped=true;clearInterval(heartbeat);if(socket)socket.close();});
  connect();
})();
