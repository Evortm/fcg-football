// Clipboard TSV is data-only; CSV downloads retain their column headers.
(()=>{const original=window.FCG.toCsv;window.FCG.toCsv=function(events,delimiter){const text=original(events,delimiter);return delimiter==='\t'?text.slice(text.indexOf('\n')+1):text;};})();
(()=>{
const video=document.getElementById('video');
/* The −5s / +5s buttons live in index.html, so laptop and phone expose the
   same seek controls. This script only wires up their click behaviour. */
for(const [id,offset]of[['secondBack',-5],['secondForward',5]]){const b=document.getElementById(id);b.onclick=()=>{video.pause();video.currentTime=Math.max(0,Math.min(video.duration||0,video.currentTime+offset));};}
const seek=document.createElement('input');seek.id='phoneSeek';seek.type='range';seek.min='0';seek.max='0';seek.step='0.001';seek.value='0';seek.setAttribute('aria-label','Seek to a moment in the video');
let dragging=false,pending=null;
function clampTime(t){return Number.isFinite(video.duration)&&video.duration>0?Math.max(0,Math.min(video.duration,t)):null;}
/* Live preview only inside the downloaded part; one clean seek on release
   keeps no-range media servers from thrashing back to 0:00 mid-drag. */
function inBuffered(t){try{for(let i=0;i<video.buffered.length;i++)if(t>=video.buffered.start(i)&&t<=video.buffered.end(i))return true;}catch(err){}return false;}
function syncSeek(){if(Number.isFinite(video.duration)&&video.duration>0)seek.max=String(video.duration);if(!dragging)seek.value=String(video.currentTime||0);seek.setAttribute('aria-valuetext',new Date((video.currentTime||0)*1000).toISOString().slice(14,23));}
function seekFromInput(){const t=clampTime(Number(seek.value));if(t==null)return;pending=t;if(inBuffered(t))video.currentTime=t;}
function commitSeek(){if(pending!=null){const t=clampTime(pending);if(t!=null)video.currentTime=t;}pending=null;}
seek.addEventListener('pointerdown',()=>{dragging=true;});seek.addEventListener('input',seekFromInput);seek.addEventListener('change',()=>{commitSeek();dragging=false;});seek.addEventListener('pointerup',()=>{dragging=false;});seek.addEventListener('pointercancel',()=>{pending=null;dragging=false;syncSeek();});seek.addEventListener('blur',()=>{pending=null;dragging=false;syncSeek();});
for(const event of ['loadedmetadata','durationchange','timeupdate','emptied'])video.addEventListener(event,syncSeek);
const menu=document.createElement('details');menu.className='phone-settings';
const summary=document.createElement('summary');summary.textContent='☰';summary.setAttribute('aria-label','Settings, reviewer, export and help');
const panel=document.createElement('div');panel.className='phone-settings-panel';menu.append(summary,panel);
let activeWeek='';try{activeWeek=(new URLSearchParams(location.search).get('week')||'').toUpperCase();}catch(err){}activeWeek=activeWeek||(window.FCG_WEEKS&&window.FCG_WEEKS.defaultWeek)||'W11';
const weekMeta=(window.FCG_WEEKS&&window.FCG_WEEKS.weeks||[]).find(w=>w.id===activeWeek)||{};
const note=document.createElement('p');note.id='phoneNote';note.textContent=(weekMeta.label||weekMeta.short||activeWeek)+' — Choose team, drill and player. Switch weeks with the Week selector in the header. Tags save on this device; export Backup JSON after tagging.';
const more=document.createElement('div');more.className='phone-frame-controls';const caption=document.createElement('span');caption.textContent='Frame stepping';more.append(caption);
const header=document.querySelector('header');const buttons=[...document.querySelector('.marker-actions').children].map(b=>[b,b.innerHTML]);
let restores=[],mounted=false,observer;
function move(node,parent){const anchor=document.createComment('phone-layout-position');node.before(anchor);restores.push(()=>anchor.replaceWith(node));parent.append(node);}
function updateTimes(){for(const [id,textId,label,zh]of[['setStart','segStart','Start','标记起点'],['setEnd','segEnd','End','标记终点']]){const b=document.getElementById(id),v=document.getElementById(textId).textContent;b.innerHTML='';const en=document.createElement('span');en.className='btn-en';en.textContent=label+' · '+v;const sm=document.createElement('small');sm.lang='zh-CN';sm.textContent=zh;b.append(en,sm);b.setAttribute('aria-label','Set '+label.toLowerCase()+' ('+zh+'), selected time '+v);}}
function mount(){if(mounted)return;mounted=true;document.body.classList.add('compact-phone');move(document.querySelector('.clip-select-wrap'),header);move(document.querySelector('.week-field'),header);header.append(menu);move(document.querySelector('.top-actions'),panel);panel.append(note,more);move(document.querySelector('#frameBack'),more);move(document.querySelector('#frameFwd'),more);move(document.querySelector('.help'),panel);document.querySelector('.timeline-wrap').prepend(seek);syncSeek();updateTimes();observer=new MutationObserver(updateTimes);observer.observe(document.querySelector('.segment'),{childList:true,subtree:true});}
function unmount(){if(!mounted)return;observer.disconnect();restores.reverse().forEach(restore=>restore());restores=[];seek.remove();menu.remove();buttons.forEach(([b,html])=>{b.innerHTML=html;b.removeAttribute('aria-label');});document.body.classList.remove('compact-phone');mounted=false;}
const phone=matchMedia('(max-width:700px)');function apply(){if(phone.matches)mount();else unmount();}phone.addEventListener('change',apply);apply();
})();
