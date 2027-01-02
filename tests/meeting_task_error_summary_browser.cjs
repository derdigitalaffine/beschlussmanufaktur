/* Real internal meeting task forms: native and server-invalid submissions only. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8813';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/meeting_task_error_summary_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.meeting-task');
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
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        const form=page.locator('.meeting-task form'),submit=form.locator('button[type=submit]');
        const field=name=>form.locator('[name="'+name+'"]');
        const summary=form.locator('.task-errors');
        async function start(url){
          await open(page,url);
          assert.equal(await summary.count(),0);
          await reflow(page,width,enlarged);
          await field('title').fill('');
        }
        async function invalidPost(nativeRequired='title'){
          // First exercise genuine native constraint validation. Only then
          // disable it on this synthetic form to reach server error rendering.
          const prior=writes;
          await activate(submit,touch);
          assert.equal(await field(nativeRequired).evaluate(el=>el.required&&el.validity.valueMissing),true,'Native missing '+nativeRequired+' at '+new URL(page.url()).pathname);
          assert.equal(writes,prior);
          await form.evaluate(el=>{el.noValidate=true;el.elements.expected_version.value='ungültig';});
          const post=page.waitForResponse(r=>r.request().method()==='POST');
          const nav=page.waitForNavigation();
          await activate(submit,touch);
          assert.equal((await post).status(),200);
          await nav;
          assert.equal(writes,prior+1);
          await summary.waitFor();
          await reflow(page,width,enlarged);
          assert.equal(await summary.getAttribute('role'),'alert');
          assert(await summary.locator('.task-error-links').count()===1);
        }
        async function checkErrors(required){
          const links=summary.locator('.task-error-links a');
          const targets=await links.evaluateAll(nodes=>nodes.map(el=>el.getAttribute('href')));
          assert.equal(new Set(targets).size,targets.length);
          for(const name of required)assert(targets.includes('#id_'+name),'Missing error for '+name);
          assert(!targets.includes('#id_expected_version'));
          assert.equal(await summary.locator('.task-error-links li').count(),targets.length);
          for(const [i,href] of targets.entries()){
            const id=href.slice(1);
            const target=page.locator('[id="'+id+'"]');
            assert.equal(await target.count(),1);
            const messages=page.locator('[id="'+id+'_error"]');
            assert.equal(await messages.count(),1,'Field error ID must be unique: '+id);
            const label=await page.locator('label[for="'+id+'"]').textContent();
            const errorText=(await messages.locator('li').allTextContents()).map(s=>s.trim());
            const normalize=s=>s.replace(/\s+/g,' ').trim();
            assert(errorText.length>0);
            assert.equal(normalize(await links.nth(i).textContent()),normalize(label.trim().replace(/:$/,'')+': '+errorText.join('; ')));
            assert((await target.getAttribute('aria-describedby')||'').split(' ').includes(id+'_error'));
          }
          const first=links.first();
          await activate(first,touch);
          assert.equal(await page.evaluate(()=>document.activeElement.id),targets[0].slice(1));
          assert(await page.locator('[id="'+targets[0].slice(1)+'"]').evaluate(el=>getComputedStyle(el).outlineStyle!=='none'||getComputedStyle(el).boxShadow!=='none'));
          await reflow(page,width,enlarged);
        }
        await start(data.plan);
        await field('committee').selectOption(data.committee);
        await field('chair').selectOption(data.chair);
        await field('scribe').selectOption(data.clerk);
        await field('starts_at').fill('');await field('ends_at').fill('');
        await field('location').fill('Eingegebener Beispielort');
        await field('statutory_count').fill('13');await field('invitation_days').fill('4');
        await invalidPost();await checkErrors(['title','starts_at','ends_at']);
        assert.equal(await field('location').inputValue(),'Eingegebener Beispielort');
        await start(data.agenda);
        await field('position').fill('0');await field('markdown').fill('Fiktiver, nicht gespeicherter Unterlagentext');
        await invalidPost();await checkErrors(['title']);
        assert.equal(await field('markdown').inputValue(),'Fiktiver, nicht gespeicherter Unterlagentext');
        await start(data.amendment);
        await field('kind').selectOption('urgent');await field('reason').fill('');await field('position').fill('0');
        await field('markdown').fill('Fiktive Nachtragsunterlage');
        assert.equal(await field('title').evaluate(el=>el.required),false,'Amendment title is conditional on kind, not globally required');
        await invalidPost('reason');await checkErrors(['reason','title','position']);
        assert((await summary.locator('a[href="#id_position"]').textContent()).includes('; '));
        assert.equal(await field('markdown').inputValue(),'Fiktive Nachtragsunterlage');
        assert.equal(writes,3);
        assert.equal((await (await page.request.get(base+'/__fixture__/unchanged/')).json()).unchanged,true,'Stored meeting, agenda, amendment, audit unchanged');
        console.log('Meeting task errors: '+width+'px three native blocks and three invalid CSRF POSTs, complete error list and unique inline IDs, anchor focus, draft values and stored state unchanged');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
