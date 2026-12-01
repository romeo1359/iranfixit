(function(){
  'use strict';
  const api={};
  async function json(url){
    const response=await fetch(url,{headers:{Accept:'application/json'},cache:'no-store',credentials:'same-origin'});
    const data=await response.json().catch(()=>({}));
    if(!response.ok||!data.ok)throw new Error(data.error||'سرویس نقشه در دسترس نیست.');
    return data;
  }
  api.reverse=(lat,lng)=>json('/repairs/map/reverse-geocode/?lat='+encodeURIComponent(lat)+'&lng='+encodeURIComponent(lng));
  api.search=async(query)=>{
    const data=await json('/repairs/map/search/?q='+encodeURIComponent(query));
    return data.results||[];
  };
  api.coordinates=(lat,lng)=>Number(lat).toFixed(7)+', '+Number(lng).toFixed(7);
  api.pickAddress=data=>String(data?.address||data?.display_name||data?.full_address||'').trim();
  window.IranFixitMaps=api;
})();
