/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8790';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/offline_meeting_choices_fixture.py'],{stdio:['ignore','pipe','pipe']});
let logs='';
server.stderr.on('data',chunk=>{logs+=chunk;});
function ready(){
  return new Promise((resolve,reject)=>{
    let line='';
    const timeout=setTimeout(()=>reject(new Error('Fixture startup timed out')),30000);
    server.stdout.on('data',chunk=>{
      line+=String(chunk);
      const nl=line.indexOf('\n');
      if(nl===-1)return;
      clearTimeout(timeout);
      try{resolve(JSON.parse(line.slice(0,nl)));}
      catch{reject(new Error('Invalid fixture startup metadata'));}
    });
    server.on('exit',code=>{clearTimeout(timeout);reject(new Error('Fixture exited '+code));});
  });
}
(async()=>{
  let browser;
  try{
    const fixture=await ready();browser=await chromium.launch();
    for(const [roleIndex,width,touch] of [[0,320,true],[1,390,true],[0,1280,false]]){
      const data=fixture.cases[roleIndex];
      const ctx=await browser.newContext({hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();
        let writes=0,listGets=0,identityGets=0;
        page.on('request',req=>{
          if(req.method()==='POST')writes++;
          if(req.method()==='GET'&&req.url()===base+'/offline/sitzungen/')listGets++;
          if(req.method()==='GET'&&req.url()===base+'/offline/identitaet/')identityGets++;
        });
        const selected=page.locator('#meeting');
        async function open(chosen){
          const response=page.waitForResponse(r=>r.url()===base+'/offline/sitzungen/'&&r.request().method()==='GET');
          const result=await page.goto(base+'/static/offline.html'+(chosen?'?meeting='+chosen:''));
          assert.equal(result.status(),200);
          const json=await response;assert.equal(json.status(),200);
          assert.deepEqual(await json.json(),{meetings:data.options});
          await page.waitForFunction(count=>document.querySelector('#meeting').options.length===count,data.options.length);
          await page.waitForFunction(()=>document.querySelector('#status').textContent.startsWith('Online'));
          assert.deepEqual(await selected.locator('option').evaluateAll(nodes=>nodes.map(el=>({id:el.value,title:el.textContent}))),data.options);
          assert.equal(await selected.inputValue(),chosen||data.options[0].id);
          assert(await page.locator('#workspace').isHidden());
          assert.deepEqual(await page.evaluate(()=>OfflineStore.list()),[]);
        }
        await open(null);
        assert.equal(await selected.locator('option').count(),roleIndex===0?12:10);
        assert(data.options.some(x=>x.title.includes(' · Rat · Gleichnamige Sitzung')));
        assert(!data.options.some(x=>x.title.includes('Fremdes Gremium')));
        if(roleIndex===1)assert(!data.options.some(x=>x.title.includes('Anderes Gremium')));
        if(width<1000)await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
        const box=await selected.boundingBox();assert(box&&box.width>0&&box.height>0,'Visible native select');
        let focused=false;
        for(let i=0;i<30;i++){await page.keyboard.press('Tab');if(await selected.evaluate(el=>document.activeElement===el)){focused=true;break;}}
        assert(focused,'Keyboard reaches native selector');
        const last=data.options.at(-1).id;
        await selected.selectOption(last);assert.equal(await selected.inputValue(),last);
        await open(last);
        await selected.selectOption(data.options[0].id);
        assert.equal(await selected.inputValue(),data.options[0].id);
        assert.equal(writes,0,'No package preparation or synchronization');
        assert.equal(listGets,2);assert.equal(identityGets,2);
        console.log('Offline planned selector browser: '+width+'px '+data.role+' '+data.options.length+' real WSGI choices, exact order/labels/IDs, first/default and deep link, native selection/keyboard; no storage or POST.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
