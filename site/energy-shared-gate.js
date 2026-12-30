/* Entry gate disabled: role-based access is handled on index.html (user/admin).
 * Keeps EnergySharedStore attached on window.energyAccess for report editing compatibility.
 */
(()=>{
 'use strict';
 let resolve;const ready=new Promise(r=>resolve=r);
 const store=typeof EnergySharedStore==='function'?new EnergySharedStore():null;
 const access=window.energyAccess={ready,until:Date.now()+23*3600000,store};
 const $=id=>document.getElementById(id);
 function open(){
  const gate=$('energyGate'),main=$('energyMain');
  if(gate)gate.hidden=true;
  if(main)main.hidden=false;
  resolve(true);
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',open,{once:true});
 else open();
})();
