"use strict";

const $ = id => document.getElementById(id);
const icons = {
  music:'M9 18V5l12-3v13M9 18a3 3 0 1 0-6 0 3 3 0 0 0 6 0m12-3a3 3 0 1 0-6 0 3 3 0 0 0 6 0M9 9l12-3',
  cast:'M16 21v-2a5 5 0 0 0-5-5H8a5 5 0 0 0-5 5v2M9.5 11a4 4 0 1 0 0-8 4 4 0 1 0 0 8M17 4a4 4 0 0 1 0 7m1 4a5 5 0 0 1 3 5',
  film:'M3 4h18v16H3zM7 4v16M17 4v16M3 9h4M3 15h4M17 9h4m-4 6h4M7 12h10',
  x:'M6 6l12 12M18 6 6 18',plus:'M12 5v14M5 12h14',check:'m4 12 5 5L20 6',
  image:'M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM4 17l5-5 4 4 2-2 5 5M16 7a1.5 1.5 0 1 0 .1 0',
  camera:'M4 5h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2M16 10l6-4v12l-6-4',
  wand:'m14 5 5 5L7 22l-5-5L14 5Zm-4 4 5 5M5 2v5M2.5 4.5h5M20 15v6m-3-3h6',
  play:'M5 4a1 1 0 0 1 1.5-.9l14 8a1 1 0 0 1 0 1.8l-14 8A1 1 0 0 1 5 20Z',
  download:'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  upload:'M12 16V3m-5 5 5-5 5 5M4 16v4h16v-4',
  edit:'m3 21 5-1L21 7l-4-4L4 16zM14 6l4 4', refresh:'M3 11a9 9 0 1 1 2.7 7M3 4v7h7',
  eye:'M2 12c5-10 15-10 20 0-5 10-15 10-20 0ZM12 9a3 3 0 1 0 .01 0',
  help:'M12 2a10 10 0 1 0 .1 0M9 9a3 3 0 1 1 4 2.9c-.8.3-1 1-1 2.1M12 17h.01',
  spark:'m11 3 2.5 6.5L20 12l-6.5 2.5L11 21l-2.5-6.5L2 12l6.5-2.5ZM20 2v5m-2.5-2.5h5',
};
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg'), path = document.createElementNS(ns, 'path');
  Object.entries({viewBox:'0 0 24 24',fill:'none',stroke:'currentColor','stroke-width':1.75,
    'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'})
    .forEach(([k,v])=>svg.setAttribute(k,v));
  path.setAttribute('d',icons[name]); svg.append(path);return svg;
}
document.querySelectorAll('[data-icon]').forEach(e=>e.append(icon(e.dataset.icon)));
function h(tag,cls,...children) {
  const node = document.createElement(tag);
  if(cls) node.className=cls;
  node.append(...children.flat().filter(x=>x!==undefined && x!==null && x!==false));
  return node;
}
const row=(...args)=>h('div','row between',...args);
const stack=(...args)=>h('div','stack',...args);
const small=(...args)=>h('span','small',...args);
const p=(s,cls='note')=>h('p',cls,s);
function button(label,action,cls='',symbol='') {
  const node=h('button',cls,symbol?icon(symbol):null,label);node.type='button';
  node.onclick=async event=>{
    if(node.disabled)return;
    try {await action(event);} catch(e) {notice(e.message);}
  };
  return node;
}
function pressed(btn,yes){btn.setAttribute('aria-pressed',String(yes));return btn;}
function square(label,fn,symbol='x'){
  const n=button('',fn,'square',symbol);n.title=label;n.setAttribute('aria-label',label);return n;
}
function modal(title,...children){
  $('modalTitle').textContent=title;
  $('body').replaceChildren(stack(...children));
  if(!$('modal').open)$('modal').showModal();
  $('modal').scrollTop=0;
}
const close=()=>$('modal').close();
$('close').onclick=close;
$('modal').onclick=e=>{if(e.target===$('modal') && (e.clientX<$('modal').getBoundingClientRect().left ||
 e.clientX>$('modal').getBoundingClientRect().right))close();};
let toastTimer;
function notice(text) {
  if($('modal').open) {
    $('modalError')?.remove();
    const msg=p(text,'warn');msg.id='modalError';$('body').prepend(msg);$('modal').scrollTop=0;
  } else {
    $('toast').textContent=text;$('toast').hidden=false;clearTimeout(toastTimer);
    toastTimer=setTimeout(()=>$('toast').hidden=true,4400);
  }
}
function confirmDialog(title,question,label,action,danger=false){
  const yes=button(label,async()=>{
    yes.disabled=true;
    try{await action();}finally{yes.disabled=false;}
  },danger?'danger':'strong');
  modal(title,p(question),row(button('取消',close,'outline'),yes));
}
function details(title,...content) {
  return h('details','',h('summary','',title),stack(...content));
}
function choice(label,options,selected,onchange) {
  const el=h('select');el.setAttribute('aria-label',label);
  options.forEach(([val,txt])=>el.add(new Option(txt,String(val))));
  el.value=String(selected);el.onchange=()=>onchange(el.value);return el;
}
function field(label,child){return h('label','field',h('span','caption',label),child);}
function check(label,checked,action){
  const input=h('input');input.type='checkbox';input.checked=checked;
  input.onchange=()=>action(input.checked);
  return h('label','check',input,label);
}
function area(text,label,placeholder,oninput,cls='script',rows=6){
  const input=h('textarea',cls);input.value=text||'';input.setAttribute('aria-label',label);
  input.placeholder=placeholder;input.rows=rows;input.oninput=()=>oninput(input.value);return input;
}
function getStorage(k){try{return localStorage.getItem(k);}catch{return null;}}
function setStorage(k,v){
  try {if(v===null)localStorage.removeItem(k);else localStorage.setItem(k,v);}
  catch { $('notices').replaceChildren(p('浏览器存储不可用，刷新前请手动保留草稿。','warn')); }
}
const key='tssl.studio.v2.';
const jobKey=i=>'tssl.job.'+i;
const fresh=i=>({
  i,mode:'single',text:'',ratio:'9:16',duration:6,count:4,seconds:5,durations:[],longStory:false,quality:'standard',
  refs:[],cues:[],transition:'auto',backend:'classic',shutdown:true,review:null,raw:false,jobId:null,job:null,source:null,
  request:null,writing:false,polling:false,selected:-1,error:''
});
function restore(i){
  let t=fresh(i);
  try {Object.assign(t,JSON.parse(getStorage(key+i)||'{}'));}catch{}
  t.i=i;t.writing=!!t.pendingDraft;t.jobId=getStorage(jobKey(i))||t.request?.request_id||null;
  return t;
}
function save(t){
  if(drafts[t.i]!==t)return;
  const {job,polling,writing,submitting,error,jobId,selected,mixing,...draft}=t;
  setStorage(key+t.i,JSON.stringify(draft));
  setStorage(jobKey(t.i),jobId);
}
const drafts=[0,1,2].map(restore);
let tab=Math.min(2,Math.max(0,parseInt(getStorage(key+'active'))||0)),characters=[];
let caps={max_images:9,max_seconds:24,motion:true,writer:{},video:'unconfigured'};
let machine={},lastStatusError='',loadingStatus=false;
const task=()=>drafts[tab];
const isStory=t=>t.mode==='story';
const terminal=status=>['done','failed','unknown','paused'].includes(status);
const busy=t=>t.writing||!!(t.jobId&&(!t.job||!terminal(t.job.status)));
const currentReview=t=>t.review?.signature===signature(t)?t.review:null;
const complete=t=>t.job?.status==='done';
function activeCues(t){
  if(!isStory(t))return [];
  const values=Array.from({length:t.count},(_,i)=>(t.cues?.[i]||'').trim());
  return values.some(Boolean)?values:[];
}
function lengths(t){
  return Array.from({length:t.count},(_,i)=>t.durations?.[i]??t.seconds);
}
const totalSeconds=t=>isStory(t)?lengths(t).reduce((a,b)=>a+b,0):t.duration;
const mixed=values=>values.some(x=>x!==values[0]);
const standardCap=()=>caps.story_limit??48;
const longCap=()=>Math.max(standardCap(),caps.long_story_limit??0);
const storyCap=t=>t.longStory===true?longCap():standardCap();
const storyMin=()=>caps.min_story_seconds??4;
const storyMax=()=>caps.max_story_seconds??Math.min(48,caps.max_seconds);
const temporary=t=>t.backend==='hosted_temp';
const inlineUpload=t=>t.backend==='hosted_direct';
const autoUpload=t=>inlineUpload(t)||t.backend==='hosted_s3'||temporary(t);
const hosted=t=>t.backend==='hosted'||autoUpload(t);
const libtv=t=>t.backend==='libtv';
const flashKey='star-video2.6-flash',miniKey='star-video2-mini';
const mini=t=>t.libtvModel===miniKey;
const canvasModel=t=>caps.libtv?.models?.[t.libtvModel||flashKey]||caps.libtv?.model||'Seedance 2.6 Flash';
const cloud=t=>hosted(t)||libtv(t);
const defaultUpload=()=>caps.hosted?.inline?'hosted_direct':caps.hosted?.storage?'hosted_s3':'hosted';
const imageCount=t=>t.refs.filter(r=>r.image).length;
const imageLimit=t=>libtv(t)?9:hosted(t)?(['high','hd'].includes(t.quality)?7:9):caps.max_images;
const clipMax=t=>Math.min(isStory(t)?storyMax():caps.max_seconds,libtv(t)?(mini(t)?15:30):hosted(t)?15:Infinity);
const canFrame=t=>cloud(t)?autoUpload(t)&&imageCount(t)<imageLimit(t):caps.frame;
function validTiming(t){
  if(!isStory(t))return Number.isInteger(t.duration)&&t.duration>=(libtv(t)?4:1)&&t.duration<=clipMax(t);
  return totalSeconds(t)<=storyCap(t)&&lengths(t).every((x,i)=>Number.isInteger(x)&&x>=storyMin()&&x<=(i<(t.source?.count||0)?storyMax():clipMax(t)));
}
function timingData(t){
  const values=lengths(t);
  return {seconds:values[0],...(mixed(values)?{durations:values}:{}),
    ...(t.longStory===true&&totalSeconds(t)>standardCap()?{long_story:true}:{})};
}
function timingTitle(values){
  const total=values.reduce((a,b)=>a+b,0);
  return values.length+' 段'+(mixed(values)?' · '+values.join(' + ')+' 秒':' × '+values[0]+' 秒')+' · 共 '+total+' 秒';
}
function setTiming(t,value,index=null){
  if(t!==task()||busy(t)||t.jobId)return;
  const review=currentReview(t);
  const updateHeader=(prompt,seconds)=>prompt.replace(
    /^(\[reference generation\] Create a )\d+(-second cinematic video, )/m,
    (_,start,end)=>start+seconds+end);
  if(isStory(t)){
    const locked=t.source?.count||0;
    const values=lengths(t).map((n,i)=>i<locked||(index!==null&&i!==index)?n:value);
    t.seconds=values[0];t.durations=mixed(values)?values:[];
    if(review)review.segments.forEach((s,i)=>{
      if(i<locked||s.duration_sec===values[i])return;
      s.duration_sec=values[i];s.prompt=updateHeader(s.prompt,values[i]);
    });
  }else{
    t.duration=value;
    if(review?.script)review.script=updateHeader(review.script,value);
  }
  if(review){
    review.signature=signature(t);
    review.retimed=true;
  }
  t.error='';save(t);render();
}
function signature(t){
  const time=isStory(t)?[t.count,mixed(lengths(t))?lengths(t):t.seconds,...activeCues(t)]:t.duration;
  return JSON.stringify([t.mode,t.text.trim(),t.ratio,time,
    t.refs.map(r=>[r,characters.find(c=>c.folder===r.folder)?.name,characters.find(c=>c.folder===r.folder)?.description])]);
}
async function api(path,body,method,deadline=30000,controller=new AbortController()){
  const opts={method:method||(body===undefined?'GET':'POST'),cache:'no-store'};
  if(body instanceof FormData)opts.body=body;
  else if(body!==undefined){opts.headers={'Content-Type':'application/json'};opts.body=JSON.stringify(body);}
  const timer=setTimeout(()=>controller.abort(),deadline);
  opts.signal=controller.signal;
  try{
    const res=await fetch('/api/'+path,opts);
    const data=await res.json().catch(()=>null);
    if(!res.ok||!data){
      const info=data?.detail;
      const message=Array.isArray(info)?info.map(item=>item.loc.slice(1).join('.')+' '+item.msg).join('，'):info;
      const err=new Error(message||'工作台暂时无法连接（HTTP '+res.status+'）');
      err.status=res.status;err.code=data?.code;throw err;
    }
    return data;
  }catch(e){
    if(e.name==='AbortError'||e instanceof TypeError)throw new Error('工作台连接中断或超时。请确认本地服务正在运行。');
    throw e;
  }finally{clearTimeout(timer);}
}
function switchTab(i){
  tab=i; setStorage(key+'active',String(i));render();
}
function reset(t,keep=false){
  const clean=fresh(t.i);
  if(keep){
    Object.assign(clean,{mode:t.mode,text:t.text,ratio:t.ratio,duration:t.duration,refs:t.refs,
      count:t.count,seconds:t.seconds,durations:t.durations,longStory:t.longStory,quality:t.quality,transition:t.transition,backend:t.backend,shutdown:t.shutdown,
      libtvProject:t.libtvProject,libtvModel:t.libtvModel,review:t.review,raw:t.raw,cues:t.cues});
  }
  drafts[t.i]=clean;save(clean);render();
}
function clearFinishedDraft(t){
  const id=t.jobId;
  confirmDialog('清空草稿 '+(t.i+1)+' 并返回？',
    '将清空当前草稿的创意、提示词、分镜和选图，恢复默认设置。成片、原片和角色素材都会保留，可在「作品记录」重新打开。其他草稿不受影响。',
    '确认清空并返回',()=>{
      if(task()!==t||t.jobId!==id||!complete(t))throw new Error('草稿状态已变化，请重新核对。');
      if(t.mixing)throw new Error('正在另存配乐版，请稍后再试。');
      if(t.job.storage_error)throw new Error('作品记录尚未保存，请先检查磁盘。');
      close();reset(t);
      window.scrollTo(0,0);$('idea')?.focus({preventScroll:true});
      notice('当前草稿已清空，成片保留在「作品记录」。');
    },true);
}
function newDraft(){
  const t=task();
  const empty=drafts.find(d=>!d.jobId&&!d.writing&&!d.text&&!d.refs.length&&!d.cues?.some(Boolean));
  if(empty){switchTab(empty.i);$('idea')?.focus();return;}
  if(busy(t))return notice('当前草稿在处理中，请切换到其他草稿。');
  confirmDialog('新建草稿','将清空当前草稿的输入。已提交任务及视频仍在作品记录里。','新建',()=>{close();reset(t);});
}
function showDrafts(){
  $('drafts').replaceChildren(...drafts.map((d,i)=>{
    const n=pressed(button('草稿 '+(i+1),()=>switchTab(i)),tab===i);
    if(busy(d)||complete(d))n.append(h('i',complete(d)?'dot on':'dot'));return n;
  }));
}
function filePicker(callback){
  const el=h('input');el.type='file';el.accept='.jpg,.jpeg,.png,.webp,.bmp';
  el.onchange=async()=>{if(el.files[0])try{await callback(el.files[0]);}catch(e){notice(e.message);}};
  el.click();
}
const enc=encodeURIComponent;
function imageURL(ref) {
  return ref.folder?'api/characters/'+enc(ref.folder)+'/image/'+enc(ref.image):'api/upload/'+enc(ref.image);
}
function pic(url,alt){
  const img=h('img');img.src=url;img.alt=alt;img.loading='lazy';return img;
}
async function reloadLibrary(){
  characters=(await api('characters')).characters;
}
function assign(t,ref){
  if(task()!==t||busy(t)||t.jobId)throw new Error('请在当前可编辑的草稿中选择角色。');
  const copy=t.refs.slice();
  const idx=ref.folder?copy.findIndex(r=>r.folder===ref.folder):-1;
  if(idx<0)copy.push(ref);else copy[idx]=ref;
  if(copy.length>9||copy.filter(r=>r.image).length>imageLimit(t))throw new Error('当前工作流的图片槽已满。');
  if(copy.filter(r=>r.kind==='env').length>2)throw new Error('最多使用两张场景图。');
  if(!imageCount(t)&&ref.image&&t.backend==='hosted')t.backend=defaultUpload();
  t.refs=copy;if(!imageCount(t)&&autoUpload(t))t.backend='hosted';
  t.error='';save(t);close();render();
}
function uploadRef(t,kind){
  filePicker(file=>addPicture(t,kind,file));
}
async function addPicture(t,kind,file){
  if(t!==task()||busy(t)||t.jobId)throw new Error('请先回到原草稿。');
  if(kind==='char'&&t.refs.some(r=>r.kind==='char'&&!r.folder))throw new Error('已有临时角色图，请先移除旧图。');
  const form=new FormData();form.set('file',file);form.set('kind',kind);
  const data=await api('upload',form);
  assign(t,{kind,image:data.filename});
}
function offerPicture(file){
  const t=task();
  if(t.jobId||busy(t)||$('modal').open)return;
  if(!/\.(png|jpe?g|webp|bmp)$/i.test(file.name))return notice('请使用 PNG、JPG、WebP 或 BMP 图片。');
  if(t.refs.length>=9||imageCount(t)>=imageLimit(t))return notice('图片已满，请先移除一张。');
  const src=URL.createObjectURL(file),preview=pic(src,'参考图预览');
  preview.className='pasted-picture';
  $('modal').addEventListener('close',()=>URL.revokeObjectURL(src),{once:true});
  const actions=h('div','actionrow');
  const choose=kind=>async()=>{
    for(const el of actions.children)el.disabled=true;
    try{await addPicture(t,kind,file);}
    finally{for(const el of actions.children)el.disabled=false;}
  };
  if(!t.refs.some(r=>r.kind==='char'&&!r.folder))actions.append(button('用作角色图',choose('char'),'strong','cast'));
  if(t.refs.filter(r=>r.kind==='env').length<2)actions.append(button('用作场景图',choose('env'),'outline','image'));
  if(!actions.children.length){URL.revokeObjectURL(src);return notice('临时角色图与场景图已满。');}
  modal('添加到草稿 '+(t.i+1),preview,p('按用途选择，图片先保存到本机。暂时不会发送给视频服务。'),actions);
}
function pictureShortcuts(){
  const panel=document.querySelector('.editor');
  const editing=()=>!$('modal').open&&!task().jobId&&!busy(task());
  document.addEventListener('paste',event=>{
    if(!editing()||event.clipboardData?.getData('text/plain'))return;
    const files=Array.from(event.clipboardData?.files||[]);
    if(!files.length||!files[0].type.startsWith('image/'))return;
    event.preventDefault();
    if(files.length!==1)return notice('请一次粘贴一张参考图。');
    offerPicture(files[0]);
  });
  document.addEventListener('dragover',event=>{
    if(!event.dataTransfer?.types.includes('Files')||$('modal').open)return;
    event.preventDefault();
    panel.classList.toggle('receiving',editing()&&panel.contains(event.target));
  });
  document.addEventListener('dragleave',event=>{
    if(!panel.contains(event.relatedTarget))panel.classList.remove('receiving');
  });
  document.addEventListener('drop',event=>{
    panel.classList.remove('receiving');
    if(!event.dataTransfer?.files.length||$('modal').open)return;
    event.preventDefault();
    if(!editing()||!panel.contains(event.target))return;
    if(event.dataTransfer.files.length!==1)return notice('请一次拖入一张参考图。');
    offerPicture(event.dataTransfer.files[0]);
  });
}

