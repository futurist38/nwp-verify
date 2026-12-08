/* Entry gate. The report opens only after Supabase verifies the shared key (energy_unlock). */
(()=>{
 'use strict';
 let resolve;const ready=new Promise(r=>resolve=r);
 // One store instance is shared with the editor so the unlocked anonymous session is reused.
 const access=window.energyAccess={ready,until:0,store:null};
 if(window.ENERGY_PREVIEW){resolve(true);return;}
 const store=access.store=new EnergySharedStore();
 const $=id=>document.getElementById(id);
 function open(until){access.until=until;$('energyGate').hidden=true;$('energyMain').hidden=false;resolve(true);}
 (async()=>{
  if(document.readyState==='loading')await new Promise(r=>document.addEventListener('DOMContentLoaded',r,{once:true}));
  const form=$('energyGate'),input=$('energyGateKey'),button=$('energyGateSubmit'),status=$('energyGateStatus');
  const busy=(on,text='')=>{input.disabled=button.disabled=on;status.textContent=text;};
  busy(true,'접근 권한을 확인하고 있습니다.');
  try{const until=await store.access();if(until){open(until);return;}}catch{}
  busy(false);input.focus();
  form.onsubmit=async e=>{
   e.preventDefault();const key=input.value.trim();
   if(!key){status.textContent='키를 입력하세요.';input.focus();return;}
   busy(true,'키를 확인하고 있습니다.');
   try{await store.unlock(key);input.value='';open(Date.now()+23*3600000);}
   catch(err){busy(false,err?.status===403?'키가 올바르지 않습니다.':'키 확인 서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.');input.select();}
  };
 })();
})();
