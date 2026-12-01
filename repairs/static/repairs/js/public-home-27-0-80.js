(()=>{
  const root=document.querySelector('[data-home-hero]');
  if(!root)return;
  const slides=[...root.querySelectorAll('[data-hero-slide]')],dots=[...root.querySelectorAll('[data-hero-dot]')];
  let index=Math.max(0,slides.findIndex(x=>x.classList.contains('active'))),timer=null;
  const show=next=>{if(!slides.length)return;index=(next+slides.length)%slides.length;slides.forEach((s,i)=>s.classList.toggle('active',i===index));dots.forEach((d,i)=>{d.classList.toggle('active',i===index);d.setAttribute('aria-current',i===index?'true':'false')});};
  const restart=()=>{clearInterval(timer);if(slides.length>1&&!matchMedia('(prefers-reduced-motion: reduce)').matches)timer=setInterval(()=>show(index+1),7000)};
  root.querySelector('[data-hero-next]')?.addEventListener('click',()=>{show(index+1);restart()});
  root.querySelector('[data-hero-prev]')?.addEventListener('click',()=>{show(index-1);restart()});
  dots.forEach((dot,i)=>dot.addEventListener('click',()=>{show(i);restart()}));
  root.addEventListener('mouseenter',()=>clearInterval(timer));root.addEventListener('mouseleave',restart);
  show(index);restart();
})();
