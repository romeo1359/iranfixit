(()=>{
  const root=document.querySelector('.ix-hero-stage');
  const progress=document.querySelector('.ix-scroll-progress span');
  const reduceMotion=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if(!root)return;

  const gsap=window.gsap;
  const ScrollTrigger=window.ScrollTrigger;
  if(!gsap||!ScrollTrigger||reduceMotion)return;
  gsap.registerPlugin(ScrollTrigger);

  const activeSlide=root.querySelector('.h-hero-slide.active');
  if(activeSlide){
    const timeline=gsap.timeline({defaults:{ease:'power3.out'}});
    timeline.fromTo(activeSlide.querySelector('.h-hero-copy > *'),{y:22,opacity:0},{y:0,opacity:1,duration:.62,stagger:.08,clearProps:'transform,opacity'})
      .fromTo(activeSlide.querySelector('.h-hero-media img'),{y:18,scale:.97,opacity:0},{y:0,scale:1,opacity:1,duration:.8,clearProps:'transform,opacity'},'-=.45')
      .fromTo(activeSlide.querySelector('.ix-repair-trace'),{y:14,opacity:0},{y:0,opacity:1,duration:.55,clearProps:'transform,opacity'},'-=.4');
  }

  document.querySelectorAll('.h-section,.h-container.h-experience,.h-container.h-live-stats,.h-trust').forEach(section=>{
    gsap.fromTo(section,{y:20,opacity:.001},{y:0,opacity:1,duration:.7,ease:'power2.out',clearProps:'transform,opacity',scrollTrigger:{trigger:section,start:'top 88%',once:true}});
  });

  if(progress){
    ScrollTrigger.create({start:'top top',end:'max',onUpdate:self=>gsap.set(progress,{scaleX:self.progress})});
  }

  if(matchMedia('(hover: hover) and (pointer: fine)').matches){
    const media=root.querySelector('[data-ix-parallax]');
    const image=media?.querySelector('img');
    if(media&&image){
      media.addEventListener('pointermove',event=>{
        const box=media.getBoundingClientRect();
        const x=(event.clientX-box.left)/box.width-.5;
        const y=(event.clientY-box.top)/box.height-.5;
        gsap.to(image,{x:x*9,y:y*7,rotateY:-4+x*3,rotateX:1-y*2,duration:.5,ease:'power2.out',overwrite:true});
      });
      media.addEventListener('pointerleave',()=>gsap.to(image,{x:0,y:0,rotateY:-4,rotateX:1,duration:.8,ease:'elastic.out(1,.65)',overwrite:true}));
    }
  }
})();
