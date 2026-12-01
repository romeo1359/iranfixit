(()=>{
  const seconds=Number(window.IRANFIXIT_IDLE_TIMEOUT_SECONDS||3600);
  if(!Number.isFinite(seconds)||seconds<300)return;
  const key='iranfixit:last-user-activity';
  const timeout=seconds*1000;
  let last=Date.now(),timer=null,lastPersist=0;
  // A freshly rendered authenticated page is itself real activity. This also
  // prevents a stale timestamp from a previous login from expiring a new session.
  try{localStorage.setItem(key,String(last))}catch(e){}
  const schedule=()=>{clearTimeout(timer);const remaining=Math.max(250,timeout-(Date.now()-last));timer=setTimeout(expire,remaining)};
  const persist=()=>{const now=Date.now();last=now;if(now-lastPersist>5000){lastPersist=now;try{localStorage.setItem(key,String(now))}catch(e){}}schedule()};
  const expire=()=>{if(Date.now()-last<timeout){schedule();return}const next=location.pathname+location.search;location.assign('/login/?reason=idle&next='+encodeURIComponent(next))};
  ['pointerdown','keydown','touchstart','wheel'].forEach(name=>addEventListener(name,persist,{passive:true}));
  addEventListener('storage',e=>{if(e.key===key&&Number(e.newValue)>last){last=Number(e.newValue);schedule()}});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden&&Date.now()-last>=timeout)expire()});
  setInterval(()=>{if(document.hidden||Date.now()-last>6*60*1000)return;fetch('/session/activity/',{headers:{'X-IranFixit-User-Activity':'1','Accept':'application/json'},credentials:'same-origin',cache:'no-store'}).catch(()=>{});},5*60*1000);
  schedule();
})();
