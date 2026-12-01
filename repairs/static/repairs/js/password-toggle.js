(function(){
  function enhancePasswordInputs(root){
    (root||document).querySelectorAll('input[type="password"], input[data-password-toggle="true"]').forEach(function(input){
      if(input.dataset.passwordToggleReady==='1')return;
      const parent=input.parentElement;
      const existing=parent && (parent.querySelector('.ifx-password-toggle') || parent.querySelector('.password-toggle'));
      let button=existing;
      if(!button){
        const wrap=document.createElement('span');
        wrap.className='ifx-password-wrap';
        input.parentNode.insertBefore(wrap,input);
        wrap.appendChild(input);
        button=document.createElement('button');
        button.type='button';
        button.className='ifx-password-toggle';
        button.setAttribute('aria-label','نمایش رمز عبور');
        button.setAttribute('title','نمایش رمز عبور');
        button.innerHTML='<span aria-hidden="true">👁</span>';
        wrap.appendChild(button);
      }else{
        parent.classList.add('ifx-password-wrap');
        button.innerHTML='<span aria-hidden="true">👁</span>';
      }
      input.dataset.passwordToggleReady='1';
      button.onclick=null;
      button.removeAttribute('onclick');
      button.addEventListener('click',function(ev){
        ev.preventDefault();
        const show=input.type==='password';
        input.type=show?'text':'password';
        button.classList.toggle('is-visible',show);
        button.setAttribute('aria-label',show?'مخفی کردن رمز عبور':'نمایش رمز عبور');
        button.setAttribute('title',show?'مخفی کردن رمز عبور':'نمایش رمز عبور');
        button.innerHTML='<span aria-hidden="true">'+(show?'🙈':'👁')+'</span>';
      });
    });
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',function(){enhancePasswordInputs(document)});else enhancePasswordInputs(document);
  window.IranFixitPasswordToggle={enhance:enhancePasswordInputs};
})();
