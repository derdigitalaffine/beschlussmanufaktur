/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8787';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/protected_proposal_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
async function open(page,path){
  const res=await page.goto(base+path);
  assert.equal(res.status(),200);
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
  assert(sizing.sectionScroll<=sizing.sectionWidth+1,'Form overflow at '+width+'px '+JSON.stringify(sizing));
  if(enlarged)assert(sizing.rootFont>=32,'Expected 200% root text size');
}
async function size(locator,label){
  const box=await locator.boundingBox(); assert(box&&box.width>=44&&box.height>=44,label+' target '+JSON.stringify(box));
}
async function activate(locator,touch){if(touch)await locator.tap();else await locator.click();}
async function keyboardFocus(page,target){
  let focused=false;
  for(let i=0;i<100;i++){await page.keyboard.press('Tab');if(await target.evaluate(node=>document.activeElement===node)){focused=true;break;}}
  assert(focused,'Keyboard reaches form field');
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),'Visible keyboard focus');
}
(async()=>{
  let browser;
  try{
    const fixture=await ready();browser=await chromium.launch();
    for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
      const data=fixture.cases[i];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();
        let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        for(const [index,form] of data.forms.entries()){
          const before=writes;
          await open(page,form.entry);
          assert((await page.locator('main').textContent()).includes(form.original));
          const link=page.locator('a[href="'+form.url+'"]');
          assert.equal(await link.count(),1);
          await Promise.all([page.waitForURL(base+form.url),activate(link,touch)]);
          const heading=page.getByRole('heading',{name:form.heading,exact:true});
          await heading.waitFor();
          await reflow(page,width,enlarged);
          const back=page.getByRole('link',{name:new RegExp(form.back)});
          const cancel=page.getByRole('link',{name:'Abbrechen',exact:true});
          assert.equal(await back.getAttribute('href'),form.entry);
          assert.equal(await cancel.getAttribute('href'),form.entry);
          const field=page.locator('textarea[name="content"]'),reason=page.locator('input[name="reason"]');
          const submit=page.getByRole('button',{name:'Vorschlag speichern',exact:true});
          assert.equal(await field.inputValue(),form.original);
          assert.equal(await page.locator('input[name="'+form.versionField+'"]').inputValue(),'7');
          assert((await page.locator('main').textContent()).includes('Ihr Vorschlag wird intern geprüft.'));
          assert.equal(await page.getByText('Stammdaten speichern',{exact:true}).count(),0);
          for(const [label,target] of [['Rückweg',back],['Abbrechen',cancel],['Speichern',submit],['Begründung',reason]])await size(target,label);
          await keyboardFocus(page,field);
          await Promise.all([page.waitForURL(base+form.entry),activate(cancel,touch)]);
          assert.equal(writes,before);
          await Promise.all([page.waitForURL(base+form.url),activate(link,touch)]);
          await field.fill('Synthetischer Änderungsvorschlag '+i+'/'+index+'\nZweite Zeile');
          await activate(submit,touch);
          assert.equal(writes,before,'Native required should block empty reason');
          assert.equal(await reason.evaluate(el=>el.validity.valueMissing),true);
          await reason.fill('   ');
          const invalid=page.waitForResponse(r=>r.request().method()==='POST'&&r.url()===base+form.url);
          await activate(submit,touch);
          assert.equal((await invalid).status(),200);
          await page.locator('.bm-task-field-error .bm-task-error').waitFor();
          assert.equal(writes,before+1);
          assert.equal(await field.inputValue(),'Synthetischer Änderungsvorschlag '+i+'/'+index+'\nZweite Zeile');
          assert.equal(await cancel.getAttribute('href'),form.entry);
          await reflow(page,width,enlarged);
          await reason.fill('Synthetische Begründung');
          await Promise.all([page.waitForURL(base+form.entry),activate(submit,touch)]);
          await page.getByText(/Vorschlag (gespeichert|wartet auf interne Abholung)/).first().waitFor();
          assert.equal(writes,before+2);
          assert((await page.locator('main').textContent()).includes(form.original));
          await page.reload();
          assert((await page.locator('main').textContent()).includes(form.original));
          assert.equal(writes,before+2,'Reload must not repeat POST');
        }
        console.log('Protected proposals browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' both native GET/cancel, 2 required blocks, 2 invalid CSRF POST and 2 corrected pending POST; unchanged original/reflow/focus/44px.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
