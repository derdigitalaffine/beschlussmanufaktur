/* Real native GET/POST on synthetic loopback, with competing browser sessions. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8779';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/consultation_amendment_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
async function reflow(page,width,enlarged){
  if(enlarged)await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
  const sizing=await page.evaluate(()=>{
    const form=document.querySelector('.bm-task-main');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      formScroll:form.scrollWidth,formWidth:form.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.formScroll<=sizing.formWidth+1,'Form overflow at '+width+'px');
  if(enlarged)assert(sizing.rootFont>=32,'Expected 200% root text size');
}
async function size(locator,label){
  const box=await locator.boundingBox();
  assert(box && box.width>=44 && box.height>=44,label+' target '+JSON.stringify(box));
}
async function keyboardFocus(page,target){
  let focused=false;
  for(let i=0;i<100;i++){
    await page.keyboard.press('Tab');
    if(await target.evaluate(node=>document.activeElement===node)){focused=true;break;}
  }
  assert(focused,'Keyboard reaches amendment field');
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),
    'Visible keyboard focus');
}
async function activate(locator,touch){
  if(touch)await locator.tap();else await locator.click();
}
const markdown=page=>page.getByLabel(/^Lokale Ergänzung \(Markdown\):?$/);
const reason=page=>page.getByLabel(/^Begründung:?$/);
const button=page=>page.getByRole('button',{name:'Lokale Ergänzung speichern',exact:true});
const form=page=>page.locator('form.bm-task-form');
async function open(page,path){
  const response=await page.goto(base+path);
  assert.equal(response.status(),200,path);
}
async function login(browser,credentials,options={}){
  const context=await browser.newContext(options);
  await context.addCookies([{name:credentials.cookieName,value:credentials.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
  return context;
}
async function submit(page,target,touch,expectedStatus){
  const [response]=await Promise.all([
    page.waitForResponse(resp=>resp.request().method()==='POST' && resp.url()===base+target),
    activate(button(page),touch),
  ]);
  assert.equal(response.status(),expectedStatus);
  await page.waitForLoadState('domcontentloaded');
}
(async()=>{
  let browser;
  try{
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(let i=0;i<cases.length;i++){
      const [width,javaScriptEnabled,touch,enlarged]=cases[i],data=fixture.cases[i];
      const primary=await login(browser,data.primary,{javaScriptEnabled,hasTouch:touch,viewport:{width,height:900}});
      const concurrent=await login(browser,data.concurrent);
      const reader=await login(browser,data.reader);
      try{
        const page=await primary.newPage(),peer=await concurrent.newPage(),check=await reader.newPage();
        let posts=0;page.on('request',req=>{if(req.method()==='POST')posts++;});
        await open(page,data.edit);
        await reflow(page,width,enlarged);
        await page.getByRole('heading',{name:'Gremienbezogene Ergänzung',exact:true}).waitFor();
        assert.equal(await page.getByRole('heading',{name:'Gremienbezogene Ergänzung',exact:true}).count(),1,'Amendment heading');
        assert.equal(await markdown(page).inputValue(),'Bisherige lokale Ergänzung');
        assert.equal(await form(page).locator('[name="expected_version"]').inputValue(),'4');
        assert(await form(page).locator('[name="csrfmiddlewaretoken"]').inputValue());
        assert(await markdown(page).evaluate(node=>node.required && node.maxLength===100000));
        assert(await reason(page).evaluate(node=>node.required && node.maxLength===500));
        assert.equal(await page.getByText('Frühere Amtszeiten',{exact:true}).count(),0);
        const heading=await page.locator('.page-heading').textContent();
        for(const value of [data.subject,data.number,data.committee])assert.equal(heading.includes(value),data.canRead);
        const back=page.locator('a.bm-work-back');
        assert.equal(await back.getAttribute('href'),data.canRead?data.detail:data.list);
        const cancel=form(page).getByRole('link',{name:'Abbrechen',exact:true});
        assert.equal(await cancel.getAttribute('href'),data.canRead?data.detail:data.list);
        if(!data.canRead){
          const main=await page.locator('#inhalt').innerHTML();
          assert(!main.includes(data.subject) && !main.includes(data.committee) && !main.includes(data.detail));
        }
        await size(markdown(page),'Text field');
        await size(reason(page),'Reason field');
        await size(button(page),'Save');
        await size(cancel,'Cancel');
        await keyboardFocus(page,markdown(page));
        await activate(cancel,touch);
        await page.waitForURL(base+(data.canRead?data.detail:data.list));
        if(data.canRead){await page.locator('#beratungsfolge').waitFor();assert.equal(await page.locator('#beratungsfolge').count(),1,'Existing consultation anchor');}
        assert.equal(posts,0,'Native return not a POST');
        await open(page,data.edit);
        const draft='Eigener fiktiver Entwurf <b> &\nZweite Zeile';
        const explanation='Fiktiver Grund zur lokalen Ergänzung';
        await markdown(page).fill(draft);
        await reason(page).fill(explanation);
        // Existing legitimate collaborative save in a second session.
        await open(peer,data.edit);
        await markdown(peer).fill('Parallel gespeicherte lokale Fassung');
        await reason(peer).fill('Fiktiver paralleler Grund');
        await submit(peer,data.edit,false,302);
        await peer.waitForURL(base+data.list);
        await submit(page,data.edit,touch,200);
        const conflict=form(page).getByRole('alert');
        await conflict.waitFor();
        assert.equal(await conflict.count(),1,'Visible version conflict alert');
        assert((await conflict.textContent()).includes('Lokale Ergänzung wurde geändert. Bitte neu laden.'));
        assert.equal(await markdown(page).inputValue(),draft);
        assert.equal(await reason(page).inputValue(),explanation);
        assert.equal(await form(page).locator('[name="expected_version"]').inputValue(),'4');
        assert.equal(posts,1);
        await reflow(page,width,enlarged);
        // Check the persisted parallel state before voluntarily reconciling.
        await open(check,data.edit);
        assert.equal(await markdown(check).inputValue(),'Parallel gespeicherte lokale Fassung');
        assert.equal(await form(check).locator('[name="expected_version"]').inputValue(),'5');
        await open(page,data.edit);
        assert.equal(await markdown(page).inputValue(),'Parallel gespeicherte lokale Fassung');
        assert.equal(await form(page).locator('[name="expected_version"]').inputValue(),'5');
        await markdown(page).fill(draft+'\nNach manuellem Abgleich');
        await reason(page).fill(explanation);
        await submit(page,data.edit,touch,302);
        await page.waitForURL(base+data.list);
        assert.equal(posts,2);
        await open(check,data.edit);
        assert.equal(await markdown(check).inputValue(),draft+'\nNach manuellem Abgleich');
        assert.equal(await form(check).locator('[name="expected_version"]').inputValue(),'6');
        await open(check,data.other);
        assert.equal(await markdown(check).inputValue(),'Andere lokale Ergänzung');
        assert.equal(await form(check).locator('[name="expected_version"]').inputValue(),'7');
        await open(check,data.detail);
        assert((await check.locator('#inhalt').textContent()).includes('Unveränderter Originalwortlaut'));
        console.log('Consultation amendment '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')+
          ': role-scoped return, 44px/focus/reflow, real competing CSRF saves, stale conflict retains input, manual reconciliation v6, untouched other v7 and original wording.');
      }finally{await primary.close();await concurrent.close();await reader.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
