// All paid actions are intercepted by the isolated ui_smoke server.
const frame=document.querySelector('iframe');
let stage=0;
const check=(ok,why)=>{if(!ok)throw new Error(why);};
const tick=setInterval(()=>{
  const doc=frame.contentDocument;
  const id=n=>doc.getElementById(n);
  const select=name=>doc.querySelector('select[aria-label="'+name+'"]');
  const route=name=>doc.querySelector('[data-route="'+name+'"]');
  const set=(name,value)=>{
    const el=select(name);el.value=value;
    check(el.value===value,'unavailable '+name+' '+value);
    el.dispatchEvent(new Event('change',{bubbles:true}));
  };
  const btn=name=>[...doc.querySelectorAll('button')].find(n=>n.textContent.trim()===name&&!n.disabled);
  const report=msg=>{clearInterval(tick);fetch('/test-result',{method:'POST',body:msg});};
  const fits=()=>check(doc.documentElement.scrollWidth<=doc.documentElement.clientWidth+1,'overflow');
  try{
    if(stage===3&&btn('核对并续接任务')){
      btn('核对并续接任务').click();
      check(id('modal').textContent.includes('50 秒预估 ¥2.00–¥2.50'),'incorrect remaining fee');
      check(id('modal').scrollWidth<=id('modal').clientWidth+1,'recovery overflow');
      stage++;btn('只取回已提交段').click();return;
    }
    if(stage===4&&!id('modal').open){fits();report('ok');return;}
    if(!route('classic'))return;
    if(stage===0){
      check(route('classic').ariaPressed==='true','changed default');
      route('hosted').click();
      check(id('modal').open&&route('classic').ariaPressed==='true','unconfigured route took over');
      check(id('modal').textContent.includes('TSSL_HOSTED_TOKEN'),'missing setup instructions');
      stage=.5;btn('重新读取托管配置').click();
    }else if(stage===.5&&!id('modal').open){
      route('hosted').click();
      check(!btn('20 秒'),'extra long clip');
      check(doc.body.textContent.includes('¥0.24–¥0.30'),'estimate missing');
      btn('填入示例').click();fits();
      route('libtv').click();
      check(doc.body.textContent.includes('可能要求会员'),'missing membership warning');
      set('画布模型','star-video2-mini');
      check(!btn('20 秒')&&!select('画质').querySelector('option[value="high"]'),'mini limits');
      check(!btn('发送到 LibTV 画布'),'missing project was accepted');
      const project=doc.querySelector('input[placeholder*="画布链接"]');
      project.value='https://www.libtv.com/canvas?projectId=demo-project';
      project.dispatchEvent(new Event('input',{bubbles:true}));
      fits();btn('发送到 LibTV 画布').click();
      check(id('modal').textContent.includes('StarVideo 2.0 Mini'),'wrong model');
      check(id('modal').textContent.includes('demo-project')&&id('modal').textContent.includes('不会点击生成'),'missing canvas confirmation');
      btn('取消').click();
      btn('发送到 LibTV 画布').click();stage=.75;btn('确认发送草稿').click();
    }else if(stage===.75&&id('feedback').textContent.includes('canvas offline')){
      check(!JSON.stringify(frame.contentWindow.localStorage).includes('confirm_libtv'),'persisted canvas consent');
      route('hosted').click();fits();stage=1;btn('选择角色').click();
    }else if(stage===1&&btn('使用')){
      btn('使用').click();
      check(!!btn('仅用角色描述'),'text-only role missing');
      check(select('托管传图方式').value==='hosted_direct','direct transfer not preferred');
      btn('一键成片').click();
      check(id('modal').textContent.includes('直传 AutoDL'),'missing direct notice');
      check(!id('modal').querySelector('input')&&!id('modal').textContent.includes('tmpfiles'),'direct upload requesting staging');
      check(!!btn('开始生成'),'confirmation blocked on direct image');
      fits();btn('取消').click();
      set('托管传图方式','hosted_s3');
      check(doc.body.textContent.includes('自己的私有存储'),'storage option missing');
      set('托管传图方式','hosted_temp');set('画质','hd');
      check(doc.body.textContent.includes('¥0.78'),'1080p price missing');
      set('画质','detail');
      check(doc.body.textContent.includes('¥0.30–¥0.36'),'1088p price missing');
      btn('一键成片').click();
      check(id('modal').textContent.includes('tmpfiles.org')&&!btn('开始生成'),'missing public consent');
      check(!id('modal').querySelector('input[type=url]'),'auto upload asking for links');
      id('modal').querySelector('input[type=checkbox]').click();
      check(!!btn('开始生成'),'confirmation blocked');
      stage=1.5;btn('开始生成').click();
    }else if(stage===1.5&&id('feedback').textContent.includes('temporary blocked')){
      check(!JSON.stringify(frame.contentWindow.localStorage).includes('allow_public_upload'),'consent persisted');
      btn('一键成片').click();
      check(!btn('开始生成'),'old consent reused');
      btn('取消').click();stage=1;
      set('托管传图方式','hosted');
      set('画质','high');set('画幅','1:1');
      check(!btn('一键成片'),'2K square enabled');
      set('画幅','9:16');set('画质','standard');
      btn('一键成片').click();
      const field=id('modal').querySelector('input[type=url]');
      check(field,'missing manual URL');
      field.value='https://img.invalid/a.png?test=canary';
      check(id('modal').scrollWidth<=id('modal').clientWidth+1,'dialog overflow');
      stage++;btn('开始生成').click();
    }else if(stage===2&&id('feedback').textContent.includes('offline test')){
      check(!JSON.stringify(frame.contentWindow.localStorage).includes('canary'),'link persisted');
      btn('连续故事').click();
      set('托管传图方式','hosted_s3');
      btn('延至 60 秒').click();btn('设为 6 段 × 10 秒').click();
      check(doc.body.textContent.includes('¥2.40–¥3.00'),'long price');
      set('画质','high');check(!btn('一键成片'),'budget ignored');
      set('画质','standard');
      check(!select('转场').querySelector('option[value=motion]'),'unsupported motion');
      fits();btn('一键成片').click();
      check(id('modal').textContent.includes('暂存'),'no storage notice');
      stage++;btn('开始生成').click();
    }
  }catch(e){report('stage '+stage+' '+e.message);}
},120);
