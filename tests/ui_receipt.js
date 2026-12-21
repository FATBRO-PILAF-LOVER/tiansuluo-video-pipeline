// Open an old unknown job. Only send after an explicit confirmation to the local test handler.
const frame=document.querySelector('iframe');
let step=0;
const tick=setInterval(()=>{
  const doc=frame.contentDocument;
  const id=n=>doc.getElementById(n);
  const btn=name=>[...doc.querySelectorAll('button')].find(b=>b.textContent.trim()===name&&!b.disabled);
  const report=msg=>{clearInterval(tick);fetch('/test-result',{method:'POST',body:msg});};
  const check=(ok,msg)=>{if(!ok)throw new Error(msg);};
  const fits=()=>check(doc.documentElement.scrollWidth<=doc.documentElement.clientWidth+1,'page overflow');
  try{
    if(step===0&&id('history')?.onclick){step++;id('history').click();}
    else if(step===1&&btn('打开')){step++;btn('打开').click();}
    else if(step===2&&btn('复制为直传草稿')){
      fits();
      check(doc.querySelector('a[href="https://www.autodl.art/large-model/call-logs"]'),'log link missing');
      check(doc.querySelector('.actual-prompt')?.textContent.includes('保持原稿'),'original missing');
      btn('核对并续接任务').click();
      check(id('modal').querySelector('input[placeholder*="task_id"]'),'task id not required');
      check(!id('modal').querySelector('input[type=checkbox]'),'retrieval asked to publish again');
      btn('取消').click();step++;btn('复制为直传草稿').click();
    }else if(step===3&&btn('按剧本生成')){
      fits();
      check(doc.querySelector('select[aria-label="托管传图方式"]').value==='hosted_direct','copy chose wrong backend');
      step=3.5;btn('本机检查图片').click();
    }else if(step===3.5&&doc.body.textContent.includes('1 张图通过本机检查')){
      fits();
      btn('按剧本生成').click();
      const dialog=id('modal');
      check(dialog.textContent.includes('15 秒预估 ¥0.60–¥0.75'),'estimate changed');
      check(dialog.textContent.includes('重复计费')&&dialog.textContent.includes('直传 AutoDL'),'missing warning');
      check(!dialog.querySelector('input'),'direct copy requested public URLs or consent');
      btn('取消').click();step=4;
    }else if(step===4&&!id('modal').open){
      btn('按剧本生成').click();step++;btn('开始生成').click();
    }else if(step===5&&id('feedback').textContent.includes('offline test'))report('ok');
  }catch(e){report('receipt stage '+step+' '+e.message);}
},120);
