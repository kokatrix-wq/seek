
const root=document.documentElement, page=document.querySelector('.cv-page');
let density=0;
function measure(t) {
  density=Math.max(0,Math.min(2,t));
  for (const [k,min,max,unit] of [['fs',8.1,10,'pt'],['lh',1.22,1.46,''],['gap-section',7,16,'px'],['gap-item',4,10,'px'],['pad-y',9,18,'px']])
    root.style.setProperty('--'+k,(min+(max-min)*density).toFixed(3)+unit);
  const availH=page.clientHeight-page.querySelector('header').offsetHeight-(page.querySelector(':scope > .foot-motif') ? 38 : 0);
  const main=page.querySelector('main'), side=page.querySelector('aside');
  const usedH=page.classList.contains('arch-A')?Math.max(main.scrollHeight,side.scrollHeight):main.scrollHeight;
  return {availH,usedH};
}
function publish({availH,usedH}) {
  const ratio=Math.round(100*usedH/Math.max(1,availH)), excess=Math.max(0,usedH-availH+2);
  root.dataset.fillRatio=String(ratio);root.dataset.overflow=String(excess);
  root.dataset.autofitDone='true';
  document.querySelector('#status').textContent=excess?'⚠️ Débordement résiduel (+'+(excess*25.4/96).toFixed(1)+' mm)':'✅ Calibré 1 page A4 (remplissage : '+ratio+' %)';
}
function autoFit(){
  let low=0, high=1, best=0;
  let m=measure(1);
  if(m.usedH>m.availH-2){
    for(let i=0;i<18;i++){
      const mid=(low+high)/2; m=measure(mid);
      if(m.usedH<=m.availH-2){best=mid;low=mid}else{high=mid}
    }
    m=measure(best);
  }
  publish(m);
}
function manual(delta){
  const before=density;
  const buttons=document.querySelectorAll('.no-print button');
  buttons.forEach(b=>b.disabled=true);
  const status=document.querySelector('#status');
  const bar=document.createElement('progress');
  bar.style.width='65px';
  status.replaceChildren(bar,' Ajustement de la mise en page…');
  requestAnimationFrame(()=>requestAnimationFrame(()=>{
    let result=measure(density+delta);
    const exceeds=delta>0 && result.usedH>result.availH-2;
    if(exceeds) result=measure(before);
    publish(result);
    if(parent!==window) parent.postMessage({type:'seek-paper-density',density},'*');
    if(exceeds) status.append(' · Aération limitée par le format A4.');
    buttons.forEach(b=>b.disabled=false);
    buttons[0].disabled=density<=0;
    buttons[1].disabled=exceeds || density>=2;
  }));
}
function printChecked(){if(Number(root.dataset.overflow)===0)window.print();else alert('Condensez ou raccourcissez le document avant impression.')}
document.fonts.ready.then(autoFit);