async function openLibrary(t=null){
  await reloadLibrary();
  const grid=h('div','libgrid'),search=h('input'),empty=p('没找到匹配的角色。','blank');
  search.type='search';search.placeholder='搜索角色名或外观描述';search.setAttribute('aria-label','搜索角色');
  search.oninput=()=>{
    const query=search.value.trim().toLowerCase();
    const cards=[...grid.children];
    for(const card of cards)card.hidden=!card.textContent.toLowerCase().includes(query);
    empty.hidden=cards.some(card=>!card.hidden);
  };
  empty.hidden=true;
  for(const c of characters){
    const photo=c.images[0]?pic(imageURL({folder:c.folder,image:c.images[0]}),c.name):c.name[0];
    const active=t?.refs.some(r=>r.folder===c.folder);
    const open=()=>openCharacter(c,t);
    const cover=button(photo,open,'libpic');cover.setAttribute('aria-label','查看'+c.name);
    grid.append(h('div','libcard',cover,
      row(h('strong','cut',c.name),small(c.images.length+' 张图')),
      p(c.description||'还没有角色描述','small thumbdesc'),
      h('div','row',button('编辑',()=>openCharacter(c,t,true),'outline'),
      t?button(active?'已选':c.images.length>1?'选图':'使用',()=>c.images.length>1?open():assign(t,{kind:'char',folder:c.folder,image:c.images[0]||''}),active?'':'strong'):null)));
  }
  modal(t?'选择出场角色':'角色仓库',
    row(p(t?'选择后，角色名和描述会写进编剧要求与视频提示词。':'当前作品已锁定。新建草稿或点「修改创意」即可选角。'),button('新角色',()=>openCharacter(null,t,true),'strong','plus')),
    characters.length>3?search:null,empty,grid.children.length?grid:h('div','blank',h('h3','','为主角建一张角色卡'),p('填写外形和动作习惯，也可以稍后补图。')),
    t&&imageLimit(t)?button('使用临时角色图',()=>uploadRef(t,'char'),'outline','image'):null);
}
function openCharacter(c,t,editing=false){
  if(editing){
    const name=h('input');name.type='text';name.maxLength=80;name.value=c?.name||'';name.placeholder='给角色取个名字';
    const desc=area(c?.description,'角色描述','写下颜色、材质、性格、动作限制等需要保留的细节。',()=>{},'',4);
    const ok=button(c?'保存资料':'创建角色',async()=>{
      if(!name.value.trim())throw new Error('请输入角色名称。');
      const body=new FormData();body.set('name',name.value.trim());body.set('description',desc.value.trim());
      ok.disabled=true;
      try{
        const changed=await api(c?'characters/'+enc(c.folder):'characters',body,c?'PUT':'POST');
        await reloadLibrary();render();openCharacter(changed,t);
      }finally{ok.disabled=false;}
    },'strong');
    const del=c?button('删除此角色',()=>confirmDialog('删除「'+c.name+'」',
      '会删除该角色的描述和全部 '+c.images.length+' 张参考图。已有成片保留，删除的角色资料无法恢复。','确认删除',async()=>{
        await api('characters/'+enc(c.folder),undefined,'DELETE');
        await reloadLibrary();render();await openLibrary(t);
      },true),'plain danger'):null;
    modal(c?'编辑角色':'创建新角色',field('角色名',name),field('角色描述',desc),
          row(button('返回仓库',()=>openLibrary(t),'outline'),ok),del);name.focus();return;
  }
  let selected=t?.refs.find(r=>r.folder===c.folder)?.image;
  if(selected===undefined||selected&&!c.images.includes(selected))selected=c.images[0]||'';
  const photos=h('div','photos');
  function draw(){
    photos.replaceChildren();
    for(const image of [...c.images,'']){
      const select=pressed(button(image?pic(imageURL({folder:c.folder,image}),c.name):'仅用文字',()=>{selected=image;draw();},'outline'),image===selected);
      select.setAttribute('aria-label',image?'使用第 '+(c.images.indexOf(image)+1)+' 张参考图':'仅用文字');
      const del=image?button('移除图片',()=>confirmDialog('删除参考图','会从角色仓库永久删除这张图片。','确认删除',async()=>{
        await api('characters/'+enc(c.folder)+'/image/'+enc(image),undefined,'DELETE');
        await reopen();
      },true),'plain tiny danger'):null;
      photos.append(h('div','photo',select,image?button('外观细节',()=>editAppearance({image,folder:c.folder},c.name,()=>openCharacter(c,t)),'plain tiny'):null,del));
    }
  }
  async function reopen(){
    await reloadLibrary();render();openCharacter(characters.find(x=>x.folder===c.folder),t);
  }
  const add=button('添加图片',()=>filePicker(async file=>{
    const form=new FormData();form.set('file',file);
    const data=await api('characters/'+enc(c.folder)+'/image',form);
    await reloadLibrary();render();c=characters.find(k=>k.folder===c.folder);selected=data.filename;draw();
  }),'outline tiny','plus');
  draw();
  const use=button('使用这个角色',()=>assign(t,{kind:'char',folder:c.folder,image:selected}),'strong','check');
  modal(c.name,row(p(c.description||'还没有角色描述，建议补充稳定的外观特征。'),button('编辑',()=>openCharacter(c,t,true),'plain','edit')),
    row(h('h3','','角色参考图'),add),photos,
    p('每个角色使用一张图。多角度的三视图可作为同一张参考。'),
    row(button('返回仓库',()=>openLibrary(t),'outline'),t?use:button('完成',close,'strong')));
}
async function editAppearance(ref,name,back=close){
  const url='characters/'+enc(ref.folder)+'/appearance/'+enc(ref.image);
  const note=await api(url);
  const input=area(note.detail,'外观细节','写清轮廓、材质、内部结构，以及多个同类物体要保留的细节。',()=>{},'',5);
  input.maxLength=400;
  modal(name+' · 外观细节',pic(imageURL(ref),name),
    p('只对应这张图。优化提示词和编剧时会带上这些细节。已写好的单片可点「加强参考图」更新，直接使用原文时保持原样。'),
    input,row(button('返回',back,'plain'),button('保存细节',async()=>{
      await api(url,{detail:input.value,sha256:note.sha256},'PUT');
      back();notice('已保存这张图的外观细节。');
    },'strong')));
}
const hasRoleImage=t=>t.refs.some(r=>r.folder&&r.image);
async function strengthen(t){
  const original=t.job,source=original?original.plans[0].script:currentReview(t)?.script;
  if(!source||busy(t))throw new Error('请先确认单片提示词。');
  const data=await api('prompt/strengthen',{...base(t),video_backend:t.backend,script:source,theme:t.text,
    cast_id:original?.cast_id||currentReview(t)?.cast_id||''});
  if(task()!==t||busy(t)||t.job!==original||(!original&&currentReview(t)?.script!==source))return;
  modal('加强参考图',p('将图片编号和外观细节写入生成稿。原片和最初输入保留。这一步不调用编剧，也不提交视频。'),
    h('pre','actual-prompt',data.script),row(button('取消',close,'plain'),button('使用这份提示词',()=>{
      if(t!==task()||busy(t)||t.job!==original)throw new Error('草稿已变化，请重新打开。');
      const next=original?fresh(t.i):t;
      if(original)hydrate(next,original);
      next.review={...(!original?next.review:{}),...data,signature:signature(next)};
      next.raw=false;drafts[t.i]=next;save(next);close();render();
      $('editor').querySelector('.script')?.scrollIntoView({block:'center'});
      notice('已更新草稿，尚未提交。');
    },'strong')));
}
function renderRefs(t){
  const list=h('div','assets');let index=0;
  for(const ref of t.refs){
    const c=ref.folder&&characters.find(c=>c.folder===ref.folder);
    const name=c?.name||ref.folder||(ref.kind==='env'?'场景图':'临时角色');
    const caption=ref.image?'图 '+(++index):'文字';
    const thumb=button(ref.image?pic(imageURL(ref),name):name[0],
      ()=>c?openCharacter(c,t):modal(name,pic(imageURL(ref),name),button('完成',close,'outline')),'thumb');
    thumb.setAttribute('aria-label','查看 '+name);
    const desc=ref.folder&&!c?'找不到角色，请重新选择':c?.description||(ref.kind==='env'?'场景与光线':c?'仅有名称，点击图片补充描述':'临时图片');
    const info=h('div','grow',h('strong','cut',name,' ',h('span','chip',caption)),p(desc,'small thumbdesc'));
    if(c&&ref.image)info.append(button('外观细节',()=>editAppearance(ref,name),'plain tiny'));
    if(cloud(t)&&c&&ref.image&&!t.review){
      info.append(button('仅用角色描述',()=>assign(t,{...ref,image:''}),'plain tiny'));
    }
    list.append(h('div','asset',thumb,info,square('移除 '+name,()=>{
      t.refs=t.refs.filter(r=>r!==ref);
      if(!imageCount(t)&&autoUpload(t))t.backend='hosted';
      save(t);render();
    })));
  }
  if(t.refs.length<9){
    list.append(button('选择角色',()=>openLibrary(t),'addref','cast'));
    if(index<imageLimit(t) && !t.refs.some(r=>r.kind==='char'&&!r.folder))
      list.append(button('角色图',()=>uploadRef(t,'char'),'addref','image'));
    if(t.refs.filter(r=>r.kind==='env').length<2&&index<imageLimit(t))
      list.append(button('场景图',()=>uploadRef(t,'env'),'addref','plus'));
  }
  const label=h('div','caption',h('span','','角色与场景'),t.refs.length?
    button('查看实际描述',()=>preview(t),'plain','eye'):small('可选 · 支持拖入或粘贴图片'));
  return h('div','field',label,list,!cloud(t)&&caps.profile==='wan22'?p('Wan 仅使用一张起始画面，建议使用单幅场景图。连续镜头会接入上一段尾帧。'):null);
}
function base(t){return {ref_images:t.refs,aspect_ratio:t.ratio};}
async function preview(t){
  const review=currentReview(t);
  if(review?.segments){
    const board=await api('story/review',boardData(t,review));
    if(t!==task()||currentReview(t)!==review)return;
    const tabs=h('div','chips'),content=stack();
    const select=i=>{
      [...tabs.children].forEach((b,n)=>pressed(b,n===i));
      const shot=board.segments[i];
      content.replaceChildren(h('h3','',shot.summary||'第 '+(i+1)+' 段'),
        p(shot.duration_sec+' 秒 · '+(shot.cut||!i?'独立开场':'按所选转场衔接')),
        h('pre','',shot.prompt));
    };
    board.segments.forEach((_,i)=>tabs.append(button('第 '+(i+1)+' 段',()=>select(i),'tiny')));
    select(0);
    modal('逐段预览',p('已按当前角色资料核对各段文字。运动衔接、实际尾帧和工作流格式会在生成时处理。'),
      tabs,content,button('返回创作',close,'strong'));
    return;
  }
  const first=review?.script||review?.segments?.[0].prompt;
  const data=await api('prompt/preview',{...base(t),video_backend:t.backend,theme:t.text||'在这里填写你的创意',script:first||t.text||'在这里填写你的创意',cast_id:review?.cast_id||''});
  modal('提示词预览',p(first?'这是按当前角色资料核对后的剧本。':'这是直接用原文生成时实际使用的文字。编剧会读取相同的角色资料。'),
    h('pre','',data.script),button('返回创作',close,'strong'));
}
function boardData(t,review){
  return {format:'tiansuluo.story.v1',story_title:review.story_title||'未命名故事',outline:t.text,
    aspect_ratio:t.ratio,cast_id:review.cast_id||'',cues:activeCues(t),
    ref_images:t.refs.map(({kind,folder,image})=>({kind:kind||'char',folder:folder||'',image:image||''})),
    segments:review.segments.map((s,i)=>({id:i+1,duration_sec:s.duration_sec,summary:s.summary||'',
      opening:s.opening||'',ending:s.ending||'',prompt:s.prompt,cut:!!s.cut}))};
}
async function exportBoard(t,review){
  const board=await api('story/review',boardData(t,review));
  const blob=new Blob([JSON.stringify(board,null,2)],{type:'application/json;charset=utf-8'});
  if(blob.size>1024*1024)throw new Error('分镜超过 1 MB，请精简过长的文字后再保存。');
  const href=URL.createObjectURL(blob),link=h('a');
  link.href=href;
  link.download='分镜_'+board.story_title.replace(/[^a-zA-Z0-9_\-\u3400-\u9fff]/g,'_').slice(0,48)+'.json';
  document.body.append(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(href),30000);
  notice('已请求下载分镜。文件含角色描述和提示词，不含图片、视频和密钥。');
}
function importBoard(t){
  const picker=h('input','board-file');picker.type='file';picker.accept='.json,application/json';
  picker.id='storyFile';
  const read=button('读取并预览',async()=>{
    const file=picker.files[0];
    if(!file||file.size>1024*1024||!file.size)throw new Error('请选择 1 MB 以内的分镜 JSON。');
    let data;
    try{data=JSON.parse((await file.text()).replace(/^\uFEFF/,''));}
    catch{throw new Error('无法读取 JSON，请使用工作台导出的分镜文件。');}
    if(picker.files[0]===file)await reviewInput(data);
  },'strong');
  function sample(label,file){
    return button(label,()=>reviewInput(async()=>{
      const res=await fetch('/static/'+file,{cache:'no-store'});
      if(!res.ok)throw new Error('示例文件未找到，请检查工作台安装目录。');
      return res.json();
    }),'outline');
  }
  const samples=[];
  if(storyMax()>=12)samples.push(sample('试用三段示例','river-story.json'));
  if(longCap()>=60&&storyMax()>=10)samples.push(sample('试用一分钟分镜','river-minute.json'));
  async function reviewInput(input){
    if(picker.disabled||!picker.isConnected)return;
    for(const el of [picker,read,...samples])el.disabled=true;
    let board;
    try{board=await api('story/review',typeof input==='function'?await input():input);}
    finally{
      for(const el of [picker,...samples])el.disabled=false;
      read.disabled=!picker.files.length;
    }
    if(!picker.isConnected||!$('modal').open||t!==task())return;
    const occupied=!!(t.text.trim()||t.review||t.refs.length||t.cues?.some(Boolean));
    const empty=drafts.find(d=>!d.jobId&&!d.writing&&!d.text&&!d.refs.length&&!d.cues?.some(Boolean));
    const target=occupied&&empty?empty:t;
    const replacing=occupied&&target===t;
    const snap=JSON.stringify(target);
    const apply=button(replacing?'替换当前草稿':'载入草稿 '+(target.i+1),()=>{
      if(drafts[target.i]!==target||target.jobId||target.writing||JSON.stringify(target)!==snap)
        throw new Error('草稿状态已改变，请重新载入。');
      const next=Object.assign(fresh(target.i),{mode:'story',text:board.outline,ratio:board.aspect_ratio,
        refs:board.ref_images,count:board.segments.length,seconds:board.segments[0].duration_sec,cues:board.cues,
        durations:board.segments.map(s=>s.duration_sec),
        cuesOpen:false});
      next.review={signature:signature(next),story_title:board.story_title,cast_id:board.cast_id,segments:board.segments};
      save(next);drafts[target.i]=next;close();switchTab(target.i);
      notice('分镜已载入。可直接修改或预览，尚未提交生成。');
    },'strong');
    modal('核对分镜',h('h3','',board.story_title),p(board.outline,'callout'),
      p(timingTitle(board.segments.map(s=>s.duration_sec))+' · '+board.aspect_ratio+
        ' · '+board.ref_images.length+' 个参考项已核对'),
      board.segments.reduce((n,s)=>n+s.duration_sec,0)>standardCap()?
        p('这份分镜超过 '+standardCap()+' 秒。载入后可手动延长本稿上限，或缩短段落。','warn'):null,
      ...board.segments.map((s,i)=>details('第 '+(i+1)+' 段 · '+s.summary,h('pre','',s.prompt))),
      p(replacing?'没有空闲草稿。继续会替换当前未提交的内容，请先确认已保存。':
        '只载入文字和本机参考项，不会调用编剧或启动算力。画质与转场恢复为默认值。',replacing?'warn':'note'),
      row(button('取消',close,'outline'),apply));
  }
  read.disabled=true;picker.onchange=()=>{read.disabled=!picker.files.length;};
  modal('导入分镜',p('选择工作台导出的 JSON。需要本机保留同一份角色资料和参考图。'),
    field('分镜文件 · 最大 1 MB',picker),read,
    samples.length?p('试试纸船的故事。示例可以直接预览和修改，无需安装编剧或连接算力。','callout'):null,
    ...samples);
}
// Only offer structured editing when the four generated lines are unambiguous.
// Plain, imported or deeply edited prompts always keep the full-text editor.
function shotFields(prompt){
  const lines=prompt.split('\n'),parts={};
  const markers={
    summary:/^\[reference generation\] Create a \d+-second cinematic video, \d+:\d+\. /,
    opening:/^Opening composition: /,action:/^Action: /,ending:/^Final composition: /
  };
  for(const [key,re] of Object.entries(markers)){
    const positions=lines.map((line,i)=>re.test(line)?i:-1).filter(i=>i>=0);
    if(positions.length!==1)return null;
    const index=positions[0],prefix=lines[index].match(re)[0];
    parts[key]={index,prefix,value:lines[index].slice(prefix.length).trim()};
  }
  return {lines,parts};
}
function editBeat(t,review,i){
  const seg=review.segments[i],next=review.segments[i+1];
  const src=shotFields(seg.prompt),following=next&&shotFields(next.prompt);
  if(!src)return notice('当前提示词使用自定义格式，请在完整提示词里修改。');
  const synced=!!(following&&!next.cut&&t.transition!=='cut'&&src.parts.ending.value&&
    src.parts.ending.value===following.parts.opening.value&&next.opening===following.parts.opening.value);
  let sync=synced;
  const labels={summary:'分镜摘要',opening:'开场画面',action:'动作与先后顺序',ending:'收尾画面'};
  const inputs={},fields=Object.entries(labels).map(([k,label])=>{
    const el=area(src.parts[k].value,label,'请填写'+label,()=>{},'beat-input',k==='summary'?2:3);
    inputs[k]=el;return field(label,el);
  });
  const apply=button('保存修改',()=>{
    if(t!==task()||t.writing||t.jobId||currentReview(t)!==review||i<(t.source?.count||0))
      throw new Error('草稿状态已变化，请重新打开分镜。');
    const changes={},lines=src.lines.slice();
    for(const [k,el] of Object.entries(inputs)){
      const value=el.value.replace(/[\r\n]+/g,' ').trim(),item=src.parts[k];
      if(!value)throw new Error('请填写'+labels[k]+'。');
      if(value===item.value)continue;
      lines[item.index]=item.prefix+value;
      if(k!=='action')changes[k]=value;
    }
    if(sync&&changes.ending){
      const opening=following.parts.opening;
      following.lines[opening.index]=opening.prefix+changes.ending;
      next.prompt=following.lines.join('\n');next.opening=changes.ending;
    }
    Object.assign(seg,changes,{prompt:lines.join('\n')});
    save(t);close();render();
    const item=$('editor').querySelectorAll('.shot')[i];
    if(item){item.open=true;item.scrollIntoView({block:'nearest'});}
    notice(sync&&changes.ending?'收尾画面已同步到下一段开场。':'已保存分镜修改。');
  },'strong');
  modal('调整第 '+(i+1)+' 段',p('只改当前提示词中的对应文字。角色资料、机位和声音保留，不重新编剧。'),
    ...fields,synced?check('收尾变化时，同时更新下一段的开场画面',true,v=>{sync=v;}):
      next?p('下一段为切镜、已独立修改或使用自定义格式，开场会保留。'):null,
    h('div','row between beat-actions',button('取消',close,'outline'),apply));
}
function renderReview(t){
  if(!t.review)return null;
  const r=currentReview(t);
  const remove=()=>{t.review=null;t.source=null;save(t);render();};
  if(!r)return h('div','warn',p('主题、分段要求、参数或角色资料有改动，旧剧本已暂停使用。',''),row(
    button('查看上次剧本',()=>modal('上次剧本',h('pre','',t.review.script||t.review.segments.map(s=>s.prompt).join('\n\n'))),'plain tiny'),
    button('放弃旧剧本',remove,'plain tiny')));
  const title=isStory(t)?(r.story_title||'故事分镜'):'生成提示词';
  const panel=stack(row(h('h2','',title),button('回到原文',remove,'plain tiny')));
  if(r.unsavedId)panel.append(h('div','warn',
    p('编剧已完成，但本机没能保存原稿。请先'+(isStory(t)?'导出分镜':'复制提示词')+'，保持启动窗口打开，检查磁盘空间和写入权限。',''),
    button('重试保存原稿',async()=>{
      const record=await api('drafts/'+r.unsavedId);
      if(record.status!=='done'||record.storage_error)throw new Error('原稿还未能保存，请保留当前内容，稍后再试。');
      if(t.review!==r)return;
      delete r.unsavedId;save(t);
      if(t===task())render();
      notice('编剧原稿已保存，保留当前编辑内容。');
    },'outline tiny','refresh')));
  if(isStory(t))panel.append(h('div','row between wrap',
    button('逐段预览',()=>preview(t),'outline tiny','eye'),
    button('导出分镜',()=>exportBoard(t,r),'outline tiny','download')),
    small('导出包含文字和角色引用，不含素材、算力设置或重拍记录。'));
  if(t.source)panel.append(p('保留前 '+t.source.count+' 段原片。重拍从第 '+(t.source.count+1)+' 段开始，原版不会被覆盖。','done'));
  if(r.adjustments?.length)panel.append(p(r.adjustments.join('。'),'callout'));
  if(r.retimed)panel.append(p('时长已更新，保留原剧本。请核对动作里手写的时间点，如需重新安排节奏可点「重新编剧」。','callout'));
  if(!r.unsavedId&&r.save_warning)panel.append(p(r.save_warning,'warn'));
  if(!isStory(t)){
    panel.append(area(r.script,'生成提示词','填写生成提示词',v=>{r.script=v;save(t);},'script',8));
    if(hasRoleImage(t))panel.append(button('加强参考图',()=>strengthen(t),'outline tiny','image'));
  }else{
    const items=h('div');
    r.segments.forEach((seg,i)=>{
      const reused=i<(t.source?.count||0);
      const title=[h('span','chip',String(i+1).padStart(2,'0')),h('span','grow',seg.summary||'分镜 '+(i+1)),small(reused?'沿用':seg.duration_sec+' 秒')];
      const edit=button('调整动作和衔接',()=>editBeat(t,r,i),'outline tiny','edit');
      edit.hidden=reused||!shotFields(seg.prompt);
      const prompt=area(seg.prompt,'第 '+(i+1)+' 段提示词','描述画面和动作',v=>{
        seg.prompt=v;edit.hidden=!shotFields(v);save(t);
      });
      prompt.readOnly=reused;
      const s=details(title,t.cues?.[i]?p('指定剧情 · '+t.cues[i],'callout'):null,
        seg.opening?p('原稿开场 · '+seg.opening):null,
        seg.ending?p('原稿收尾 · '+seg.ending):null,
        row(small('完整提示词'),edit),prompt,
        !reused&&i>0?check('这一段切换镜头，不继承上段画面',!!seg.cut,v=>{seg.cut=v;save(t);}):null);
      s.className='shot';s.open=!!t.source&&t.source.count===i;items.append(s);
    });
    panel.append(items);
  }
  return panel;
}

