/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8788';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/organization_form_errors_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
        await open(page,data.form);
        await page.getByRole('heading',{name:'Neue Organisation',exact:true}).waitFor();
        await reflow(page,width,enlarged);
        const main=page.locator('.bm-task-main');
        const name=main.locator('#id_name'),kind=main.locator('#id_kind');
        const button=main.getByRole('button',{name:'Organisation anlegen',exact:true});
        const cancel=main.getByRole('link',{name:'Abbrechen',exact:true});
        const error=main.locator('#organization-form-errors');
        assert.equal(await error.count(),0);
        assert((await page.locator('.page-heading').textContent()).includes(data.parent));
        assert((await main.textContent()).includes('Pflichtfelder'));
        for(const target of [name,kind]){
          assert.equal(await target.evaluate(el=>el.required),true);
          assert.equal(await main.locator('label[for="'+await target.getAttribute('id')+'"] [aria-hidden=true]').textContent(),'*');
          await size(target,'Required input');
        }
        await size(button,'Submit');await size(cancel,'Cancel');
        assert.equal(await cancel.getAttribute('href'),data.home);
        await keyboardFocus(page,name);
        await activate(button,touch);assert.equal(writes,0,'Native name required');
        assert.equal(await name.evaluate(el=>el.validity.valueMissing),true);
        await name.fill(data.name);
        await activate(button,touch);assert.equal(writes,0,'Native type required');
        assert.equal(await kind.evaluate(el=>el.validity.valueMissing),true);
        await kind.selectOption('municipality');
        await name.fill('   ');
        const invalid=page.waitForResponse(r=>r.request().method()==='POST'&&r.url()===base+data.form);
        await activate(button,touch);assert.equal((await invalid).status(),200);
        await error.waitFor();
        await reflow(page,width,enlarged);
        assert.equal(writes,1);
        assert((await error.textContent()).includes('Die Organisation wurde nicht angelegt.'));
        assert.equal(await error.locator('a').count(),1);
        const jump=error.locator('a[href="#id_name"]');
        assert.equal(await jump.count(),1);
        assert.equal(await kind.inputValue(),'municipality');
        assert.equal(await name.getAttribute('aria-invalid'),'true');
        await activate(jump,touch);
        await page.waitForURL(base+data.form+'#id_name');
        assert(await name.evaluate(el=>document.activeElement===el),'Native error link focuses field');
        await name.fill(data.name);
        const saved=page.waitForResponse(r=>r.request().method()==='POST'&&r.url()===base+data.form);
        await activate(button,touch);
        const redirect=await saved;assert.equal(redirect.status(),302);
        assert.equal(redirect.headers().location,data.home);
        await page.waitForURL(url=>url.origin===base&&url.pathname===data.home); // HTTP redirect preserves an existing fragment
        await page.getByText('Organisation angelegt. Ihr Verwaltungszugriff wurde ausdrücklich zugewiesen.',{exact:true}).waitFor();
        assert.equal(writes,2);
        await page.reload();assert.equal(writes,2);
        console.log('Organization form browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' required labels/blocks, invalid CSRF POST and exact focused error link, corrected synthetic POST/redirect, reflow/focus/44px; no replay.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
