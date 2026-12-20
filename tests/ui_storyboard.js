// Only in the offline harness. It intercepts the final form and never forwards it.
const frame=document.querySelector("iframe");
let step=-2, board, exported;
fetch("/board-fixture").then(r=>r.json()).then(b=>{board=b;});
const tick=setInterval(()=>{
  const doc=frame.contentDocument;
  const id=name=>doc.getElementById(name);
  const find=label=>Array.from(doc.querySelectorAll("button")).find(b=>b.textContent.trim()===label&&!b.disabled&&!b.hidden);
  const edit=(el,text)=>{el.value=text;el.dispatchEvent(new Event("input",{bubbles:true}));};
  const setSeconds=(name,n)=>{const el=id(name);el.value=String(n);el.dispatchEvent(new Event("change",{bubbles:true}));};
  const field=name=>doc.querySelector('textarea[aria-label="'+name+'"]');
  const shot=n=>doc.querySelectorAll("#editor .shot")[n];
  const open=n=>{shot(n).open=true;shot(n).querySelector("button").click();};
  const overflow=()=>doc.documentElement.scrollWidth>doc.documentElement.clientWidth+1;
  const stop=msg=>{clearInterval(tick);fetch("/test-result",{method:"POST",body:msg});};
  const check=(ok,msg)=>{if(!ok)throw new Error(msg);};
  const modal=id("modal");
  try{
    if(!board||!id("writerSettings")?.onclick)return;
    if(step===-2){
      check(!overflow(),"single duration overflow");
      find("15 秒").click();
      check(id("singleSeconds").value==="15","single preset ignored");
      setSeconds("singleSeconds",13);
      check(id("singleSeconds").value==="13","single custom time ignored");
      find("连续故事").click();
      setSeconds("shotSeconds0",24);
      setSeconds("shotSeconds1",24);
      check(doc.querySelector(".timing .warn")&&id("storyTotal").textContent==="共 58 秒","missing limit warning");
      find("延至 60 秒").click();
      check(!doc.querySelector(".timing .warn")&&id("storyTotal").textContent==="共 58 秒","extension changed timings");
      check(!overflow(),"limit toggle overflow");
      find("设为 6 段 × 10 秒").click();
      check(id("shotSeconds5").value==="10"&&id("storyTotal").textContent==="共 60 秒","wrong minute preset");
      setSeconds("shotSeconds4",11);
      check(doc.querySelector(".timing .warn")&&id("storyTotal").textContent==="共 61 秒","missing hard limit");
      setSeconds("shotSeconds4",10);
      find("恢复 48 秒").click();
      check(doc.querySelector(".timing .warn")&&id("storyTotal").textContent==="共 60 秒","silent trim");
      const count=doc.querySelector('select[aria-label="段数"]');
      count.value="4";count.dispatchEvent(new Event("change"));
      const uniform=doc.querySelector('select[aria-label="统一时长"]');
      uniform.value="6";uniform.dispatchEvent(new Event("change"));
      check(id("storyTotal").textContent==="共 24 秒"&&!overflow(),"uniform duration failed");
      find("导入分镜").click();
      check(!overflow(),"sample modal overflow");
      find("试用三段示例").click();step++;
    }else if(step===-1&&find("载入草稿 1")){
      check(modal.textContent.includes("纸船过桥")&&modal.textContent.includes("3 段"),"wrong starter");
      check(modal.scrollWidth<=modal.clientWidth+1,"sample overflow");
      find("取消").click();step++;
    }else if(step===0){
      check(!id("idea").value,"cancel applied starter");
      edit(id("idea"),"保留原来的草稿");
      doc.querySelector(".cue-editor").open=true;
      edit(id("cue-1"),"只出现一次");
      find("延至 60 秒").click();
      check(!find("设为 6 段 × 10 秒"),"preset could replace directed beats");
      check(!overflow(),"cue layout");
      find("导入分镜").click();
      const files=new DataTransfer();
      files.items.add(new File([JSON.stringify(board)],"review.json",{type:"application/json"}));
      id("storyFile").files=files.files;
      id("storyFile").dispatchEvent(new Event("change"));
      find("读取并预览").click();step++;
    }else if(step===1&&find("载入草稿 2")){
      check(modal.scrollWidth<=modal.clientWidth+1,"review overflow");
      find("载入草稿 2").click();step++;
    }else if(step===2&&shot(2)){
      check(id("idea").value===board.outline,"wrong outline");
      check(find("延至 60 秒"),"limit leaked to a different draft");
      const firstText=field("第 1 段提示词").value;
      find("延至 60 秒").click();
      check(!find("设为 6 段 × 10 秒")&&field("第 1 段提示词").value===firstText,"preset could overwrite review");
      check(id("cue-1").value===board.cues[1],"lost cue");
      setSeconds("shotSeconds1",12);
      setSeconds("shotSeconds2",7);
      check(id("storyTotal").textContent==="共 24 秒","mistimed storyboard");
      check(field("第 2 段提示词").value.includes("Create a 12-second"),"stale timing header");
      check(id("cue-2").closest("label").textContent.includes("17–24 秒"),"wrong cue offset");
      check(!overflow(),"board overflow");
      open(0);
      check(!!modal.querySelector("input[type=checkbox]:checked"),"missing sync");
      edit(field("收尾画面"),"小船靠在桥下右侧");
      edit(field("动作与先后顺序"),"小船顺流前进");
      find("保存修改").click();step++;
    }else if(step===3&&shot(0)){
      check(field("第 1 段提示词").value.includes("小船顺流前进"),"lost action");
      const second=field("第 2 段提示词");
      check(second.value.includes("Opening composition: 小船靠在桥下右侧"),"opening mismatch");
      edit(second,second.value.replace("小船靠在桥下右侧","保留这句自定义开场"));
      open(0);
      check(!modal.querySelector("input[type=checkbox]"),"manual edit would be lost");
      edit(field("收尾画面"),"小船漂到桥下");
      find("保存修改").click();
      check(field("第 2 段提示词").value.includes("保留这句自定义开场"),"manual edit overwritten");
      shot(2).open=true;shot(2).querySelector("input[type=checkbox]").click();
      open(1);
      check(!modal.querySelector("input[type=checkbox]"),"would sync across cut");
      id("close").click();
      find("逐段预览").click();step++;
    }else if(step===4&&modal.open&&find("第 2 段")){
      find("第 2 段").click();
      check(modal.querySelector("pre").textContent.includes("保留这句自定义开场"),"wrong preview");
      id("close").click();
      doc.addEventListener("click",e=>{
        const a=e.target.closest("a[download]");
        if(!a)return;
        e.preventDefault();
        frame.contentWindow.fetch(a.href).then(r=>r.json()).then(data=>{exported=data;});
      },true);
      find("导出分镜").click();step++;
    }else if(step===5&&exported){
      check(exported.segments.map(x=>x.duration_sec).join(",")==="5,12,7","changed duration on export");
      check(exported.segments[2].cut===true&&exported.cast_id===board.cast_id,"lost cut or role");
      check(!exported.request_id&&!exported.source_job_id&&!exported.auto_plan&&!("long_story" in exported),"leaked job settings");
      find("草稿 1").click();
      check(id("idea").value==="保留原来的草稿"&&id("cue-1").value==="只出现一次","lost first draft");
      find("草稿 2").click();
      frame.contentWindow.location.reload();step++;
    }else if(step===6&&shot(0)){
      check(find("恢复 48 秒"),"draft cap lost on reload");
      check(id("shotSeconds1").value==="12"&&id("storyTotal").textContent==="共 24 秒","lost times on refresh");
      check(field("第 2 段提示词").value.includes("保留这句自定义开场"),"lost edits after reload");
      open(0);
      check(modal.scrollWidth<=modal.clientWidth+1,"edit dialog overflow");
      id("close").click();
      find("草稿 3").click();
      find("连续故事").click();
      find("导入分镜").click();
      find("试用一分钟分镜").click();step++;
    }else if(step===7&&find("载入草稿 3")){
      check(modal.textContent.includes("纸船漂流")&&modal.textContent.includes("共 60 秒"),"wrong minute preview");
      check(modal.scrollWidth<=modal.clientWidth+1,"minute dialog overflow");
      find("载入草稿 3").click();step++;
    }else if(step===8&&shot(5)){
      check(!find("生成 6 段并合成")&&id("storyTotal").textContent==="共 60 秒","board enabled long mode");
      check(doc.querySelector(".timing .warn"),"no warning for long import");
      find("延至 60 秒").click();
      check(!doc.querySelector(".timing .warn")&&!overflow(),"invalid long timing");
      check(id("cue-5").closest("label").textContent.includes("50–60 秒"),"wrong final cue time");
      setSeconds("shotSeconds4",11);
      check(!find("生成 6 段并合成"),"can submit over 60 seconds");
      setSeconds("shotSeconds4",10);
      find("生成 6 段并合成").click();
      check(modal.textContent.includes("6 段 × 10 秒")&&modal.textContent.includes("费用"),"missing long notice");
      find("取消").click();
      find("生成 6 段并合成").click();
      find("开始生成").click();step++;
    }else if(step===9&&shot(5)&&doc.body.textContent.includes("offline test")){
      check(id("storyTotal").textContent==="共 60 秒"&&!overflow(),"form lost after rejected submission");
      doc.querySelector(".timing").scrollIntoView({block:"center"});
      stop("ok");
    }
    if(id("modalError"))throw new Error(id("modalError").textContent.slice(0,100));
  }catch(err){stop("step "+step+" "+err.message);}
},120);