function cueEditor(t){
  const title=h('span');
  const count=()=>{
    const n=activeCues(t).filter(Boolean).length;
    title.textContent=n?'指定每段剧情 · 已填 '+n+' / '+t.count:'指定每段剧情（可选）';
  };
  count();
  const times=lengths(t);
  let offset=0;
  const fields=Array.from({length:t.count},(_,i)=>{
    const label='第 '+(i+1)+' 段';
    const input=area(t.cues?.[i],label+'指定剧情','留空交给编剧',value=>{
      const previous=currentReview(t);
      t.cues[i]=value;t.error='';count();save(t);
      if(previous!==currentReview(t)){
        const caret=input.selectionStart;
        drawEditor(t);
        const next=$('cue-'+i);
        next.closest('details').open=true;next.focus({preventScroll:true});next.setSelectionRange(caret,caret);
      }
      showActions(t);
    },'cue-input',2);
    input.id='cue-'+i;input.maxLength=160;
    const start=offset;offset+=times[i];
    return h('label','cue',h('span','',label,small(start+'–'+offset+' 秒')),input);
  });
  const box=details(title,p('只填需要控制的段落，例如「萤火虫飞进灯罩，灯才亮起」。其他段落由编剧衔接。时间为预计值。'),...fields);
  box.className='cue-editor';
  box.open=t.cuesOpen??(activeCues(t).length>0&&!t.review);
  box.ontoggle=()=>{if(box.isConnected){t.cuesOpen=box.open;save(t);}};
  return box;
}
function secondOptions(min,max){
  return Array.from({length:Math.max(0,max-min+1)},(_,i)=>[i+min,(i+min)+' 秒']);
}
function timingWarning(t){
  const total=totalSeconds(t),limit=storyCap(t);
  if(lengths(t).slice(t.source?.count||0).some(n=>!Number.isInteger(n)||n<storyMin()||n>clipMax(t)))
    return '请核对每段的时长，当前工作流支持 '+storyMin()+'–'+clipMax(t)+' 整秒。';
  const reduce='请至少缩短 '+(total-limit)+' 秒';
  if(limit===longCap())return '已超过 '+limit+' 秒上限，'+reduce+'。';
  if(total<=longCap())return reduce+'，或点「延至 '+longCap()+' 秒」保留全部时长。';
  return '当前上限为 '+limit+' 秒，'+reduce+'。即使延至 '+longCap()+' 秒，也需缩短 '+(total-longCap())+' 秒。';
}
function durationPanel(t){
  const story=isStory(t),total=totalSeconds(t);
  const host=h('div','timing');
  if(story){
    const values=lengths(t);
    const totalLabel=h('strong',validTiming(t)?'':'danger','共 '+total+' 秒');
    totalLabel.id='storyTotal';
    host.append(row(h('b','','逐段时长'),totalLabel));
    const bar=h('div','timing-track'),picks=h('div','timing-grid');
    picks.style.setProperty('--shots',Math.min(4,t.count));
    let offset=0;
    values.forEach((n,i)=>{
      const segment=h('span','timing-part');
      segment.style.flex=String(n);
      bar.append(segment);
      const name='第 '+(i+1)+' 段';
      const input=choice(name+'时长',secondOptions(storyMin(),Math.max(clipMax(t),n)),n,v=>{
        setTiming(t,Number(v),i);$('shotSeconds'+i)?.focus({preventScroll:true});
      });
      input.id='shotSeconds'+i;input.disabled=i<(t.source?.count||0);
      const range=offset+'–'+(offset+n)+' 秒';offset+=n;
      picks.append(h('label','timing-shot',h('span','',name),input,small(input.disabled?'沿用原片':range)));
    });
    host.append(bar,picks);
    const limit=storyCap(t),extended=limit>standardCap();
    if(longCap()>standardCap()){
      const toggle=button(extended?'恢复 '+standardCap()+' 秒':'延至 '+longCap()+' 秒',()=>{
        t.longStory=!extended;t.error='';save(t);render();
        $('storyLimitToggle')?.focus({preventScroll:true});
      },'outline tiny');
      toggle.id='storyLimitToggle';
      const controls=h('div','row wrap timing-limit',small('本稿上限 '+limit+' 秒'),toggle);
      host.append(controls);
      if(extended){
        const preset=limit>=60&&storyMax()>=10&&!t.review&&!t.source&&!t.cues?.some(c=>c?.trim())&&
          !(values.length===6&&values.every(n=>n===10));
        if(preset)controls.append(button('设为 6 段 × 10 秒',()=>{
          t.count=6;setTiming(t,10);
        },'tiny outline'));
        host.append(small('只对本稿生效。长片可能耗时更多、费用更高，实际片长按模型帧数取整。'));
      }
    }
    if(!validTiming(t))host.append(p(timingWarning(t),'warn'));
  }else{
    const presets=h('div','timing-presets');
    const values=[...new Set([6,10,15,20,clipMax(t)].filter(n=>n<=clipMax(t)))].sort((a,b)=>a-b);
    const minimum=libtv(t)?4:1;
    const select=choice('单片时长',secondOptions(Math.min(minimum,t.duration),Math.max(clipMax(t),t.duration)),t.duration,v=>{
      setTiming(t,Number(v));$('singleSeconds')?.focus({preventScroll:true});
    });
    select.id='singleSeconds';
    for(const n of values)presets.append(pressed(button(n+' 秒',()=>setTiming(t,n),'time-preset'),n===t.duration));
    const label=h('label','row',h('b','','单片时长'),small(minimum+'–'+clipMax(t)+' 秒'));
    label.htmlFor='singleSeconds';
    host.append(row(label,select),presets);
    if(!validTiming(t))host.append(p('请重新选择当前工作流支持的时长。','warn'));
  }
  if(!cloud(t)&&(story?Math.max(...lengths(t)):t.duration)>10)
    host.append(small(story&&storyCap(t)>standardCap()?'单段越长，所需显存通常也越多。':
      '长镜头可能需要更多显存和生成时间，实际片长会按模型帧数取整。'));
  return host;
}
const yuan=fen=>'¥'+(fen/100).toFixed(2);
const priceText=q=>q.seconds+' 秒预估 '+yuan(q.low_fen)+(q.high_fen===q.low_fen?'':'–'+yuan(q.high_fen));
function hostedPrice(t){
  const [,low,high]=caps.hosted.rates[t.quality];
  const seconds=isStory(t)?lengths(t).slice(t.source?.count||0).reduce((a,b)=>a+b,0):t.duration;
  return {seconds,low_fen:low*seconds,high_fen:high*seconds};
}
function hostedProblem(t){
  if(!caps.hosted?.configured)return '请在本机 .env 设置 TSSL_HOSTED_TOKEN，再点「托管说明 → 重新读取托管配置」。';
  if(temporary(t)&&!caps.hosted.temporary)return '请重启新版服务以启用临时传图。';
  if(inlineUpload(t)&&!caps.hosted.inline)return '请重启新版工作台，以启用 AutoDL 直传。';
  if(t.backend==='hosted_s3'&&!caps.hosted.storage)return '未配置私有存储，可选直传 AutoDL 或手填链接。';
  if(autoUpload(t)&&!imageCount(t))return '请选择带图的角色或改用纯文字托管。';
  if(['hd','high'].includes(t.quality)&&(!imageCount(t)||t.ratio==='1:1'))return '1080p 和 2K 需要 1–7 张参考图，画幅请选择横屏或竖屏。';
  if(t.quality==='detail'&&(!imageCount(t)||t.ratio==='1:1'))return '1088p 增强需要 1–9 张参考图，画幅请选择横屏或竖屏。';
  if(imageCount(t)>imageLimit(t))return '该画质最多支持 '+imageLimit(t)+' 张图。';
  if(hostedPrice(t).high_fen>caps.hosted.limit_fen)return '高峰估价超过本机单次上限 '+yuan(caps.hosted.limit_fen)+'，请调整时长或画质。';
  return '';
}
function hostedGuide(){
  const manage=h('a','','打开 AutoDL.Art 令牌管理 ↗');
  manage.href='https://autodl.art/large-model/tokens';manage.target='_blank';manage.rel='noopener noreferrer';
  const reload=button('重新读取托管配置',async()=>{
    reload.disabled=true;
    try{
      caps.hosted=await api('hosted/reload',{});
      close();render();
      notice(caps.hosted.configured?'已读取托管令牌，尚未验证权限。':'未读到托管令牌，请检查 .env。');
    }finally{reload.disabled=false;}
  },'strong','refresh');
  modal('接入 AutoDL 托管',
    manage,p('创建 ComfyUI 分组令牌，将它填入项目 .env 的 TSSL_HOSTED_TOKEN 并保存。点击下方按钮即可重新读取，无需重启。请勿使用实例管理令牌。'),
    p('纯文字只发提示词和参数。有图时建议选「直传 AutoDL」，工作台会在本机去除图片元数据，随任务直接发送参考图和需要的尾帧，无需图床或外链。直传失败不会切换其他方式。'),
    p('也可选自有私有存储、手填 HTTPS 链接，或逐次同意后使用 tmpfiles.org 临时公开传图。公开链接持有者可读，申请 1 小时过期。'),
    p('每段 1–15 秒，连续故事仍从 4 秒起。价格按视频秒数预估，实际以平台账单为准。单次高峰估价上限由 TSSL_HOSTED_MAX_YUAN 控制。'),
    p('选托管不会关闭正在计费的实例，请单独核对算力详情。','warn'),row(button('关闭',close,'plain'),reload));
}
function serviceChoices(){
  const classic=caps.video==='direct'?'直连 ComfyUI':caps.video==='autodl'?'租用实例 · 按开机时间':'自管服务 · 未配置';
  return [['classic',classic],['hosted','平台托管 · 按视频秒数'+(caps.hosted?.configured?'':'（未配置）')]];
}
const serviceName=t=>libtv(t)?'LibTV 画布':hosted(t)?'平台托管':caps.video==='direct'?'直连 ComfyUI':'租用实例';
function libtvLink(project){
  const a=h('a','btn outline tiny',project?'打开 LibTV 画布 ↗':'打开 LibTV ↗');
  a.href=project?'https://www.libtv.com/canvas?projectId='+encodeURIComponent(project):'https://www.libtv.com/';
  a.target='_blank';a.rel='noopener noreferrer';return a;
}
function libtvProblem(t){
  if(!caps.libtv?.installed)return '需要 LibTV 官方 CLI，安装后重新打开工作台。';
  if(!caps.libtv.signed_in)return '请先登录 LibTV，授权后点击「刷新项目」。';
  if(!/^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$/.test(t.libtvProject||''))return '请选择目标项目或填写画布项目 ID。';
  return '';
}
let libtvProjects=[];
function libtvPanel(t){
  const panel=stack(),cfg=caps.libtv;
  if(!cfg?.installed){
    const a=libtvLink();a.href='https://www.libtv.com/plugin';a.textContent='获取官方 CLI ↗';
    panel.append(row(small(libtvProblem(t)),a));return panel;
  }
  const login=button(cfg.signed_in?'重新登录':'登录 LibTV',async()=>{
    await api('libtv/login',{});
    notice('请在浏览器完成官方授权，回到这里刷新项目。');
  },'outline tiny');
  const refresh=button('刷新项目',async()=>{
    refresh.disabled=true;
    try{
      const result=await api('libtv/projects',{});
      libtvProjects=result.projects;caps.libtv=result;
      if(task()===t&&!t.jobId)render();
      notice(libtvProjects.length?'请确认接收素材的项目。':'没有找到项目，可新建画布后填写项目 ID。');
    }finally{refresh.disabled=false;}
  },'outline tiny','refresh');
  panel.append(row(small(cfg.signed_in?'选择接收草稿的画布':'请登录后刷新项目'),h('div','row',login,refresh)));
  if(cfg.models)panel.append(field('画布模型',choice('画布模型',Object.entries(cfg.models),t.libtvModel||flashKey,v=>{
    t.libtvModel=v;
    if(mini(t)&&t.quality==='high')t.quality='standard';
    save(t);render();
  })));
  panel.append(p(mini(t)?'Mini 每段 4–15 秒，最高 720p。账号权限及费用以画布为准。':
    'Seedance 2.6 Flash 可能要求会员，积分充足也可能无法生成。可选 Mini 或切换视频服务。','note'));
  const input=h('input');input.placeholder='粘贴 LibTV 画布链接或项目 ID';input.autocomplete='off';input.maxLength=512;
  input.value=t.libtvProject||'';
  input.oninput=()=>{
    let value=input.value.trim();
    if(value.startsWith('https://')){
      try{const url=new URL(value);value=/^(www\.)?(libtv\.com|liblib\.tv)$/.test(url.hostname)?url.searchParams.get('projectId')||'':'';}
      catch{value='';}
    }
    t.libtvProject=/^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$/.test(value)?value:'';
    save(t);showActions(t);
  };
  input.onblur=()=>{input.value=t.libtvProject||'';};
  if(libtvProjects.length)panel.append(field('选择画布',choice('选择画布',[['','手动填写项目 ID'],...libtvProjects.map(v=>[v.id,v.name+' · '+v.id.slice(-6)])],t.libtvProject||'',v=>{
    t.libtvProject=v;save(t);render();
  })));
  panel.append(field('画布项目 ID',input),row(small('发送草稿后在画布核价、生成，再回这里取回。'),libtvLink()));
  return panel;
}
function scriptSource(t,body){
  if(isStory(t))return body.auto_plan?'自动编剧后生成':'沿用已确认的分镜';
  return body.script?(body.script===body.theme?'使用原文':'使用已确认的提示词'):'自动优化后生成';
}
function directCheck(t){
  const status=small('仅检查本机文件，不会提交任务。');
  status.setAttribute('aria-live','polite');
  const check=button('本机检查图片',async()=>{
    check.disabled=true;status.textContent='正在本机核对和编码图片…';
    try{
      const data=await api('hosted/check-images',{...base(t),quality:t.quality,video_backend:t.backend,
        cast_id:currentReview(t)?.cast_id||''},'POST',90000);
      status.className='small';
      status.textContent=data.count+' 张图通过本机检查，编码后 '+(data.inline_bytes/1048576).toFixed(2)+
        ' / '+data.limit_bytes/1048576+' MiB。未上传，未验证平台接收。';
    }catch(e){status.className='warn';status.textContent=e.message;}
    finally{check.disabled=false;}
  },'outline tiny');
  return row(check,status);
}
function servicePanel(t){
  if(!caps.hosted)return p('正在连接旧版工作台，尚无托管选项。请在任务完成并核对实例后退出旧服务，再双击 start.bat 启用新版。','warn');
  const remote=hosted(t),direct=caps.video==='direct',managed=caps.video==='autodl';
  const connected=caps.hosted.configured;
  function choose(v){
    if(t.backend===v)return;
    if(v!=='classic'&&!hosted(t)&&t.quality==='high')t.quality='standard';
    if((v==='classic'||v==='libtv')&&['hd','detail'].includes(t.quality)||v==='libtv'&&mini(t)&&t.quality==='high')t.quality='standard';
    t.backend=v;t.transition='auto';t.error='';save(t);render();
  }
  function card(id,title,subtitle,status,selected,action){
    const node=pressed(button(h('span','',h('b','',title),small(subtitle),h('span','availability',status)),action,'route'),selected);
    node.dataset.route=id;node.setAttribute('aria-label',title+' · '+subtitle+' · '+status);
    return node;
  }
  const options=h('div','routes',
    card('classic',direct?'直连 ComfyUI':'租用实例',direct?'由你的服务管理':'按开机时间计费',
      direct||managed?'已配置 · 本机图直传':'未配置',!cloud(t),()=>choose('classic')),
    card('hosted','平台托管','按视频秒数计费',connected?'已配置 · 无需开机':'未配置 · 查看接入方法',remote,
      ()=>connected?choose(remote?t.backend:imageCount(t)?defaultUpload():'hosted'):hostedGuide()));
  if(caps.libtv){
    options.classList.add('three');
    options.append(card('libtv','LibTV 画布','在画布确认生成',!caps.libtv.installed?'需安装 CLI':caps.libtv.signed_in?'已检测到登录凭据':'需登录',libtv(t),()=>choose('libtv')));
  }
  options.setAttribute('role','group');options.setAttribute('aria-label','视频服务');
  const panel=h('div','service',row(h('b','','在哪里生成视频'),button('托管说明',hostedGuide,'plain tiny','help')),options);
  if(libtv(t))panel.append(libtvPanel(t));
  else if(remote){
    if(imageCount(t)){
      const pick=choice('托管传图方式',[['hosted_direct','直传 AutoDL · 无需图床'],['hosted_s3','自动传图 · 私有存储'+(caps.hosted.storage?'':'（未配置）')],['hosted','手动填写图片链接'],['hosted_temp','第三方图床 · 临时公开']],t.backend,choose);
      for(const opt of pick.options)opt.disabled=({hosted_direct:!caps.hosted.inline,hosted_temp:!caps.hosted.temporary,hosted_s3:!caps.hosted.storage})[opt.value]||false;
      panel.append(row(h('label','row','参考图',pick)));
      if(inlineUpload(t)&&caps.hosted.inline)panel.append(directCheck(t));
    }else if(autoUpload(t)){
      panel.append(button('改用纯文字托管',()=>choose('hosted'),'outline tiny'));
    }
    const which=({high:'H3 2K',hd:'H3 极速 1080p',detail:'H3 画质增强 1088p'})[t.quality]||(imageCount(t)?'H3 U24':'H3 文生视频');
    panel.append(row(h('b','',which),h('strong','',priceText(hostedPrice(t)))),
      small((inlineUpload(t)?'参考图随任务直接发给 AutoDL，无需公开链接。':temporary(t)?'确认后自动上传至 tmpfiles.org，申请 1 小时过期，持链接者可查看。':autoUpload(t)?'图片暂存至自己的私有存储。':imageCount(t)?'确认时填写每张图的 HTTPS 链接。':'只发送提示词和生成参数。')+
        (isStory(t)?(canFrame(t)&&t.transition!=='cut'?'可用上一段尾帧作参考。':'各段独立生成后拼接。'):'')+'不会关闭已开机的实例。'));
  }else{
    panel.append(small(managed?'适合直接用角色仓库里的图片。需要时自动开机，开机限价 ¥'+caps.max_hourly+'/小时。':
      direct?'直接向已连接的 ComfyUI 发送素材，工作台不管理开关机。':'请先连接实例或 ComfyUI，也可以选择平台托管。'));
  }
  if(currentReview(t))panel.append(p('已保留'+(isStory(t)?'分镜':'优化稿')+'，换服务无需重新编剧。','kept'));
  return panel;
}
function callLogs(){
  const link=h('a','btn outline tiny','打开 AutoDL 调用日志 ↗');
  link.href='https://www.autodl.art/large-model/call-logs';link.target='_blank';link.rel='noopener noreferrer';
  return link;
}
function hostedDialog(t,question,needLinks,unknown,action,offerRetrieval=false,needsUpload=temporary(t)){
  const fields=[],links=[];
  let approved=false;
  if(needsUpload){
    fields.push(p('将把 '+imageCount(t)+' 张参考图'+(isStory(t)?'及需要的上一段尾帧':'')+'上传到第三方 tmpfiles.org，再交给 AutoDL。申请 1 小时后过期，持链接者可查看，取消或失败也无法提前撤回。请勿使用敏感素材。','warn'),
      check('同意本次临时公开传图',false,value=>{approved=value;yes.disabled=!approved;}));
  }
  const id=h('input');id.autocomplete='off';id.placeholder='调用日志里的 task_id';
  if(unknown)fields.push(callLogs(),field('仅填写核对过的原托管任务编号',id));
  if(needLinks){
    fields.push(p((offerRetrieval?'仅取回时无需填图。':'')+'按参考图顺序，填写同一张图片的临时 HTTPS 链接，确保有效期覆盖排队和所有分段。工作台不会验证远端图像内容，也不会保存链接。'));
    t.refs.filter(r=>r.image).forEach((r,i)=>{
      const input=h('input');input.type='url';input.autocomplete='off';input.spellcheck=false;
      input.placeholder='https://…';input.maxLength=8192;links.push(input);
      fields.push(field('图 '+(i+1)+' · '+(r.folder||r.image),input));
    });
  }
  async function proceed(retrieveOnly){
    if(needsUpload&&!retrieveOnly&&!approved)throw new Error('请先确认临时公开传图。');
    const urls=retrieveOnly?[]:links.map(v=>v.value.trim());
    if(urls.some(v=>!/^https:\/\//i.test(v)))throw new Error('每张图都需要 HTTPS 链接');
    if(unknown&&!/^[a-zA-Z0-9_-]{8,128}$/.test(id.value.trim()))throw new Error('请填入正确的原任务编号');
    yes.disabled=true;if(retrieve)retrieve.disabled=true;
    try{await action(urls,id.value.trim(),retrieveOnly,needsUpload&&approved&&!retrieveOnly);}
    finally{yes.disabled=needsUpload&&!approved;if(retrieve)retrieve.disabled=false;}
  }
  const yes=button(offerRetrieval?'取回并续拍':t.jobId?'核对并续接':'开始生成',()=>proceed(false),offerRetrieval?'outline':'strong');
  const retrieve=offerRetrieval?button('只取回已提交段',()=>proceed(true),'strong'):null;
  yes.disabled=needsUpload;
  modal(t.jobId?'续接托管任务':'确认生成',p(question,'callout'),...fields,
    p('托管不操作现有实例。结果链接有效期 24 小时，请保持工作台运行。','small'),
    row(button('取消',close,'plain'),yes,retrieve));
  $('modal').addEventListener('close',()=>links.forEach(i=>i.value=''),{once:true});
}
function confirmHosted(t,body){
  const issue=hostedProblem(t);if(issue)throw new Error(issue);
  const assets=inlineUpload(t)?imageCount(t)+' 张参考图'+(isStory(t)&&canFrame(t)&&t.transition!=='cut'?'和所需尾帧':'')+'随任务直传 AutoDL，不经第三方图床。':
    temporary(t)?'无需手动填写链接。':autoUpload(t)?'将把参考图及所需尾帧暂存到自有存储，并向 AutoDL 提供限时链接。':
    imageCount(t)?'将向 AutoDL 提供下方链接。':'本次不发送图片。';
  const count=isStory(t)?t.count-(t.source?.count||0):1;
  const msg='平台托管 · '+scriptSource(t,body)+' · '+caps.hosted.rates[t.quality][0]+' · 本次生成 '+count+' 段，'+priceText(hostedPrice(t))+
    '。按平台实际账单结算。'+assets+(t.fromUnknown?' 原任务回执不明。请先核对调用日志，新提交可能重复计费。':'');
  hostedDialog(t,msg,!autoUpload(t)&&imageCount(t),false,(urls,id,only,allow)=>{close();return submit(t,body,urls,allow);});
}
function hostedResume(t){
  const j=t.job,unknown=j.status==='unknown';
  const pending=unknown||!!j.prompt_id;
  const start=j.segment_paths.length+Number(pending),remaining=j.total-start;
  const seconds=j.plans.slice(start).reduce((n,v)=>n+v.duration_sec,0);
  const [,low,high]=caps.hosted.rates[t.quality];
  const estimate=priceText({seconds,low_fen:low*seconds,high_fen:high*seconds});
  const note=(unknown?'请先对照 AutoDL 调用日志中的提交时间和内容，填入本段原编号。':'已提交的段落只按原编号查询。')+
    (remaining>0?'续拍剩余 '+remaining+' 段，'+estimate+'，按实际账单结算。'+(pending?'只取回不会提交新段落。':''):'不会重新生成。');
  hostedDialog(t,note,remaining>0&&!autoUpload(t)&&imageCount(t),unknown,async(urls,id,retrieve_only,allow)=>{
    await api('generate/'+t.jobId+'/resume',{hosted_urls:urls,task_id:id,retrieve_only,...(allow?{allow_public_upload:true}:{})});
    close();await poll(t,true);
  },pending&&remaining>0,temporary(t)&&remaining>0);
}
function renderSingleJob(t,job,idea,shots){
  const request=job||t.request||{},clip=job?.clips?.[0];
  const sent=clip?.prompt||job?.current_prompt;
  const prompt=sent||job?.plans?.[0]?.script||request.script||currentReview(t)?.script;
  const observed=!!(clip||job?.prompt_id||job?.prompt_ids?.length);
  const state=libtv(t)?'LibTV 画布提示词':observed?'已提交的提示词':job?.status==='unknown'?'回执待核对':job?.status==='failed'?'本次任务提示词':
    job?.submitting?'正在提交的提示词':prompt?'本次生成提示词':'正在准备提示词';
  const label=request.script&&request.script===idea?'原文模式':request.script?'已确认稿':'自动编剧';
  const panel=stack(row(h('h2','',state),h('span','chip',serviceName(t))),
    row(small(label+' · '+(request.duration_sec||t.duration)+' 秒 · '+t.ratio),small(prompt?prompt.length+' 字':'')),shots);
  if(prompt){
    panel.append(h('pre','actual-prompt',prompt));
    if(idea&&idea!==prompt)panel.append(details('查看最初输入',p(idea,'callout')));
  }else{
    panel.append(p('编剧完成后会在这里显示用于生成的完整提示词。'),details('查看最初输入',p(idea)));
  }
  return panel;
}
function drawEditor(t){
  const target=$('editor');
  if(t.jobId){
    const job=t.job;
    const info=job?.display_title||job?.story?.story_title||t.review?.story_title||(isStory(t)?'连续故事':'单条视频');
    const items=job?.story?.segments||job?.segments||[];
    const text=job?.outline||job?.theme||t.text||'正在读取原任务…';
    const shots=job?.cast?.length?h('div','chips',job.cast.map(c=>h('span','chip',c.name||(c.kind==='env'?'场景图':'角色图'),c.picture?' · 图 '+c.picture:' · 文字'))):null;
    if(!isStory(t)&&(job?.total||1)===1){
      target.replaceChildren(renderSingleJob(t,job,text,shots));
      return;
    }
    const plan=h('div');
    for(let i=0;i<(job?.total||0);i++){
      const clip=job.clips?.[i];
      const active=i===job.segment_paths.length;
      const live=active&&(job.prompt_id||job.submitting)?job.current_prompt:null;
      const script=clip?.prompt||live||job.plans?.[i]?.script||items[i]?.prompt||job.script;
      const name=isStory(t)?(items[i]?.summary||'第 '+(i+1)+' 段'):'生成提示词';
      const label=h('span','grow',name);
      const link=job.links?.[i];
      const status=i<job.reuse_count?'沿用原片':({frame:'尾帧',motion:'运动衔接',cut:i===0?'开场':'切镜'})[link];
      const btn=button('播放',()=>{t.selected=i;showPlayer(t);},'tiny','play');
      const rowText=[h('span','chip',String(i+1).padStart(2,'0')),label,
        clip?h('span','chip',clip.seconds.toFixed(1)+'s'):small('待完成')];
      const contents=[row(p(status||''),clip?btn:null),job.cues?.[i]?p('指定剧情 · '+job.cues[i],'callout'):null,
        script?h('pre','',script):p('分镜准备中')];
      if(isStory(t)&&i>0&&complete(t))
        contents.push(button('从第 '+(i+1)+' 段重拍',()=>revise(t,i),'outline','refresh'));
      const item=details(rowText,...contents);
      item.className='shot';item.open=active&&!complete(t);plan.append(item);
    }
    target.replaceChildren(stack(
      row(h('h2','',info),h('span','chip',serviceName(t)+' · '+(job?.total||t.count)+' 段')),
      shots,plan,details('查看最初输入',p(text,'callout'))));
    return;
  }
  const story=isStory(t);
  const modes=h('div','tabs modes',...[['single','单条视频','camera'],['story','连续故事','film']].map(([mode,label,sym])=>
    pressed(button(label,()=>{
      if(t.mode===mode)return;
      t.mode=mode;t.raw=false;t.error='';save(t);render();
    },'',sym),t.mode===mode)));
  const counter=small(t.text.length+' 字');let previous=currentReview(t);
  const idea=area(t.text,story?'故事主题':'画面描述',story?
    '写下一个故事主题。比如，小小的毛绒玩偶在山坡上捡到一颗星星，想送它回家。':
    '想拍什么？试试写下主角、动作和环境。比如，夕阳下，一只蓝蝴蝶轻轻落在毛绒玩偶的头顶。',v=>{
    t.text=v;counter.textContent=v.length+' 字';
    save(t);
    if(previous!==currentReview(t)){
      const active=idea.selectionStart;
      drawEditor(t);$('idea').focus();$('idea').setSelectionRange(active,active);
    }
    showActions(t);
  },'idea',3);idea.id='idea';
  const sample=button('填入示例',()=>{
    const who=t.refs.map(r=>characters.find(c=>c.folder===r.folder)?.name).find(Boolean)||'黄色毛绒玩偶';
    const apply=()=>{t.text=story?
      '蓝紫色的微缩山坡上，一颗暖金色水晶五角星落到'+who+'面前。它用头顶把星星弹回夜空，金色尾光越飞越远，星星缩成一个小光点，在天边温柔地闪烁回应。萤火与柔光，童话电影，无字无对白。':
      '夕阳下，'+who+'站在白色雏菊花田里。一只亮蓝色蝴蝶从右边飞来，轻轻落在它头顶。它好奇地向上看，轻轻歪了歪身体。微距电影，浅景深，温暖柔光，无文字无对白。';
      save(t);close();render();};
    if(t.text.trim())confirmDialog('使用示例','将替换当前输入的主题。','填入',apply);
    else apply();
  },'plain','spark');
  const writerLabel=canWrite()?caps.writer.label:'设置编剧';
  const prompt=h('div','field',
    h('div','caption',h('label','',story?'故事主题':'画面描述'),
      h('div','row wrap',story?button('导入分镜',()=>importBoard(t),'plain','upload'):null,sample)),
    h('div','promptbox',idea,row(button(writerLabel+(canWrite()&&caps.writer.provider==='local'?' · 无需云算力':''),openWriter,'hint plain writer-link','wand'),
      counter)));
  prompt.querySelector('label').htmlFor='idea';
  prompt.lastChild.lastChild.classList.add('promptfoot');
  const range=(from,to,suffix)=>Array.from({length:to-from+1},(_,i)=>[i+from,(i+from)+' '+suffix]);
  const update=(k,v)=>{t[k]=v;t.error='';save(t);render();};
  const opts=h('div','options'+(story?' story':''),
    field('画幅',choice('画幅',[['9:16','9:16 竖屏'],['16:9','16:9 横屏'],['1:1','1:1 方形']],t.ratio,v=>update('ratio',v))),
    story?field('段数',choice('段数',range(2,6,'段'),t.count,v=>update('count',Number(v)))):null,
    story?field(t.source?'重拍时长':'统一时长',choice('统一时长',
      [...(mixed(lengths(t))?[['mixed','各段不同']]:[]),...secondOptions(storyMin(),clipMax(t))],
      mixed(lengths(t))?'mixed':t.seconds,v=>{if(v!=='mixed')setTiming(t,Number(v));})):null,
    field('画质',choice('画质',libtv(t)?[['draft','480p'],['standard','720p'],...(mini(t)?[]:[['high','1080p']])]:hosted(t)?[['draft','480p'],['standard','768p'],
      ...(caps.hosted?.rates.detail?[['detail','1088p · 增强']]:[]),...(caps.hosted?.rates.hd?[['hd','1080p · 极速']]:[]),['high','2K · 1440p']]:
      [['draft','草稿'],['standard','标准'],['high','高清']],t.quality,v=>update('quality',v))));
  if(story&&t.source)opts.querySelector('[aria-label="段数"]').disabled=true;
  const settings=h('div','settings');
  if(story){
    const transitions=[['auto','自动衔接'],['frame','沿用尾帧'],['cut','独立镜头']];
    if(!canFrame(t))transitions.splice(1,1);
    if(caps.motion&&!cloud(t))transitions.splice(1,0,['motion','运动与声音']);
    if(cloud(t)&&!transitions.some(([v])=>v===t.transition))t.transition='auto';
    if(cloud(t))transitions[0][1]=canFrame(t)?'自动 · 尾帧参考':'自动 · 独立镜头';
    settings.append(row(h('label','row','转场',choice('转场',transitions,t.transition,v=>update('transition',v))),
      p('按段生成 · 自动合成')));
  }else if(!currentReview(t)){
    settings.append(row(check('直接用原文，跳过编剧',t.raw||!canWrite(),v=>update('raw',v)),
      button('预览提示词',()=>preview(t),'plain tiny','eye')));
  }
  if(!cloud(t)&&caps.video==='autodl'){
    settings.append(row(check('完成后关闭本工作台启动的实例',t.shutdown,v=>{t.shutdown=v;save(t);}),
      button('算力详情',openCompute,'plain tiny')));
  }
  target.replaceChildren(...[modes,prompt,renderRefs(t),servicePanel(t),opts,durationPanel(t),story?cueEditor(t):null,settings,renderReview(t)].filter(Boolean));
  if(t.writing){
    target.querySelectorAll('button,select,textarea,input').forEach(el=>el.disabled=true);
  }
}
function canWrite(){return !writerBusy()&&!!caps.writer.configured&&!((caps.video==='direct'||cloud(task()))&&caps.writer.provider==='autodl');}
function showActions(t){
  $('feedback').replaceChildren(...(t.error?[p(t.error,'fail')]:[]));
  const actions=$('actions');actions.replaceChildren();
  if(t.jobId){
    if(!t.job&&t.error){
      const retry=button('核对原任务',()=>poll(t,true),'outline','refresh');
      const again=t.request?button('按原编号重连',()=>submit(t,t.request),'strong'):null;
      actions.append(h('div','actionrow',retry,again),p('仅用原请求编号向本机核对，可避免断线后重复生成。'),
        button('回到草稿',()=>confirmDialog('返回草稿','请先在作品记录中核对原任务。继续操作会解除这个草稿与原任务的关联。','确认',()=>{close();reset(t,true);}), 'plain'));
    }else if(t.job&&terminal(t.job.status)){
      const btns=h('div','actionrow');
      if(t.job.can_retry_start){
        btns.append(button('用原分镜重连',()=>confirmDialog('使用原分镜重试',
          '此前尚未提交视频。工作台将再次连接算力并继续生成，如需开机会按量计费。','重试',async()=>{
            await api('generate/'+t.jobId+'/retry-start',{});close();await poll(t,true);
          }),'strong','refresh'));
      }
      if(['paused','unknown'].includes(t.job.status)){
        if(libtv(t)){
          btns.append(libtvLink(t.libtvProject),button('取回并保存',async()=>{
            await api('generate/'+t.jobId+'/resume',{retrieve_only:true});
            await poll(t,true);
          },'strong','download'));
        }else btns.append(button('核对并续接任务',()=>hosted(t)?hostedResume(t):resume(t),'strong','refresh'));
        if(caps.hosted?.inline&&hosted(t)&&!inlineUpload(t)&&t.job.status==='unknown'&&imageCount(t)&&
           !isStory(t)&&t.job.plans?.length===1)
          btns.append(button('复制为直传草稿',()=>revise(t,0,true),'outline','edit'));
        if(!cloud(t)&&!t.job.released)actions.append(button('我已核对，解除关机保护',()=>release(t),'plain danger'));
      }
      if(t.job.mode==='story'&&t.job.segment_paths.length>0 &&
         (complete(t)||t.job.status==='failed'||t.job.released)){
        const n=Math.min(t.job.segment_paths.length,t.job.total-1);
        if(n>0)btns.append(button('从第 '+(n+1)+' 段重拍',()=>revise(t,n),'outline','refresh'));
      }
      btns.append(button('修改创意',()=>revise(t,0),'outline','edit'));
      if(complete(t))btns.append(button('清空并返回',()=>clearFinishedDraft(t),'outline'));
      if(t.job.status==='done'&&t.job.mode==='single'&&t.job.plans?.length===1&&hasRoleImage(t))
        btns.append(button('加强参考图',()=>strengthen(t),'outline','image'));
      if(caps.hosted&&(t.job.status==='done'||libtv(t)&&t.job.status==='paused')&&(t.job.mode==='story'?
        (t.job.story?.segments||t.job.segments)?.length:t.job.plans?.length===1)){
        btns.append(button('同稿换服务',()=>compareDraft(t),'outline'));
      }
      actions.append(btns);
    }else actions.append(p('可切换草稿。请保持工作台服务运行，电脑不要进入睡眠。'));
    return;
  }
  const story=isStory(t),r=currentReview(t),ready=t.text.trim()&&validTiming(t);
  const noWriter=!canWrite(),raw=!story&&(t.raw||noWriter)&&!r;
  const write=button(t.writing?'编剧中…':r?'重新编剧':story?'先看分镜':'优化提示词',()=>draft(t),'outline','wand');
  write.disabled=!ready||t.writing||noWriter;
  const num=story?t.count-(t.source?.count||0):1;
  const label=t.source?'重拍 '+num+' 段':story?(r?'生成 '+num+' 段并合成':'一键成片'):raw?'原文生成':r?'按剧本生成':'一键成片';
  const launch=button(libtv(t)?'发送到 LibTV 画布':label,()=>askSubmit(t),'strong','play');
  if(t.fromUnknown)actions.append(row(p('原任务回执待核对。再次生成可能重复计费。','warn'),callLogs()));
  launch.disabled=!ready||t.writing||!!(t.review&&!r)||(!r&&story&&noWriter)||
    (libtv(t)?!!libtvProblem(t):hosted(t)?!!hostedProblem(t):caps.video==='unconfigured');
  actions.append(h('div','actionrow',write,launch));
  if(t.writing){
    const status=t.draftProgress;
    const detail=status?(status.total>1?'已写完 '+status.completed+' / '+status.total+' 段 · ':'')+'已收到 '+status.chars+' 字符':'正在编剧';
    if(status&&status.total>1){
      const bars=h('div','progress');
      for(let i=0;i<status.total;i++)bars.append(h('span',i<status.completed?'complete':i===status.completed?'pending':''));
      actions.append(bars);
    }
    actions.append(p(detail+(t.elapsed?' · '+t.elapsed+' 秒':'')+'。可以切换草稿，刷新后会继续查询。','callout'));
  }
  else if(libtv(t))actions.append(p(libtvProblem(t)||'只创建画布草稿。请在 LibTV 确认费用并生成，保留节点名以便取回。',libtvProblem(t)?'warn':'note'));
  else if(hosted(t))actions.append(p(hostedProblem(t)||'托管按视频秒数计费。确认前不会提交，已有实例请另行核对。',hostedProblem(t)?'warn':'note'));
  else if(caps.video==='unconfigured')actions.append(p(caps.hosted?.configured?'托管令牌已配置，请选择「平台托管」。':'连接视频服务后即可生成。'));
  else if(story&&noWriter&&!r)actions.append(p('故事拆段需要编剧，请接入本机模型或独立接口。','warn'));
  else if(caps.video==='autodl')actions.append(p('编剧预览不会开机。提交视频时如需启动，会先显示计费提示。'));
}
async function draft(t){
  if(t.writing||t.jobId)return;
  if(!t.text.trim())throw new Error('请先写下主题。');
  if(!validTiming(t))throw new Error('请先核对时长。');
  const fields=isStory(t)?{outline:t.text,count:t.count,...timingData(t),cues:activeCues(t)}:{theme:t.text,duration_sec:t.duration};
  t.elapsed=0;t.draftProgress=null;t.pendingDraft={id:requestID(),signature:signature(t),body:{...base(t),mode:t.mode,...fields}};
  t.error='';t.writing=true;save(t);render();
  await pollDraft(t,true);
}
async function pollDraft(t,create=false){
  if(!t.pendingDraft||t.polling)return;
  t.polling=true;
  const pending=t.pendingDraft;
  try{
    const reply=await api('drafts/'+pending.id,create?pending.body:undefined);
    if(t!==drafts[t.i]||pending!==t.pendingDraft)return;
    t.error='';
    if(reply.status==='writing'){
      t.draftProgress=reply.progress||null;
      const elapsed=Math.max(0,Math.floor(Date.now()/1000-reply.started_at));
      t.elapsed=elapsed;
      return;
    }
    if(reply.status==='done'){
      t.review={...reply.result,signature:pending.signature};
      if(reply.storage_error)t.review.unsavedId=pending.id;
      t.source=null;t.raw=false;
    }else t.error=reply.message||'编剧任务未完成。';
    t.pendingDraft=null;t.writing=false;t.draftProgress=null;
  }catch(e){
    t.error=e.message;
    if([400,404,409,422,429,507].includes(e.status)){
      t.writing=false;t.pendingDraft=null;
    }
  }finally{
    t.polling=false;
    if(drafts[t.i]!==t)return;
    if(!t.writing)save(t);
    watchProgress();
    if(t===task()){
      if(!t.writing){
        render();
        if(!t.error)$('actions').scrollIntoView({block:'nearest',behavior:'smooth'});
      }else showActions(t);
    }else showDrafts();
  }
}
function requestID(){
  return Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('');
}
function requestFor(t){
  const r=currentReview(t),story=isStory(t);
  if(!validTiming(t))throw new Error('请先核对时长。');
  if(!t.text.trim()||t.review&&!r)throw new Error('请检查主题及角色设定，重新编剧后再提交。');
  const body={...base(t),request_id:requestID(),cast_id:r?.cast_id||'',quality:t.quality,
    ...(cloud(t)?{video_backend:t.backend}:{}),...(libtv(t)?{libtv_project:t.libtvProject,libtv_model:t.libtvModel||flashKey}:{}),
    shutdown_after:!cloud(t)&&caps.video==='autodl'&&t.shutdown};
  if(!story)return {...body,theme:t.text,duration_sec:t.duration,script:r?.script||((t.raw||!canWrite())?t.text:'')};
  return {...body,outline:t.text,story_title:r?.story_title||'',count:t.count,...timingData(t),cues:activeCues(t),transition:t.transition,auto_plan:!r,
    segments:r?.segments||[],source_job_id:t.source?.id||'',reuse_count:t.source?.count||0};
}
function askSubmit(t){
  const body=requestFor(t);
  if(libtv(t)){
    const issue=libtvProblem(t);if(issue)throw new Error(issue);
    const count=isStory(t)?t.count-(t.source?.count||0):1;
    const project=libtvProjects.find(p=>p.id===t.libtvProject);
    return confirmDialog('确认发送到 LibTV',
      '项目 '+(project?project.name+' · ':'')+t.libtvProject+'。'+scriptSource(t,body)+'，发送 '+imageCount(t)+' 张参考图和 '+count+
      ' 段提示词，画布成员可能看到这些素材。只创建 '+canvasModel(t)+' 草稿，不会点击生成或启动实例。请在画布核对权限和费用后生成，完成后回工作台取回。',
      '确认发送草稿',()=>{close();return submit(t,body,[],false,true);});
  }
  if(hosted(t))return confirmHosted(t,body);
  const msg=caps.video==='autodl'?
    '将使用 AutoDL，必要时自动启动实例，开机限价 '+caps.max_hourly+' 元/小时。'+
    (body.shutdown_after?'取回成片后会尝试关闭本工作台启动的实例。':'完成后会保持开机，请留意费用。'):
    '将使用已配置的 ComfyUI。算力和费用由该服务管理。';
  let text='生成一条约 '+t.duration+' 秒的视频。';
  if(isStory(t)){
    const values=lengths(t),reuse=body.reuse_count,pending=values.slice(reuse);
    text=body.auto_plan?'将先编剧，再合成。':'按当前分镜合成。';
    if(reuse)text='沿用前 '+reuse+' 段。本次只重拍 '+pending.length+' 段，计划生成 '+
      pending.reduce((a,b)=>a+b,0)+' 秒。合成后共约 '+totalSeconds(t)+' 秒。';
    else text+=timingTitle(values)+'。';
    if(body.long_story)text+='本稿已超过 '+standardCap()+' 秒，请留意生成时间和费用。';
  }
  confirmDialog('确认生成',serviceName(t)+' · '+scriptSource(t,body)+'。'+text+msg+
    (t.fromUnknown?' 原托管任务仍待核对，再次生成可能重复计费。':''),'开始生成',()=>{close();return submit(t,body);});
}
async function submit(t,body,urls=[],allowPublic=false,confirmLib=false){
  if(t.jobId&&body.request_id!==t.jobId)return;
  t.submitting=true;t.error='';t.jobId=body.request_id;t.request=body;t.job=null;t.selected=-1;save(t);render();
  try{
    const route=(body.video_backend?'hosted/':'')+(isStory(t)?'story/generate':'generate');
    await api(route,{...body,...(urls.length?{hosted_urls:urls}:{}),...(allowPublic?{allow_public_upload:true}:{}),...(confirmLib?{confirm_libtv:true}:{})});
    t.submitting=false;await poll(t,true);
  }catch(e){
    t.submitting=false;
    if([400,401,403,422].includes(e.status)||e.code==='checkpoint_failed'){t.jobId=null;t.request=null;save(t);}
    t.error=e.message;if(t===task())render();
  }
}

function reviewFromJob(t,j){
  const film=j.story||j;
  const data={cast_id:j.cast_id||'',signature:signature(t)};
  if(j.mode==='story'&&film.segments?.length)
    return {...data,segments:structuredClone(film.segments),story_title:j.display_title||film.story_title||'故事分镜',adjustments:film.adjustments};
  if(j.mode==='single'&&j.plans?.length)
    return {...data,script:j.plans[0].script};
  return null;
}
function hydrate(t,j){
  const segs=j.story?.segments||j.segments;
  Object.assign(t,{mode:j.mode,refs:j.ref_images||[],cues:[...(j.cues||[])],text:j.outline||j.theme||j.themes?.[0]||'',
    ratio:j.aspect_ratio||'9:16',quality:j.quality||'standard',duration:j.duration_sec||j.plans?.[0]?.duration_sec||6,
    durations:segs?.length?segs.map(s=>s.duration_sec):[...(j.durations||[])],
    count:segs?.length||j.count||4,seconds:segs?.[0]?.duration_sec||j.seconds||5,longStory:j.long_story===true,
    backend:j.video_backend||'classic',libtvProject:j.libtv_project||'',libtvModel:j.libtv_model||flashKey,transition:j.transition||(j.continuity===false?'cut':'auto')});
}
function compareDraft(t){
  const old=t.job;
  const options=serviceChoices().filter(([id])=>id!==(hosted(t)?'hosted':t.backend));
  if(caps.libtv&&!libtv(t))options.push(['libtv','LibTV 画布']);
  if(libtv(t)&&caps.libtv?.models){
    const other=mini(t)?flashKey:miniKey;
    options.unshift([other,'LibTV · '+caps.libtv.models[other]]);
  }
  const pick=choice('对比服务',options,options[0][0],()=>{});
  modal('同稿换服务',p('沿用剧本、选角、画幅和各段秒数，不再调用编剧。画质和转场按目标服务重新选择。新拍会另计费，当前只创建草稿。'),
    field('对比服务',pick),p('原任务会留在作品记录。优先使用空白草稿，若没有空位则在当前页编辑。','small'),
    row(button('取消',close,'plain'),button('创建对比草稿',()=>{
      if(t.job!==old||busy(t))throw new Error('作品状态已变化，请重新打开。');
      const slot=drafts.find(d=>!busy(d)&&!d.jobId&&!d.text&&!d.refs.length&&!d.review&&!d.cues?.some(Boolean))||t;
      const next=fresh(slot.i);hydrate(next,old);
      next.review=reviewFromJob(next,old);
      if(!next.review)throw new Error('原稿不可用，请在作品记录中核对。');
      next.backend=pick.value==='hosted'&&imageCount(next)?defaultUpload():pick.value;next.quality='standard';next.transition='auto';
      if([miniKey,flashKey].includes(pick.value)){next.backend='libtv';next.libtvModel=pick.value;}
      drafts[next.i]=next;save(next);close();switchTab(next.i);
      notice('已沿用原稿，尚未提交。请核对服务、画质与转场。');
    },'strong')));
}
function revise(t,count,directCopy=false){
  const j=t.job;
  if(!j||!terminal(j.status))return;
  const next=fresh(t.i);hydrate(next,j);
  next.review=reviewFromJob(next,j);
  if(hosted(t)&&j.status==='unknown')next.fromUnknown=t.jobId;
  if(directCopy){
    if(!next.review||!imageCount(next))throw new Error('请先核对原稿和参考图。');
    next.backend='hosted_direct';
  }
  if(count&&next.review)next.source={id:t.jobId,count};
  next.shutdown=true;
  drafts[t.i]=next;save(next);render();
  if(directCopy)notice('已复制原稿、参考图和参数，尚未提交。原任务仍在作品记录中。');
  if(count)$('editor').querySelector('details[open]')?.scrollIntoView({block:'nearest',behavior:'smooth'});
}
async function poll(t,force=false){
  if(!t.jobId||t.polling||t.submitting)return;
  if(!force&&t.job&&terminal(t.job.status)){
    const waiting=t.job.shutdown_after&&['done','failed'].includes(t.job.status)&&!t.job.power_message;
    if(!waiting)return;
  }
  t.polling=true;
  const before=t.job,original=t.jobId;
  try{
    const job=await api('generate/'+original);
    if(original!==t.jobId||drafts[t.i]!==t)return;
    const update=!before||before.status!==job.status||before.message!==job.message||
      before.current_prompt!==job.current_prompt||before.prompt_id!==job.prompt_id||before.plans?.length!==job.plans?.length||
      before.clips?.length!==job.clips?.length||before.power_message!==job.power_message||before.released!==job.released||
      before.storage_error!==job.storage_error||
      before.soundtracks?.length!==job.soundtracks?.length;
    if(!before)hydrate(t,job);
    t.job=job;t.request=null;t.error='';
    if(!before)save(t);
    if(update||force){
      showDrafts();
      if(task()===t){
        // Frequent progress messages must not close expanded storyboards.
        if(!before||before.status!==job.status||before.current_prompt!==job.current_prompt||
           before.clips?.length!==job.clips?.length||before.plans?.length!==job.plans?.length||force)drawEditor(t);
        showActions(t);showPlayer(t);
      }
      if(terminal(job.status)||!before)refreshInstance();
    }
  }catch(e){
    t.error=e.status===404?'本机暂未查到这个编号。请核对服务和作品记录。':e.message;
    if(task()===t)showActions(t);
  }finally{t.polling=false;watchProgress();}
}

// A single outstanding read covers all three draft slots. A connection failure
// falls back to the ordinary GETs. No create or resume operation is repeated.
let progressRequest=null, retryUpdatesAt=0;
const pendingId=t=>t.writing?t.pendingDraft?.id:t.jobId&&!t.submitting&&
  (!t.job||!terminal(t.job.status)||t.job.shutdown_after&&['done','failed'].includes(t.job.status)&&!t.job.power_message)?t.jobId:null;
const readProgress=t=>t.writing?pollDraft(t):poll(t);
const liveEnabled=()=>caps.live_updates&&Date.now()>=retryUpdatesAt;
function watchProgress(){
  const active=drafts.filter(t=>pendingId(t));
  const ids=active.map(pendingId).join(',');
  if(progressRequest?.ids===ids)return;
  progressRequest?.controller.abort();progressRequest=null;
  if(!ids||!liveEnabled())return;
  const current={ids,controller:new AbortController()};
  progressRequest=current;
  followProgress(current,active);
}
async function followProgress(current,active){
  let versions=[];
  try{
    while(current===progressRequest){
      const {cursor}=await api('updates?ids='+current.ids+'&after='+versions.join(','),undefined,'GET',20000,current.controller);
      if(current!==progressRequest)return;
      if(!Array.isArray(cursor)||cursor.length!==active.length)throw new Error('进度连接无效');
      const changed=active.filter((t,i)=>cursor[i]!==versions[i]||t.error);
      versions=cursor;
      await Promise.all(changed.map(readProgress));
      if(current!==progressRequest)return;
      if(active.some(t=>t.error))throw new Error('等待恢复连接');
    }
  }catch{
    if(current===progressRequest){
      progressRequest=null;
      retryUpdatesAt=Date.now()+15000;
    }
  }
}
async function resume(t){
  if(t.polling)return;
  await api('generate/'+t.jobId+'/resume',{});await poll(t,true);
}
function release(t){
  confirmDialog('解除关机保护','仅当你已经核对远端队列及历史，确认不再需要等待或下载时使用。此操作不会取消云端任务。','确认已核对',async()=>{
    await api('generate/'+t.jobId+'/release',{});close();await poll(t,true);
  },true);
}
const was={};
function musicDialog(t){
  const id=t.jobId,input=h('input','musicInput');
  input.type='file';input.accept='.wav,.mp3,.flac,.m4a';
  const apply=button('另存配乐版',async()=>{
    const file=input.files[0];
    if(!file||file.size>32*1024*1024||!file.size)throw new Error('请选择 32 MB 以内的音频文件。');
    const data=new FormData();data.append('file',file);
    t.mixing=true;close();showPlayer(t);
    try{
      const edition=await api('generate/'+id+'/soundtrack',data,'POST',180000);
      if(t.jobId===id){
        t.edition=edition.id;t.selected=-1;
        await poll(t,true);save(t);
      }
      notice('配乐版已保存在本机，原版仍可播放。');
    }finally{t.mixing=false;if(task()===t)showPlayer(t);}
  },'strong');
  apply.disabled=true;
  input.onchange=()=>{apply.disabled=!input.files.length;};
  modal('更换配乐',p('在本机用新音轨替换整条成片的声音，保留原版和全部画面。音乐过长会裁到片尾，过短会补静音。'),
    field('WAV、MP3、M4A 或 FLAC，最大 32 MB',input),apply);
}
function videoURL(t,index){
  return '/api/video/'+t.jobId+(index>=0?'?index='+index:'');
}
function showChapters(host,v,job){
  const starts=job.chapter_starts;
  if(!starts?.length||starts.length!==job.total)return;
  const strip=h('div','chapters'),caption=p('','chapter-caption');
  strip.setAttribute('role','group');
  strip.setAttribute('aria-label','在成片内定位分镜');
  const buttons=starts.map((sec,i)=>{
    const btn=button(sec.toFixed(2)+'s',()=>{v.currentTime=sec;},'chapter-link');
    btn.setAttribute('aria-label','跳到第 '+(i+1)+' 段，'+sec.toFixed(2)+' 秒');
    btn.title=job.themes?.[i]||'第 '+(i+1)+' 段';
    return btn;
  });
  let last=-1,enabled;
  const update=()=>{
    const i=starts.filter(s=>s<=v.currentTime+.0001).length-1;
    if(i===last&&enabled===!!v.readyState)return;
    last=i;enabled=!!v.readyState;
    buttons.forEach((b,n)=>{
      b.disabled=!v.readyState;
      if(n===i)b.setAttribute('aria-current','true');
      else b.removeAttribute('aria-current');
    });
    caption.textContent='第 '+(i+1)+' 段'+(job.themes?.[i]?' · '+job.themes[i]:'');
  };
  strip.append(...buttons);
  host.append(h('div','chapter-panel',small('成片定位'),strip,caption));
  v.onloadedmetadata=v.ontimeupdate=v.onseeked=update;
  update();
}
function elapsedText(start,end=Date.now()/1000){
  const seconds=Math.max(0,Math.floor(end-start));
  return seconds<60?seconds+' 秒':Math.floor(seconds/60)+' 分 '+seconds%60+' 秒';
}
function updateTimer(){
  const el=$('stageTime');
  if(el)el.textContent='本阶段已用 '+elapsedText(Number(el.dataset.start));
}
function progressHeader(job){
  const title=({queued:'排队中',writing:'正在编剧',booting:'连接视频服务',uploading:'准备素材',
    generating:'生成与下载',downloading:'取回视频',compositing:'本机合成'})[job.status]||'制作中';
  const text=small();
  if(job.stage_started_at){
    text.id='stageTime';text.dataset.start=job.stage_started_at;
    text.textContent='本阶段已用 '+elapsedText(job.stage_started_at);
  }
  return h('div','live-row',h('div','row',h('i','pulse'),h('strong','',title)),text);
}
function showPlayer(t){
  const j=t.job,done=complete(t),ready=j?.segment_paths?.length||0;
  const chosen=t.selected<0?(done?-1:ready-1):t.selected;
  const has=chosen<0?done:!!j?.segment_paths[chosen];
  const screen=$('screen'),info=$('outputInfo'),switches=$('playback'),output=$('result');
  const versions=j?.soundtracks||[];
  const score=chosen<0?(t.edition===undefined?versions.at(-1):versions.find(x=>x.id===t.edition)):null;
  const playing=has?videoURL(t,chosen)+(score?'?edition='+score.id:''):'';
  const media=chosen<0?score?.media||j?.media:j?.clips?.[chosen];
  info.textContent=media?media.width+' × '+media.height+' · '+media.seconds.toFixed(2)+' 秒':t.ratio+'  /  '+totalSeconds(t)+' 秒';
  switches.replaceChildren();output.replaceChildren();
  screen.classList.toggle('busy',busy(t));
  if(has){
    if(was.video!==playing||!screen.querySelector('video')){
      const v=h('video');v.controls=true;v.playsInline=true;v.setAttribute("aria-label",chosen<0?"成片":"分段原片");v.preload='metadata';v.src=playing;
      v.onerror=()=>notice('没有找到本地视频，或浏览器无法播放。可尝试下载原片。');
      screen.replaceChildren(v);was.video=playing;
    }
    if(done&&chosen<0)showChapters(output,screen.querySelector('video'),j);
    const options=Array.from({length:ready},(_,i)=>[i,ready===1?'原片':'原片 '+(i+1)]);
    if(done)options.unshift([-1,versions.length?'原声版':'成片']);
    if(done)versions.forEach((edition,i)=>{
      switches.prepend(pressed(button('配乐版'+(versions.length>1?' '+(i+1):''),()=>{
        t.selected=-1;t.edition=edition.id;save(t);showPlayer(t);
      }),score?.id===edition.id));
    });
    switches.append(...options.map(([index,label])=>pressed(button(label,()=>{
      t.selected=index;if(index<0)t.edition='';save(t);showPlayer(t);
    }),chosen===index&&!score)));
  }else{
    was.video='';
    const canvas=libtv(t)&&j?.status==='paused';
    const title=canvas?'等待画布成片':t.writing?'编剧正在构思':t.jobId?(j&&terminal(j.status)?'等待处理':'视频制作中'):currentReview(t)?'剧本已就绪':'等一个好故事';
    const sub=canvas?'在 LibTV 完成生成，再点「取回并保存」':t.writing?'编剧完成后可查看和编辑':t.jobId?'已完成的片段会出现在这里':'作品生成后，在这里播放';
    screen.replaceChildren(h('div','art'),h('span','tc',t.ratio+'  /  '+(isStory(t)?'STORY':'CLIP')),
      h('i','corner'),h('i','corner bottom'),h('div','hero',h('b','',title),h('p','',sub)));
  }
  if(!t.jobId){
    output.append(row(small(libtv(t)?'LibTV · '+canvasModel(t):hosted(t)?'AutoDL 托管 · H3':caps.workflow||'视频服务'),small(isStory(t)?'自动拼接 · MP4':'MP4')));
    if(!t.writing){
      const cost=hosted(t)?priceText(hostedPrice(t)):libtv(t)?'画布核价后生成':caps.video==='autodl'?'按开机时长计费':'由服务端计费';
      const hint=isStory(t)?lengths(t).join(' + ')+' 秒 · 合成 '+totalSeconds(t)+' 秒':t.duration+' 秒 · '+t.ratio;
      const jump=button('查看操作',()=>{
        $('actions').scrollIntoView({block:'center',behavior:'smooth'});
        $('actions').querySelector('.strong:not(:disabled)')?.focus({preventScroll:true});
      },'outline tiny');
      output.append(h('div','shoot-summary',row(h('b','',serviceName(t)),small(cost)),row(small(hint),jump)));
    }
    return;
  }
  if(!j){output.append(p(t.error?'等待重新连接':'正在查找原任务…'));return;}
  if(j.storage_error)output.append(p('最新进度只保留在内存中。请保持启动窗口打开，恢复磁盘空间和写入权限后再核对原任务。','warn'));
  const hold=['unknown','paused'].includes(j.status),bad=j.status==='failed'||hold;
  const msg=libtv(t)?'':hosted(t)?(hold?'结果链接有效期 24 小时。':''):
    hold&&!j.released?'已暂停自动关机，请及时核对实例计费和远端队列。':'';
  if(j.hosted_quote)output.append(p('AutoDL 托管 · '+j.hosted_quote.resolution+' · '+priceText(j.hosted_quote)+
    (j.prompt_id?' · 任务 '+j.prompt_id:''),'callout'));
  if(!done){
    const bars=h('div','progress');
    for(let i=0;i<j.total;i++)bars.append(h('span',i<ready?'complete':i===ready&&!bad?'pending':''));
    const waiting=libtv(t)&&hold;
    if(!bad)output.append(progressHeader(j));
    output.append(bars,row(h('strong','',waiting?canvasModel(t):bad?'需要处理':'第 '+Math.min(ready+1,j.total)+' / '+j.total+' 段'),small(ready+' / '+j.total+' 段已存')),
      p(j.message+(msg?' '+msg:''),bad?'warn':'note'));
    if(waiting&&j.libtv_nodes)output.append(p('已确认创建 '+j.libtv_prepared+' / '+j.libtv_nodes.length+' 个视频节点。请保留节点名称，取回不会重复创建。'),
      h('pre','actual-prompt',j.libtv_nodes.join('\n')));
    if(waiting)output.append(p('碰到会员限制？点「同稿换服务」可换模型或切回 AutoDL，保留原提示词和画布。','note'));
    if(hosted(t)&&hold){
      const when=jobDate(j.submit_started_at||j.started_at);
      output.append(row(callLogs(),small((j.submit_started_at?'本段提交 ':'本地开始 ')+when)));
      if(j.status==='unknown')output.append(p('找到记录时，用原任务编号续接。未找到时请先核对账户和账单，创建草稿不会提交，重新生成可能重复计费。','small'));
    }
  }
  if(has){
    const dl=h('a','btn strong',icon('download'),score?'下载配乐版':chosen<0?'下载成片':'下载原片');
    dl.href=playing;dl.download='天素罗_'+t.jobId.slice(0,8)+(score?'_配乐_'+score.id.slice(0,6):chosen<0?'':'_'+(chosen+1))+'.mp4';
    const silent=chosen<0&&!score&&j.clips?.length&&j.clips.every(c=>c.audio===false);
    const audio=!media?.audio?'无音轨':silent?'静音补轨':score?'配乐版':'含音轨';
    output.append(row(h('div','grow',h('strong','',chosen<0?j.total===1?'生成完成':j.total+' 段已合成':'原片已保存'),
      p(media?media.frames+' 帧 · '+audio:'本机文件')),dl));
  }
  if(done){
    const music=button(t.mixing?'正在另存…':'更换配乐',()=>musicDialog(t),'outline tiny','music');
    music.disabled=!!t.mixing;
    output.append(row(small('本机后期 · 保留原片'),music));
  }
  if(done&&j.message!=='成片已保存')output.append(p(j.message,'warn'));
  if(j.recovered?.length)output.append(p('第 '+j.recovered.join('、')+' 段已按原编号找回，无重复提交。','note'));
  if(j.power_message)output.append(p(j.power_message,j.power_message==='已确认关机'?'done':'warn'));
  else if(j.shutdown_after&&done)output.append(p('正在核对关机状态…'));
}
function render(){
  showDrafts();drawEditor(task());showActions(task());showPlayer(task());
}
function jobDate(secs){
  return Number.isFinite(secs)?new Date(secs*1000).toLocaleString('zh-CN',{hour12:false}):'时间未记录';
}
async function showHistory(){
  const {jobs}=await api('jobs'),rows=stack();
  const search=h('input'),count=small(),empty=p('没有匹配的作品，试试其他关键词。','blank');
  search.placeholder='搜作品名、角色、日期或服务';search.type='search';search.setAttribute('aria-label','搜索作品');
  const filter=choice('筛选作品',[['all','全部记录'],['done','已完成'],['pending','待核对'],['active','处理中'],['failed','失败']],'all',()=>updateRows());
  const toolbar=h('div','history-tools',search,filter);
  const entries=[];
  const updateRows=()=>{
    const query=search.value.toLowerCase().trim();
    let n=0;
    for(const {card,category,keywords} of entries){
      card.hidden=(filter.value!=='all'&&category!==filter.value)||!keywords.includes(query);
      if(!card.hidden)n++;
    }
    count.textContent='显示 '+n+' / '+entries.length+' 条';
    empty.hidden=n>0;
  };
  search.oninput=updateRows;
  for(const j of jobs){
    const category=['done','failed'].includes(j.status)?j.status:terminal(j.status)?'pending':'active';
    const label=j.status==='done'?'已完成':j.status==='failed'?'失败':terminal(j.status)?(j.libtv?'待取回':'待核对'):'处理中';
    const meta=(j.libtv?'LibTV · ':j.hosted_quote?'托管 · '+j.hosted_quote.resolution+' · ':j.direct?'直连 · ':'实例 · ')+jobDate(j.started_at)+' · '+
      (j.mode==='story'?j.total+' 段故事':'单片')+(j.media?' · '+j.media.seconds.toFixed(2)+' 秒':'')+
      (j.soundtrack_count?' · 含配乐版':'');
    const load=async()=>{
      const found=drafts.find(d=>d.jobId===j.job_id);
      if(found){close();switchTab(found.i);return;}
      let d=drafts.find(d=>!d.writing&&!d.jobId&&!d.refs.length&&!d.text&&!d.cues?.some(Boolean));
      if(!d&&!busy(task()))d=task();
      if(!d)throw new Error('请先切换到一个空闲草稿。');
      const pick=async()=>{
        const loaded=fresh(d.i);loaded.jobId=j.job_id;
        drafts[d.i]=loaded;save(loaded);close();switchTab(d.i);await poll(loaded,true);
      };
      if(!d.jobId&&(d.text||d.refs.length||d.cues?.some(Boolean)))confirmDialog('加载作品','将替换当前未提交的草稿内容。','确认加载',pick);
      else await pick();
    };
    const rename=()=>{
      const input=h('input');input.type='text';input.maxLength=80;input.value=(j.title||'').slice(0,80);
      const saveTitle=async()=>{
        const {title}=await api('jobs/'+j.job_id+'/title',{title:input.value.trim()},'PUT');
        for(const d of drafts)if(d.jobId===j.job_id&&d.job)d.job.display_title=title;
        render();await showHistory();
      };
      modal('重命名作品',field('作品名',input),p('只修改作品记录中的名称，保留原主题和文件。'),
        row(button('返回记录',showHistory,'outline'),button('保存',saveTitle,'strong')));
      input.focus();input.select();
    };
    const actions=h('div','row',button('改名',rename,'plain tiny'));
    if(j.status==='done'){
      const dl=h('a','btn outline tiny',icon('download'),'下载成片');
      dl.href='/api/video/'+j.job_id;dl.download='天素罗_'+j.job_id.slice(0,8)+'.mp4';
      actions.append(dl);
    }
    actions.append(button('打开',load,'strong tiny','play'));
    const card=h('div','historyRow '+category,row(h('h3','grow',j.title||'未命名作品'),h('span','chip',label)),
      small(meta),row(small((j.roles||[]).join(' · ')),actions));
    entries.push({card,category,keywords:[j.title,meta,label,...(j.roles||[])].join(' ').toLowerCase()});
    rows.append(card);
  }
  updateRows();
  modal('作品记录',jobs.length?stack(toolbar,count,empty,rows):p('生成的任务和成片会保存在这里。','blank'));
}
async function refreshInstance(){
  if(loadingStatus)return;
  loadingStatus=true;
  try{
    machine=await api('instance/status',undefined,undefined,85000);
    lastStatusError='';
  }catch(e){lastStatusError=e.message;}
  finally{loadingStatus=false;}
  const state=machine.status;
  const active=machine.pool?.some(x=>['running','booting','starting'].includes(x.status));
  const uncertain=state==='shutdown_unconfirmed';
  const label=lastStatusError?'状态未知':uncertain?'关机待核对':machine.pending?'开机待核对':state==='direct'?'直连模式':
    state==='unconfigured'?(caps.hosted?.configured?'托管已配置':'未接入算力'):state==='shutting_down'?'关机中':
    state==='running'?machine.owned?'算力运行中':'外部实例运行中':active?'已有运行实例':
    machine.pool?.some(x=>x.status==='unknown')?'状态待核对':
    machine.pool?.length&&machine.pool.every(x=>x.status==='shutdown_by_starting_error')?'上次开机失败':'算力已关闭';
  $('powerLabel').textContent=label;
  $('compute').className='plain '+(active||machine.pending?'on':state==='direct'||(!lastStatusError&&!active&&state!=='unconfigured')?'good':'');
  const alert=$('notices');
  alert.replaceChildren();
  if(uncertain){
    alert.append(p('关机回执中断，工作台不会重复发送。请立即在 AutoDL 核实实例是否仍在计费。','warn'));
  }else if(lastStatusError||machine.pending||machine.protected){
    alert.append(p(lastStatusError||'有待确认的任务或开机请求。自动关机可能已暂停，请查看算力详情。','warn'));
  }else if(caps.video==='unconfigured'&&!caps.hosted?.configured){
    alert.append(row(p('可以先创建角色、预览提示词。'),button('接入视频服务',guide,'outline tiny','help')));
  }
}
async function openCompute(){
  const rows=h('div');
  const powered=machine.status==='running';
  for(const item of machine.pool||[]){
    const active=machine.instance_uuid===item.uuid;
    const state=({shutdown:'已关闭',stopped:'已关闭',shutdown_by_starting_error:'开机失败 · 已停止',running:'运行中',starting:'启动中',booting:'启动中',unknown:'状态未知'})[item.status]||item.status;
    rows.append(h('div','row between machine',h('div','',h('strong','',item.region||'应用实例',' ',item.gpu_spec||''),p('…'+item.uuid.slice(-6)+(active?' · 当前目标':''))),h('span','chip',state)));
  }
  const actions=h('div','row wrap',button('刷新状态',async()=>{await refreshInstance();await openCompute();},'outline','refresh'));
  const prices=h('div');
  if(caps.video==='autodl'){
    const quote=button('查余额与单价',async()=>{
      quote.disabled=true;prices.replaceChildren(p('查询中…'));
      try{
        const info=await api('instance/prices',undefined,undefined,125000);
        prices.replaceChildren(p('账户余额 '+(info.balance==null?'暂不可用':info.balance.toFixed(2)+' 元'),'callout'),
          ...info.prices.map(x=>p('…'+x.suffix+'　'+(x.hourly==null?'价格未知，暂不开机':x.hourly+
            ' 元 / 小时'+(x.within_limit?'':' · 超出启动限价')))),
          p((info.more?'仅列出前 10 台。':'')+'以上为按量单价，实际费用以平台账单为准。'));
      }catch(e){prices.replaceChildren(p(e.message,'warn'));}
      finally{quote.disabled=false;}
    },'outline');
    actions.append(quote);
    if(machine.instance_uuid&&machine.owned&&powered&&!machine.protected&&!machine.busy){
      const uid=machine.instance_uuid;
      actions.append(button('关闭当前实例',()=>confirmDialog('关闭算力','核对远端队列后关闭本工作台启动的 …'+uid.slice(-6)+'。','关闭实例',async()=>{
        await api('instance/power_off?instance_uuid='+enc(uid),undefined,'POST',95000);
        close();await refreshInstance();notice('已请求关机，请以最终状态为准。');
      },true),'outline danger'));
    }else if(!machine.busy&&!machine.owned&&!['shutting_down','shutdown_unconfirmed'].includes(machine.status)){
      const uid=machine.pending?machine.instance_uuid:null;
      actions.append(button(machine.pending?'已核对，重新连接':'准备算力',()=>confirmDialog('准备算力',
        '将优先使用已有实例。如都已关闭，将启动一台限价 '+caps.max_hourly+' 元/小时以内的实例。保持页面打开期间会持续计费。','确认连接',async()=>{
        close();notice('正在等待视频服务就绪，通常需要几分钟。');
        await api('instance/power_on'+(uid?'?checked_stopped='+enc(uid):''),undefined,'POST',750000);
        await refreshInstance();notice('视频服务已就绪。');
      }),'strong'));
    }
  }
  modal('算力详情',p(caps.video==='autodl'?'AutoDL · 按量启动上限 '+caps.max_hourly+' 元/小时。工作台只会关闭自己确认启动的实例。':
    caps.video==='direct'?'已配置直连 ComfyUI。启停由服务提供方管理。':caps.hosted?.configured?'已配置托管令牌，请在草稿选择托管服务。':'未配置视频服务。','callout'),
    lastStatusError?p(lastStatusError,'warn'):null,rows,
    machine.status==='shutdown_unconfirmed'?p('关机回执中断，请先去 AutoDL 核实实例和费用。','warn'):null,
    machine.pool?.some(x=>x.status==='shutdown_by_starting_error')?
      p('会跳过平台标记为开机失败的实例。其他关机实例是否有库存，要以启动时的平台回复为准。','note'):null,
    p('编剧 · '+(caps.writer.configured?caps.writer.label+' / '+caps.writer.model:'未接入')),
    caps.video==='autodl'?p('实例状态只表示主机状态。关闭页面约一分钟且无任务时，工作台会检查队列并尝试关机。请保持本机服务运行。'):null,
    actions,prices);
}
const writerBusy=()=>['running','stopping'].includes(caps.writer_setup?.status);
const writerSkip='tssl.writer.skip.v1';
const volume=n=>n>=1e9?(n/1e9).toFixed(2)+' GB':Math.ceil(n/1e6)+' MB';
let setupTimer,setupRequest=0;
function writerBanner(){
  const host=$('writerNotice'),state=caps.writer_setup;
  host.replaceChildren();
  if(!state||state.installed)return;
  const busy=writerBusy(),resume=['paused','failed'].includes(state.status);
  if(!busy&&(getStorage(writerSkip)||canWrite()&&!resume))return;
  const title=busy?'本机编剧安装中':resume?'继续设置本机编剧':'先把故事写出来';
  const sub=busy?state.message+' · '+volume(state.received||0)+' / '+volume(state.total):
    resume?state.message:state.reason?'连接编剧后就能优化提示词、预览分镜。':'安装本机编剧后，可离线优化提示词、预览分镜，无需启动视频算力。';
  const bar=h('div','row writer-banner',
    h('div','grow',h('strong','',title),p(sub,'small')),
    button(busy?'查看进度':'编剧设置',openWriter,'strong tiny','wand'),
    busy?null:button('稍后设置',()=>{setStorage(writerSkip,'1');writerBanner();},'plain tiny'));
  host.append(bar);
}
function showWriterCard(){
  const host=$('writerCard'),state=caps.writer_setup;
  if(!host||!state||!$('modal').open)return;
  const prev=document.activeElement?.id;
  const label=state.engine==='vulkan'?'Vulkan':'CPU';
  $('writerSource').textContent=canWrite()?'当前使用'+caps.writer.label+' · '+caps.writer.model:'可先使用角色仓库，稍后再配置编剧。';
  host.replaceChildren(h('div','row between wrap',h('h3','',state.installed?'本机编剧':'本机编剧 · Qwen3 4B'),
    h('span','chip',state.installed?'已配置':state.engine?label+' 版':'可选')));
  if(writerBusy()){
    const bar=h('progress');
    bar.max=state.total||1;bar.value=Math.min(bar.max,state.received||0);
    bar.setAttribute('aria-label','本机编剧安装进度');
    const pause=button('暂停下载',()=>updateSetup('pause'),'outline tiny');
    pause.id='writerPause';pause.disabled=state.status==='stopping'||state.phase==='extracting';
    host.append(row(p(state.message),small(Math.floor(100*bar.value/bar.max)+'%')),bar,
      small(volume(bar.value)+' / '+volume(bar.max)+'　可关闭此面板，保留工作台启动窗口。'),
      row(pause,button('后台继续',close,'plain tiny')));
  }else if(state.installed){
    host.append(p(caps.writer.model,'small'),p('使用本机处理文字和分镜，完成后自动释放模型。生成视频需要另接视频服务。'),
      button('回到创作',close,'strong'));
  }else if(state.reason){
    host.append(p(state.reason,'note'));
  }else{
    const again=['failed','paused'].includes(state.status)||state.remaining<state.total;
    if(again&&state.message)host.append(p(state.message,state.status==='failed'?'warn':'note'));
    const install=button(again?'继续安装':'安装本机编剧',()=>updateSetup('install'),'strong','download');
    install.id='installWriter';
    host.append(p('在这台电脑上写剧本和分镜。无需 API 密钥，也不会启动云端算力。'),
      p('从 GitHub 和 ModelScope 或 Hugging Face 下载引擎与模型，校验 SHA-256 后启用。首次请预留 3 GB 空间。','small'),
      h('div','row wrap between',small(state.remaining?'约需下载 '+volume(state.remaining):'将校验本机缓存'),install));
  }
  if(prev==='writerPause')$('writerPause')?.focus({preventScroll:true});
}
async function updateSetup(action){
  clearTimeout(setupTimer);
  const id=++setupRequest;
  for(const b of document.querySelectorAll('#writerCard button'))b.disabled=!!action;
  try{
    const state=await api('writer/setup',action?{action}:undefined);
    if(id!==setupRequest)return;
    const wasBusy=writerBusy(),changed=state.installed!==caps.writer_setup?.installed;
    caps.writer_setup=state;
    if(action==='install')setStorage(writerSkip,null);
    if(changed||wasBusy&&!writerBusy()||state.installed&&caps.writer.provider!=='local'){
      const current=await api('capabilities');
      if(id!==setupRequest)return;
      caps=current;
      render();
      if(state.installed&&!$('modal').open)notice('本机编剧已安装，可以试试「先看分镜」。');
    }else if(wasBusy!==writerBusy())showActions(task());
    writerBanner();showWriterCard();
    if(writerBusy())setupTimer=setTimeout(()=>updateSetup(),1500);
  }catch(e){
    if(id!==setupRequest)return;
    showWriterCard();
    if(writerBusy()||action||caps.writer_setup?.installed&&caps.writer.provider!=='local')setupTimer=setTimeout(()=>updateSetup(),4500);
    if(action||$('writerCard')&&$('modal').open)notice(e.message+' 可重新打开编剧设置核对状态。');
  }
}
function openWriter(){
  const card=h('div','writer-card');card.id='writerCard';
  const source=p('','note');source.id='writerSource';
  modal('编剧设置',source,card,
    details('连接独立编剧接口',
      p('在项目目录将 .env.example 复制为 .env，已有配置直接编辑。按服务商文档填写，保存后重启工作台。收费由服务商决定。'),
      h('pre','','TSSL_WRITER=external\nTSSL_LLM_BASE_URL=http://127.0.0.1:8080/v1\nTSSL_LLM_MODEL=你的模型名\nTSSL_LLM_API_KEY='),
      p('密钥只保存在本机私有环境中。编剧会收到主题、角色文字和图号。','small')),
    details('使用 AutoDL 实例里的编剧',
      p('需要配套镜像和隧道。在 .env 里设置 TSSL_WRITER=autodl，配好对应实例后重启。预览分镜需要实例已运行，开机会计费。')),
    h('div','row wrap between',button('稍后设置',()=>{setStorage(writerSkip,'1');writerBanner();close();},'plain'),
      button('如何接入视频服务',guide,'outline tiny','help')));
  showWriterCard();updateSetup();
}

function guide(){
  modal('接入与使用',
    h('h3','','1　添加角色'),p('在角色仓库填写名称、外形与动作特征，选一张最清楚的参考图。也可以仅用文字。按本次选图顺序标注图号。'),
    h('h3','','2　选择编剧'),p('可选本机编剧、兼容 OpenAI 的独立接口，或已运行实例中的备用编剧。角色图会在生成时发送给视频服务，编剧只读取文字与图号。'),
    button('打开编剧设置',openWriter,'outline','wand'),
    h('h3','','3　选择生成方式'),p('「租用实例」按开机时间计费。「平台托管」按视频秒数计费，需单独配置令牌，本机图可直传 AutoDL。「LibTV 画布」先发草稿，在画布检查会员权限和费用，生成后回来取回。切换服务会保留优化稿。'),
    button('如何使用托管',hostedGuide,'outline tiny','help'),
    h('pre','','本地或自管服务\nTSSL_COMFYUI_URL=http://127.0.0.1:8188\n\n或 AutoDL 应用实例\nTSSL_AUTODL_TOKEN\nTSSL_AUTODL_INSTANCE_UUID'),
    h('h3','','4　选择时长'),p('单片可按秒选择。故事能统一设置，也可逐段修改。'+
      (longCap()>standardCap()?'点「延至 '+longCap()+' 秒」只调整当前草稿上限，不会改写分镜。':'')+
      '时间轴按选定秒数预估，成片定位按实际帧数计算。'),
    h('h3','','5　生成与取回'),p('单片可以跳过编剧。故事可先分镜再生成，也可以一键成片。成片在 final，原片在 outputs。断线后请打开作品记录核对原任务，避免重复计费。'),
    button('知道了',close,'strong'));
}
async function init(){
  if(location.protocol==='file:'){
    document.body.replaceChildren(h('main','',h('h2','','请从本地工作台打开'),p('在项目目录启动服务后访问 http://127.0.0.1:8000/ 。')));
    return;
  }
  try{
    [caps]=await Promise.all([api('capabilities'),reloadLibrary()]);
    $('version').textContent='天素罗  v'+caps.version+'  ·  本机工作台';
    pictureShortcuts();
    $('history').onclick=()=>showHistory().catch(e=>notice(e.message));
    $('library').onclick=()=>openLibrary(!task().jobId&&!busy(task())?task():null).catch(e=>notice(e.message));
    $('compute').onclick=()=>openCompute().catch(e=>notice(e.message));
    $('fresh').onclick=newDraft;
    $('guide').onclick=guide;
    $('writerSettings').onclick=openWriter;
    writerBanner();if(writerBusy())updateSetup();
    drafts.forEach(t=>{if((!caps.motion&&t.transition==='motion')||(!canFrame(t)&&t.transition==='frame'))t.transition='auto';});
    render();
    refreshInstance();drafts.forEach(t=>t.writing?pollDraft(t):poll(t,true));
    setInterval(()=>{
      if(!progressRequest)drafts.filter(t=>pendingId(t)).forEach(readProgress);
    },3000);
    setInterval(()=>api('heartbeat',{}).catch(()=>{}),15000);
    setInterval(updateTimer,1000);
    if(caps.video==='autodl')setInterval(refreshInstance,30000);
    window.addEventListener('focus',()=>{refreshInstance();drafts.forEach(t=>t.writing?pollDraft(t):poll(t,true));});
  }catch(e){
    $('notices').replaceChildren(p(e.message,'fail'),button('重试',()=>location.reload(),'outline'));
  }
}
init();
