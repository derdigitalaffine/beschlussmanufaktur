/* Real authenticated meeting pagination, synthetic GET only. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8810';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/meeting_list_pagination_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.meeting-worklist');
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
    for(const [width,js,touch,enlarged] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]]){
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:fixture.cookieName,value:fixture.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        const query='Bürger & Rat';
        await open(page,fixture.url);
        await page.getByRole('heading',{name:'Sitzungskalender',exact:true}).waitFor();
        const search=page.getByRole('search',{name:'Sitzungen suchen und filtern'});
        const input=search.getByRole('searchbox',{name:'Sitzung, Gremium oder Ort'});
        const status=search.getByRole('combobox',{name:'Bearbeitungsstand'});
        const submit=search.getByRole('button',{name:'Ergebnisse anzeigen'});
        const rows=page.locator('section[aria-labelledby=meetings-title] .ui-list li');
        const heading=page.locator('#meetings-title');
        const count=page.locator('section[aria-labelledby=meetings-title] p[aria-live]');
        const next=page.locator('.meeting-pagination a[rel=next]'),previous=page.locator('.meeting-pagination a[rel=prev]');
        async function verify(n){
          const expected=fixture.expected.slice((n-1)*25,n*25);
          assert.equal(await rows.count(),expected.length);
          const links=await rows.locator('h3 a').evaluateAll(nodes=>nodes.map(el=>el.getAttribute('href')));
          assert.deepEqual(links.map(h=>new URL(h,base).pathname),expected.map(x=>x.url));
          for(const [i,d] of expected.entries())assert((await rows.nth(i).locator('h3').textContent()).includes(d.title));
          for(const href of links){
            const u=new URL(href,base);
            assert.equal(u.searchParams.get('q'),query);
            assert.equal(u.searchParams.get('state'),'finished');
            assert.equal(u.searchParams.get('from_list'),'1');
            assert.equal(u.searchParams.get('page'),n>1?String(n):null);
          }
          assert.equal(await count.textContent(),'Termine '+((n-1)*25+1)+'–'+((n-1)*25+expected.length)+' von 57 · Filter aktiv');
          assert.equal(await page.locator('.meeting-pagination .ui-small').textContent(),'Seite '+n+' von 3');
          assert.equal(await page.locator('.ui-summary .ui-metric').first().locator('strong').textContent(),'58');
          assert.equal(new URL(await page.locator('#upcoming-heading a').getAttribute('href'),base).pathname,fixture.upcoming);
          assert(!(await page.locator('.meeting-worklist').textContent()).includes('Fremdtermin'));
          assert(!(await page.locator('.meeting-worklist').textContent()).includes('noch nicht freigegebene Vorbereitung'));
          assert.equal(await page.getByRole('link',{name:'Neue Sitzung planen'}).count(),0);
          await reflow(page,width,enlarged);
          if(n<3)await size(next,'Next page');
          if(n>1)await size(previous,'Previous page');
        }
        async function go(action){
          await Promise.all([page.waitForNavigation(),activate(action,touch)]);
          assert.equal(await page.evaluate(()=>document.activeElement.id),'meetings-title');
          await reflow(page,width,enlarged);
          assert(await heading.evaluate(node=>getComputedStyle(node).outlineStyle!=='none'));
        }
        await reflow(page,width,enlarged);
        await size(input,'Search');await size(submit,'Apply');await size(status,'Status filter');
        await keyboardFocus(page,input);
        await input.fill(query);await status.selectOption('finished');await go(submit);await verify(1);
        await go(next);await verify(2);
        const first=rows.first().locator('h3 a');
        await Promise.all([page.waitForNavigation(),activate(first,touch)]);
        await page.getByRole('heading',{name:fixture.expected[25].title,exact:true}).waitFor();
        const back=page.getByRole('link',{name:/Zur gefilterten Sitzungsliste/});
        const backUrl=new URL(await back.getAttribute('href'),base);
        assert.equal(backUrl.searchParams.get('page'),'2');
        assert.equal(backUrl.searchParams.get('q'),query);
        assert.equal(backUrl.searchParams.get('state'),'finished');
        assert.equal(backUrl.hash,'#meetings-title');
        await go(back);await verify(2);
        await go(next);await verify(3);
        assert.equal(await next.count(),0);
        await go(previous);await verify(2);
        for(const [value,n] of [['0',1],['abc',1],['999999',3]]){
          await open(page,fixture.url+'?'+new URLSearchParams({q:query,state:'finished',page:value}).toString());
          await verify(n);
        }
        await input.fill('Nicht vorhanden');await go(submit);
        assert.equal(await rows.count(),0);
        assert.equal(await count.textContent(),'0 Termine angezeigt · Filter aktiv');
        assert.equal(await page.locator('.meeting-pagination').count(),0);
        const reset=page.getByRole('link',{name:'Alle zugänglichen Sitzungen anzeigen',exact:true});
        await size(reset,'Empty reset');await go(reset);
        assert.equal(await input.inputValue(),'');
        assert.equal(await status.inputValue(),'');
        assert.equal(await rows.count(),25);
        assert.equal(writes,0);
        console.log('Meeting pagination: '+width+'px 57 exact ordered rows at 25/25/7, detail-return page 2, stale/invalid page handling, scope/focus and GET-only');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
