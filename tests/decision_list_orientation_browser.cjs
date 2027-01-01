/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8793';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/decision_list_orientation_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.decision-worklist');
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
    for(const [roleIndex,width,js,touch,enlarged] of [[0,320,false,true,true],[0,390,true,true,true],[0,1280,true,false,false],[1,390,true,true,true]]){
      const data=fixture.cases[roleIndex];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,fixture.url);
        const section=page.locator('.decision-worklist');
        const search=section.locator('#decision-search'),state=section.locator('#decision-state'),focus=section.locator('#decision-focus');
        const submit=section.getByRole('button',{name:'Ergebnisse anzeigen',exact:true});
        const rows=section.locator('ul.ui-list .ui-item');
        const status=section.locator('.ui-section-heading [role=status]');
        await reflow(page,width,enlarged);
        for(const target of [search,state,focus,submit])await size(target,'Decision filter control');
        await keyboardFocus(page,search);
        const stateLabel=await state.locator('option[value=open]').textContent();
        assert(stateLabel.endsWith('(28)'),'Global scope count '+stateLabel);
        assert.equal(await state.getAttribute('aria-describedby'),'decision-state-scope');
        assert((await section.locator('#decision-state-scope').textContent()).includes('unabhängig von Suche'));
        await search.fill(fixture.query);await state.selectOption('open');await focus.selectOption('mine');
        await Promise.all([page.waitForURL(url=>url.searchParams.get('focus')==='mine'&&url.hash==='#decisions-title'),activate(submit,touch)]);
        assert.equal(await page.evaluate(()=>document.activeElement.id),'decisions-title');
        assert.equal(await search.inputValue(),fixture.query);
        assert.equal(await state.locator('option[value=open]').textContent(),stateLabel);
        const mine=section.locator('.decision-metric-link[href*="focus=mine"]'),overdue=section.locator('.decision-metric-link[href*="focus=overdue"]');
        assert.equal(await mine.getAttribute('aria-current'),'true');
        assert.equal(await overdue.getAttribute('aria-current'),null);
        assert.equal(await mine.locator('strong').textContent(),roleIndex===0?'27':'0');
        assert.equal(await overdue.locator('strong').textContent(),'27');
        if(roleIndex===1){
          assert.equal(await rows.count(),0);
          await section.getByRole('heading',{name:'Keine passenden Beschlüsse',exact:true}).waitFor();
          await Promise.all([page.waitForURL(url=>url.searchParams.get('focus')==='overdue'),activate(overdue,touch)]);
          assert.equal(await rows.count(),25);
          console.log('Decision list orientation browser: member mine zero / overdue 27, accessible total 28, native focused shortcut; GET only.');
        }else{
          assert.equal(await rows.count(),25);
          assert((await status.textContent()).includes('Beschlüsse 1–25 von 27'));
          await reflow(page,width,enlarged);
          await size(mine,'Mine shortcut');await size(overdue,'Overdue shortcut');
          let found=new Map();
          async function recordRows(){
            for(const link of await rows.locator('.decision-open').all()){
              const href=await link.getAttribute('href'),id=href.split('/')[2],url=new URL(href,base);
              assert.equal(url.searchParams.get('q'),fixture.query);
              assert.equal(url.searchParams.get('state'),'open');
              assert.equal(url.searchParams.get('focus'),'mine');
              assert(!found.has(id));found.set(id,href);
              await size(link,'Open decision');
            }
          }
          await recordRows();
          const next=section.getByRole('link',{name:'Nächste Seite',exact:true});await size(next,'Next page');
          await Promise.all([page.waitForURL(url=>url.searchParams.get('page')==='2'&&url.hash==='#decisions-title'),activate(next,touch)]);
          assert.equal(await rows.count(),2);
          assert((await status.textContent()).includes('Beschlüsse 26–27 von 27'));
          assert.equal(await page.evaluate(()=>document.activeElement.id),'decisions-title');
          await recordRows();
          assert.deepEqual([...found.keys()].sort(),[...fixture.ids].sort());
          const prior=section.getByRole('link',{name:'Vorherige Seite',exact:true});await size(prior,'Previous page');
          await Promise.all([page.waitForURL(url=>url.searchParams.get('page')==='1'),activate(prior,touch)]);
          await Promise.all([page.waitForURL(url=>url.searchParams.get('focus')==='overdue'),activate(overdue,touch)]);
          assert.equal(await overdue.getAttribute('aria-current'),'true');
          assert.equal(await mine.getAttribute('aria-current'),null);
          assert.equal(await search.inputValue(),fixture.query);
          assert.equal(await state.inputValue(),'open');
          // Search for both identical TOP titles; date supplies distinction.
          await search.fill('Bericht');
          await Promise.all([page.waitForURL(url=>url.searchParams.get('q')==='Bericht'),activate(submit,touch)]);
          assert.equal(await rows.count(),2);
          for(const date of ['01.12.2026','02.12.2026']){
            const link=rows.getByRole('link',{name:new RegExp('Bericht Sachstand öffnen Reguläre Beratung · '+date,'i')});
            assert.equal(await link.count(),1,'Contextual link accessible name '+date);
          }
          await search.fill('Unbekannter Suchbegriff');
          await Promise.all([page.waitForURL(url=>url.searchParams.get('q')==='Unbekannter Suchbegriff'),activate(submit,touch)]);
          assert.equal(await rows.count(),0);
          const reset=section.getByRole('link',{name:'Filter zurücksetzen',exact:true});
          await Promise.all([page.waitForURL(url=>!url.search&&url.hash==='#decisions-title'),activate(reset,touch)]);
          assert.equal(await rows.count(),25);
          assert.equal(await page.evaluate(()=>document.activeElement.id),'decisions-title');
          assert.equal(await state.locator('option[value=open]').textContent(),stateLabel);
          console.log('Decision list orientation browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' 28 accessible / 27 filtered, 25+2 exact IDs, same TOP date names, focus/reflow/44px and canonical shortcuts/reset; GET only.');
        }
        assert.equal(writes,0,'Read only; no decision or workflow action');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
