/* Real two-tab personal-note conflict synthetic internal/protected WSGI. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const role=process.argv[2];assert(['internal','protected'].includes(role));
const base='http://127.0.0.1:'+(role==='internal'?8815:8816);
const server=spawn(process.env.TEST_PYTHON||'python',['tests/personal_note_conflict_fixture.py',role],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-note-grid');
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
        const first=await ctx.newPage(),second=await ctx.newPage();let writes=0;
        for(const page of [first,second])page.on('request',req=>{if(req.method()==='POST')writes++;});
        const editor=page=>page.locator('#personal-note-text');
        const version=page=>page.locator('input[name=version]');
        const pending=page=>page.locator('#pending-text');
        const submit=page=>page.locator('.bm-note-editor button[type=submit]');
        const preview=page=>page.locator('.bm-note-preview-content');
        async function verify(page,v,current){
          assert.equal(await version(page).getAttribute('value'),String(v));
          assert.equal(await editor(page).inputValue(),current);
          assert.equal((await preview(page).textContent()).trim(),current);
          assert.equal(await page.locator('form textarea[name=markdown]').count(),1);
          await reflow(page,width,enlarged);
          await size(submit(page),'Notiz speichern');
        }
        async function save(page,status){
          const post=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===data.url);
          const nav=page.waitForNavigation();
          await activate(submit(page),touch);
          assert.equal((await post).status(),status);
          await nav;
        }
        async function guard(page,v,current){
          const s=await (await page.request.get(base+'/__fixture__/state/')).json();
          assert.equal(s.unchanged,true);
          const n=s.notes.find(n=>n.id===data.id);
          assert.deepEqual([n.version,n.text],[v,current]);
        }
        const old='ALT '+i,newText='NEU '+i,local='LOKAL '+i,combined=newText+' und '+local;
        await open(first,data.url);await open(second,data.url);
        await verify(first,1,old);await verify(second,1,old);
        await editor(first).fill(local);await editor(second).fill(newText);
        await save(second,302);await verify(second,2,newText);await guard(second,2,newText);
        await save(first,409);await verify(first,2,newText);
        assert.equal(await pending(first).inputValue(),local);
        assert.equal(await pending(first).getAttribute('readonly'),'');
        assert.equal(await pending(first).getAttribute('name'),null);
        assert.equal(await pending(first).evaluate(el=>el.closest('form')===null),true);
        assert.equal(await pending(first).getAttribute('aria-describedby'),'pending-help');
        assert((await first.getByRole('alert').textContent()).includes('Ihre Eingabe wurde nicht gespeichert.'));
        assert.equal(await first.locator('.bm-note-editor form').evaluate(el=>new FormData(el).get('markdown')),newText);
        await keyboardFocus(first,pending(first));
        await guard(first,2,newText);
        await save(first,302);await verify(first,3,newText);await guard(first,3,newText);
        assert.equal(await pending(first).count(),0);
        await editor(first).fill(combined);await save(first,302);await verify(first,4,combined);await guard(first,4,combined);
        const invalid='Nicht gespeichert <Beleg> & Text';
        await editor(first).fill(invalid);await version(first).evaluate(el=>{el.value='ungültig';});
        await save(first,400);await verify(first,4,combined);
        assert.equal(await pending(first).inputValue(),invalid);
        assert.equal(await first.locator('.bm-note-preview-content').getByText(invalid,{exact:true}).count(),0);
        await guard(first,4,combined);
        await open(first,data.url);await verify(first,4,combined);assert.equal(await pending(first).count(),0);
        assert.equal(writes,5);
        console.log('Personal note conflict: '+role+' '+width+'px two tabs, real 409/400, current version/text/preview, separate readonly pending, explicit merge, stored scope unchanged');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
