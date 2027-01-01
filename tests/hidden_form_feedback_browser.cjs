/* Real native forms and version-error recovery using only synthetic browser records. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8784';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/hidden_form_feedback_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-task-main');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.sectionScroll<=sizing.sectionWidth+1,'Form overflow at '+width+'px');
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
  assert(focused,'Keyboard reaches form field');
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),
    'Visible keyboard focus');
}
async function activate(locator,touch){
  if(touch)await locator.tap();else await locator.click();
}
async function login(browser,credentials,options={}){
  const context=await browser.newContext(options);
  await context.addCookies([{name:credentials.cookieName,value:credentials.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
  return context;
}
const form=page=>page.locator('form.bm-task-form');
const token=page=>form(page).locator('[name="expected_version"]');
const field=(page,name)=>form(page).locator('[name="'+name+'"]');
const feedback=page=>form(page).locator('.bm-hidden-field-feedback');
const save=page=>form(page).locator('button[type="submit"]');
async function open(page,path){
  const response=await page.goto(base+path);
  assert.equal(response.status(),200);
  await form(page).waitFor();
}
async function post(page,path,touch,status){
  assert(await form(page).locator('[name="csrfmiddlewaretoken"]').inputValue());
  assert(await form(page).evaluate(node=>node.checkValidity()),'Ordinary visible fields are valid');
  const [response]=await Promise.all([
    page.waitForResponse(resp=>resp.request().method()==='POST' && resp.url()===base+path),
    activate(save(page),touch),
  ]);
  assert.equal(response.status(),status);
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
      const ctx=await login(browser,data,{javaScriptEnabled,hasTouch:touch,viewport:{width,height:900}});
      try{
        const page=await ctx.newPage();
        let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        for(const entry of data.forms){
          await open(page,entry.url);
          await reflow(page,width,enlarged);
          assert.equal(await feedback(page).count(),0);
          const baseline=await token(page).inputValue();
          assert(baseline,'Naturally rendered expected version');
          const input=field(page,entry.field);
          assert.equal(await input.inputValue(),entry.original);
          await size(input,'Edited field '+entry.type);
          await size(field(page,'reason'),'Reason');
          await size(save(page),'Save');
          await size(form(page).getByRole('link',{name:'Abbrechen',exact:true}),'Cancel');
          if(entry.type==='record')await keyboardFocus(page,input);
          const reason='Fiktive Begründung '+entry.type;
          await input.fill(entry.draft);
          await field(page,'reason').fill(reason);
          // Simulate missing/damaged form state in this isolated fixture only.
          // The browser still submits the ordinary real form with CSRF;
          // the existing server must reject, not repair the hidden version.
          const defective=i===2&&entry.type!=='structure'?'ungueltig':'';
          if(i===0)await token(page).evaluate(node=>node.removeAttribute('name'));
          else await token(page).evaluate((node,value)=>{node.value=value;},defective);
          await post(page,entry.url,touch,200);
          await feedback(page).waitFor();
          assert.equal(await feedback(page).count(),1);
          assert.equal(await feedback(page).getAttribute('role'),'alert');
          const message=await feedback(page).textContent();
          assert(message.includes('Der Formularstand fehlt oder ist ungültig.'));
          assert(message.includes('Sichern Sie Ihre eingegebenen Angaben'));
          assert(message.includes('Ihre Eingaben wurden nicht gespeichert.'));
          assert.equal(await field(page,entry.field).inputValue(),entry.draft);
          assert.equal(await field(page,'reason').inputValue(),reason);
          assert.equal(await token(page).inputValue(),defective);
          await reflow(page,width,enlarged);
          // Intentional user navigation back to the current persisted record.
          await open(page,entry.url);
          assert.equal(await feedback(page).count(),0);
          assert.equal(await field(page,entry.field).inputValue(),entry.original);
          assert.equal(await token(page).inputValue(),baseline);
        }
        assert.equal(writes,4);
        const record=data.forms[0];
        await open(page,record.url);
        const version=await token(page).inputValue();
        await field(page,'name').fill(record.draft);
        await field(page,'reason').fill('Fiktiver veralteter Stand');
        await token(page).evaluate(node=>{node.value='999';});
        await post(page,record.url,touch,200);
        const stale=form(page).getByRole('alert').filter({hasText:'Zwischenzeitlich geändert. Bitte neu laden.'});
        await stale.waitFor();
        assert.equal(await feedback(page).count(),0);
        assert.equal(await field(page,'name').inputValue(),record.draft);
        assert.equal(await token(page).inputValue(),'999');
        await open(page,record.url);
        assert.equal(await field(page,'name').inputValue(),record.original);
        assert.equal(await token(page).inputValue(),version);
        // Existing native required-field check remains distinct from server version errors.
        await field(page,'name').fill('');
        await field(page,'reason').fill('Fiktiver sichtbarer Fehler');
        assert.equal(await field(page,'name').evaluate(node=>node.validity.valueMissing),true);
        await activate(save(page),touch);
        assert.equal(writes,5,'Missing required name blocks native submission');
        assert.equal(await feedback(page).count(),0);
        // Explicit valid action only after re-opening and reconciling the fixture.
        await open(page,record.url);
        await field(page,'name').fill(record.draft);
        await field(page,'reason').fill('Fiktiver Grund nach Abgleich');
        await post(page,record.url,touch,302);
        await page.waitForURL(base+data.registry);
        assert.equal(writes,6);
        await open(page,record.url);
        assert.equal(await field(page,'name').inputValue(),record.draft);
        assert.equal(Number(await token(page).inputValue()),Number(version)+1);
        assert.equal(await feedback(page).count(),0);
        console.log('Hidden form feedback '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')+
          ': four native forms, 44px/focus/reflow, four damaged-version CSRF POSTs retain entries without mutation, one stale POST rejected, native required block, explicit reconciled synthetic record save only.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
