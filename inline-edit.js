const TEXT_COLORS=[['검정','#000000'],['빨강','#e60012'],['파랑','#0074bf'],['회색','#666666']];
function applyTextColor(colors,text,start,end,color){if(!TEXT_COLORS.some(x=>x[1]===color))return colors;if(start===end){start=0;end=text.length;}const out=colors.slice(0,text.length);for(let i=start;i<end;i++)out[i]=color;return out;}
function drawReportText(c,value,t,colors=[]){
 const date=/^(오늘예보|내일예보)/.exec(value),caption=value==='전국가중기온(전일대비 증감)',parts=[];let pos=0;
 for(const char of value){const size=caption&&pos>=6?26.6667:t.size, color=colors[pos]||(date&&pos>=date[0].length?'#e60012':t.color);c.font=`${t.bold?700:400} ${size}px ${reportFont}`;const last=parts.at(-1);if(last&&last.size===size&&last.color===color){last.char+=char;last.w=c.measureText(last.char).width;}else parts.push({char,size,color,w:c.measureText(char).width});pos+=char.length;}
 const total=parts.reduce((n,p)=>n+p.w,0);let x=t.anchor.startsWith('r')?t.x-total:t.anchor.startsWith('l')?t.x:t.x-total/2;
 c.textAlign='left';c.textBaseline='middle';for(const p of parts){c.font=`${t.bold?700:400} ${p.size}px ${reportFont}`;c.fillStyle=p.color;c.fillText(p.char,x,t.y);x+=p.w;}
}
// All report text layers are editable; pixels inside uploaded images are not text layers.
Object.assign(ReportEditor.prototype,{
 labelValue(i){if(Object.hasOwn(this.scene.labelOverrides||{},i))return this.scene.labelOverrides[i];const t=this.scene.labels[i],p=this.scene.panels?.find(p=>p.id===(t.y===169?'satellite':t.y===640?'radar':''));if(t.text.startsWith('발표시점:')&&this.scene.publicationText)return this.scene.publicationText;if(p&&t.anchor==='rm'&&(p.timeText||p.updated))return p.timeText||(Number.isFinite(Date.parse(p.time))?new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Seoul',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(p.time))+' KST':'');if(p&&t.anchor==='mm'&&p.titleText)return p.titleText;return this.scene.labelOverrides?.[i]??t.text;},
 setLabel(i,value){const t=this.scene.labels[i],p=this.scene.panels?.find(p=>p.id===(t.y===169?'satellite':t.y===640?'radar':''));this.scene.labelOverrides??={};this.scene.labelOverrides[i]=value;if(t.text.startsWith('발표시점:'))this.scene.publicationText=value;if(p&&t.anchor==='rm')p.timeText=value;if(p&&t.anchor==='mm')p.titleText=value;},
 drawLabels(){const c=this.ctx;c.save();for(const [i,t] of (this.scene.labels||[]).entries())if(!t.anomalyObject)drawReportText(c,this.labelValue(i),t,this.scene.labelColors?.[i]);c.restore();},
 inlineTarget(x,y){const label=this.anomalyLabelHit(x,y);if(label)return {type:'text',index:label.index,...label.rect,size:24,value:this.objects('text')[label.index].text};for(let i=this.objects('text').length-1;i>=0;i--){const g=this.objects('text')[i];if(g.kind==='anomaly')continue;if(x>=g.x&&x<=g.x+g.w&&y>=g.y&&y<=g.y+g.h)return {type:'text',index:i,x:g.x,y:g.y,w:g.w,h:g.h,size:32,value:g.text};}for(let i=(this.scene.labels||[]).length-1;i>=0;i--){const t=this.scene.labels[i];if(t.anomalyObject)continue;const value=this.labelValue(i);this.ctx.font=`${t.bold?700:400} ${t.size}px ${reportFont}`;const w=Math.max(12,this.ctx.measureText(value).width),left=t.anchor.startsWith('r')?t.x-w:t.anchor.startsWith('l')?t.x:t.x-w/2;if(x>=left-5&&x<=left+w+5&&Math.abs(y-t.y)<=t.size*.7)return {type:'label',index:i,x:left,y:t.y-t.size*.7,w,h:t.size*1.4,size:t.size,value};}return null;},
 startInline(e){if(!this.editing||!this.scene)return;const target=this.inlineTarget(...this.point(e));if(!target)return;e.preventDefault();this.finishInline?.(true);const scene=this.scene,box=this.canvas.getBoundingClientRect(),scale=box.width/1920,stage=this.canvas.parentElement;stage.style.position='relative';const r=stage.getBoundingClientRect(),input=document.createElement('textarea');input.className='inline-report-text';input.value=target.value;input.setAttribute('aria-label','보고서 글자 직접 수정');Object.assign(input.style,{left:(box.left-r.left+target.x*scale)+'px',top:(box.top-r.top+target.y*scale)+'px',width:Math.max(160,target.w*scale+30)+'px',height:Math.max(36,target.h*scale+12)+'px',fontSize:Math.max(13,target.size*scale)+'px'});input.maxLength=500;stage.append(input);let pendingColors=clone(target.type==='label'?this.scene.labelColors?.[target.index]||[]:this.scene.texts[target.index].colors||[]);const initialColors=JSON.stringify(pendingColors);this.inlineState={input,target,colors:pendingColors};this.updateColorTools();input.addEventListener('input',()=>{this.inlineState.colors=[];});let done=false;this.finishInline=commit=>{if(done)return;done=true;if(commit&&scene===this.scene&&(input.value!==target.value||JSON.stringify(this.inlineState.colors)!==initialColors)){this.remember();if(target.type==='label')this.setLabel(target.index,input.value);else this.scene.texts[target.index].text=input.value;if(target.type==='label'){this.scene.labelColors??={};this.scene.labelColors[target.index]=clone(this.inlineState.colors);}else this.scene.texts[target.index].colors=clone(this.inlineState.colors);this.controls();this.draw();}input.remove();this.finishInline=null;this.inlineState=null;this.updateColorTools();};input.onkeydown=ev=>{ev.stopPropagation();if(ev.isComposing)return;if(ev.key==='Escape'){ev.preventDefault();this.finishInline(false);}else if(ev.key==='Enter'&&!ev.shiftKey){ev.preventDefault();this.finishInline(true);}};input.onblur=()=>this.finishInline?.(true);input.focus();input.select();}
});
const previousPanels=ReportEditor.prototype.drawPanels;
ReportEditor.prototype.drawPanels=function(){if(!this.scene.labels)return previousPanels.call(this);const c=this.ctx;c.save();for(const p of this.scene.panels||[]){const top=p.id==='satellite'?202:659;if(p.updated){const im=this.sprites.get(p.src);if(im){c.fillStyle='white';c.fillRect(65,top,435,365);const scale=Math.min((p.custom?435:365)/im.width,365/im.height),w=im.width*scale,h=im.height*scale;c.drawImage(im,282-w/2,top+(365-h)/2,w,h);}}}c.restore();this.drawLabels();};
// A one-page PDF uses the report's own 16:9 dimensions, without browser UI or trailing whitespace.
function reportPDF(jpeg,w=1920,h=1080){return reportPDFPages([jpeg],w,h);}
function reportPDFPages(pages,w=1920,h=1080){
 if(!pages.length)throw Error('No report pages');
 const enc=new TextEncoder(),parts=[],offsets=[0];let length=0;
 const add=v=>{const bytes=typeof v==='string'?enc.encode(v):v;parts.push(bytes);length+=bytes.length;};
 const obj=(n,body)=>{offsets[n]=length;add(n+' 0 obj\n'+body+'\nendobj\n');};
 add('%PDF-1.4\n');obj(1,'<< /Type /Catalog /Pages 2 0 R >>');
 obj(2,`<< /Type /Pages /Kids [${pages.map((_,i)=>(3+i*3)+' 0 R').join(' ')}] /Count ${pages.length} >>`);
 pages.forEach((jpeg,i)=>{
  const page=3+i*3,img=page+1,content=page+2;
  obj(page,`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${w} ${h}] /Resources << /XObject << /Im0 ${img} 0 R >> >> /Contents ${content} 0 R >>`);
  offsets[img]=length;add(`${img} 0 obj\n<< /Type /XObject /Subtype /Image /Width ${w} /Height ${h} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpeg.length} >>\nstream\n`);add(jpeg);add('\nendstream\nendobj\n');
  const stream=`q ${w} 0 0 ${h} 0 0 cm /Im0 Do Q`;obj(content,`<< /Length ${enc.encode(stream).length} >>\nstream\n${stream}\nendstream`);
 });
 const start=length,count=3+pages.length*3;add(`xref\n0 ${count}\n0000000000 65535 f \n`);
 for(let n=1;n<count;n++)add(String(offsets[n]).padStart(10,'0')+' 00000 n \n');
 add(`trailer\n<< /Size ${count} /Root 1 0 R >>\nstartxref\n${start}\n%%EOF`);return new Blob(parts,{type:'application/pdf'});
}
function currentReport(){return Object.values(editors).find(ed=>!el('figure'+ed.page).hidden);}
for(const ed of Object.values(editors))ed.canvas.addEventListener('dblclick',e=>ed.startInline(e));
function saveReportPDF(all=false){
 const selected=all?[editors[1],editors[2]]:[currentReport()];
 if(selected.some(ed=>!ed?.scene)){el('status').textContent='보고서를 모두 불러온 뒤 다시 저장해 주세요.';return;}
 try{
  const pages=selected.map(ed=>{ed.finishInline?.(true);ed.draw(false);return Uint8Array.from(atob(ed.canvas.toDataURL('image/jpeg',.98).split(',')[1]),c=>c.charCodeAt(0));});
  const url=URL.createObjectURL(reportPDFPages(pages,selected[0].canvas.width,selected[0].canvas.height)),a=document.createElement('a');a.href=url;a.download=`${tfMode?'KPX_TF':'KPX_weather'}_${selected[0].day}_${all?'01-02':'0'+selected[0].page}.pdf`;a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);
 }catch{el('status').textContent='PDF를 저장하지 못했습니다. 다시 시도해 주세요.';}finally{selected.forEach(ed=>ed.draw());}
}
el('pdf').onclick=()=>saveReportPDF(false);
el('pdfAll').onclick=()=>saveReportPDF(true);
window.addEventListener('beforeprint',()=>{for(const ed of Object.values(editors)){ed.finishInline?.(true);el('figure'+ed.page).classList.toggle('print-current',!el('figure'+ed.page).hidden);ed.draw(false);}});

ReportEditor.prototype.updateColorTools=function(){const enabled=!!this.inlineState||this.selection().length===1&&this.selected?.type==='text';for(const b of this.colorButtons||[])b.disabled=!enabled;};
ReportEditor.prototype.colorText=function(color){if(this.inlineState){const q=this.inlineState;q.colors=applyTextColor(q.colors,q.input.value,q.input.selectionStart,q.input.selectionEnd,color);q.input.style.color=color;return;}if(this.selection().length===1&&this.selected.type==='text'){this.remember();const g=this.selectedObject();g.colors=applyTextColor(g.colors||[],g.text,0,g.text.length,color);this.draw();this.controls();}};
for(const ed of Object.values(editors)){
 ed.colorButtons=[];const tools=document.createElement('span');tools.className='text-color-tools';const label=document.createElement('span');label.textContent='글자색';tools.append(label);
 for(const [name,color] of TEXT_COLORS){const button=document.createElement('button');button.type='button';button.textContent=name;button.title='글자를 더블클릭하고 일부를 선택하면 해당 부분만 변경';button.style.borderBottom='3px solid '+color;button.disabled=true;button.onpointerdown=e=>e.preventDefault();button.onclick=()=>ed.colorText(color);ed.colorButtons.push(button);tools.append(button);}
 ed.node('selectionBar').append(tools);
 const controls=ed.controls.bind(ed);ed.controls=function(){controls();this.updateColorTools();};
}
// TF callouts use a real, uniformly sized font instead of stretching the
// text canvas separately in X and Y to match a short annotation rectangle.
function drawTfTextBox(c,g){
 const lines=g.text.split('\n');c.save();c.font=`700 32px ${reportFont}`;
 const widest=Math.max(1,...lines.map(line=>c.measureText(line).width));
 const size=32*Math.min(g.w/(widest+16),g.h/(lines.length*38+8));
 const pitch=size*1.1875;
 c.fillStyle='#ffffff';c.fillRect(g.x,g.y,g.w,g.h);
 c.strokeStyle='#000000';c.lineWidth=2;c.setLineDash([]);c.strokeRect(g.x+1,g.y+1,g.w-2,g.h-2);
 let offset=0;
 for(const [i,line] of lines.entries()){
  drawReportText(c,line,{x:g.x+g.w/2,y:g.y+g.h/2+(i-(lines.length-1)/2)*pitch,size,bold:true,anchor:'mm',color:'#0653b8'},(g.colors||[]).slice(offset,offset+line.length));
  offset+=line.length+1;
 }
 c.restore();
}
ReportEditor.prototype.drawText=function(g){if(g.kind==='anomaly'){const c=this.ctx,z=1,t=g.tone==='cold',color=t?'#0074bf':'#e60012',top=18*z;c.save();c.translate(g.x,g.y);c.fillStyle=t?'rgba(40,130,235,0.11)':'rgba(235,55,60,0.11)';c.fillRect(0,top,g.w,Math.max(0,g.h-top));c.strokeStyle=color;c.lineWidth=4*z;c.strokeRect(0,top,g.w,Math.max(0,g.h-top));c.restore();return;}if(tfMode){drawTfTextBox(this.ctx,g);return;}const c=this.ctx,m=this.textMetrics(g.text);c.save();c.translate(g.x,g.y);c.scale(g.w/m.w,g.h/m.h);c.fillStyle='#ffffff';c.fillRect(0,0,m.w,m.h);c.strokeStyle='#000000';c.lineWidth=3;c.setLineDash([]);c.strokeRect(1.5,1.5,m.w-3,m.h-3);let offset=0;for(const [i,line] of m.lines.entries()){drawReportText(c,line,{x:m.w/2,y:12+44*(i+.5),size:32,bold:true,anchor:'mm',color:'#0653b8'},(g.colors||[]).slice(offset,offset+line.length));offset+=line.length+1;}c.restore();};


ReportEditor.prototype.drawAnomalyLabel=function(g){const c=this.ctx,r=this.anomalyLabelRect(g),color=g.tone==='cold'?'#0074bf':'#e60012';c.save();c.fillStyle='white';c.fillRect(r.x,r.y,r.w,r.h);c.beginPath();c.rect(r.x,r.y,r.w,r.h);c.clip();drawReportText(c,g.text,{x:r.x+r.w/2,y:r.y+r.h/2,size:24,bold:true,anchor:'mm',color},g.colors);c.restore();};


