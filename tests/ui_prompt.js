// Simulate a missing hosted token, then switch services with one reviewed script.
const frame=document.querySelector('iframe');
let step=0;
const timer=setInterval(()=>{
  const doc=frame.contentDocument;
  const find=key=>doc.querySelector(key);
  const btn=name=>[...doc.querySelectorAll('button')].find(x=>x.textContent.trim()===name&&!x.disabled);
  const done=msg=>{clearInterval(timer);fetch('/test-result',{method:'POST',body:msg});};
  const route=name=>find('[data-route="'+name+'"]');
  try{
    if(step===0&&btn('填入示例')){
      const transfer=new DataTransfer();
      transfer.items.add(new File(['demo'],'demo.png',{type:'image/png'}));
      doc.dispatchEvent(new ClipboardEvent('paste',{clipboardData:transfer,cancelable:true}));
      if(!btn('用作角色图')||!btn('用作场景图'))return done('missing paste choices');
      find('#close').click();
      step++;btn('填入示例').click();btn('优化提示词').click();
    }else if(step===1&&btn('按剧本生成')){
      step++;route('hosted').click();
      if(route('classic').ariaPressed!=='true')return done('unexpected switch');
      btn('重新读取托管配置').click();
    }else if(step===2&&!find('#modal').open){
      step++;route('hosted').click();
      if(route('hosted').ariaPressed!=='true')return done('no hosted switch');
      route('classic').click();btn('按剧本生成').click();
      if(!find('#modal').textContent.includes('已确认的提示词'))return done('missing script source');
      btn('开始生成').click();
    }else if(step===3&&doc.body.textContent.includes('等待实例')){
      if(find('#editor .actual-prompt')?.textContent!=='OPTIMIZED: green ball on blue water')return done('stale prompt');
      if(find('#editor details')?.open!==false)return done('idea not collapsed');
      if(doc.documentElement.scrollWidth>doc.documentElement.clientWidth+1)return done('overflow');
      done('ok');
    }
  }catch(e){done(step+' '+e.message);}
},100);
