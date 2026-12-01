(function(){
  'use strict';
  var root=document.documentElement;
  var CDN='https://cdn.jsdelivr.net/npm/vazirmatn@33.0.3/fonts/webfonts/Vazirmatn%5Bwght%5D.woff2';
  var script=document.currentScript;
  var LOCAL=(script&&script.dataset.localFontUrl)||'/static/repairs/fonts/Vazirmatn%5Bwght%5D.woff2';
  var KEY='iranfixit-font-source-v2609';
  function setSource(source){root.classList.remove('ifx-font-cdn','ifx-font-local','ifx-font-system');root.classList.add('ifx-font-'+source);}
  function remember(source){try{localStorage.setItem(KEY,source)}catch(e){}}
  function timeout(ms){return new Promise(function(_,reject){setTimeout(function(){reject(new Error('font-timeout'))},ms)});}
  function load(name,url,ms){
    if(!window.FontFace||!document.fonts)return Promise.reject(new Error('FontFace unsupported'));
    var face=new FontFace(name,'url("'+url+'") format("woff2")',{style:'normal',weight:'100 900',display:'swap'});
    return Promise.race([face.load(),timeout(ms)]).then(function(loaded){document.fonts.add(loaded);return loaded;});
  }
  var cached='';try{cached=localStorage.getItem(KEY)||''}catch(e){}
  if(cached==='cdn'||cached==='local')setSource(cached);else setSource('system');
  function systemFallback(){setSource('system');remember('system');}
  function localFallback(){
    return load('IranFixit Local',LOCAL,2200)
      .then(function(){setSource('local');remember('local');})
      .catch(systemFallback);
  }
  load('IranFixit CDN',CDN,cached==='cdn'?2200:1400)
    .then(function(){setSource('cdn');remember('cdn');})
    .catch(localFallback);
})();
