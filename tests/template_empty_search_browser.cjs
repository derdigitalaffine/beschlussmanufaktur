/* Real authenticated template no-result recovery. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8820';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/template_empty_search_fixture.py'],{stdio:['ignore','pipe','pipe']});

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
    const section=document.querySelector('.template-worklist');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth,overflow:[...section.querySelectorAll("*")].filter(el=>el.getBoundingClientRect().right>section.getBoundingClientRect().right+1 || el.scrollWidth>el.clientWidth+2&&el.clientWidth>0).map(el=>[el.tagName,el.className,el.id,Math.round(el.getBoundingClientRect().right),el.scrollWidth,el.clientWidth]).slice(0,20)};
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
 let browser;let resets=0;
 try {
  const d=await ready();browser=await chromium.launch();
  const url=(list,q,state)=>list+'?'+new URLSearchParams({q,state});
  for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
   const c=d.cases[i];const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
   await ctx.addCookies([{name:c.cookieName,value:c.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
   try{
    const p=await ctx.newPage();let writes=0,external=0;
    p.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
    const result=p.locator('section[aria-labelledby="template-results"]'),empty=result.locator('.ui-empty'),target=result.locator('#template-results');
    const selective=empty.getByRole('link',{name:'Alle Bearbeitungsstände zur Suche anzeigen'});
    const full=empty.getByRole('link',{name:'Alle zugänglichen Vorlagen ansehen'});
    const search=p.locator('#template-search'),status=p.locator('#template-state');
    async function checkScope(count){
     assert.equal(await result.locator('.ui-list .ui-item').count(),count);
     assert.equal(await result.locator('a[href="'+c.hidden+'"]').count(),0);
     assert.equal(await result.locator('a[href="'+c.outside+'"]').count(),0);
     const html=await result.innerHTML();for(const secret of ['AZ-VERBORGEN','AZ-FREMD','Nicht sichtbarer','Fremde Körperschaft'])assert(!html.includes(secret));
     await reflow(p,width,enlarged);
    }
    for(const [n,q] of ['Brücke & Rathaus #2','A+B/2027'].entries()){
     await open(p,url(d.list,q,'draft'));await checkScope(0);
     assert.equal(await search.inputValue(),q);assert.equal(await status.inputValue(),'draft');
     assert.equal(await selective.count(),1);assert.equal(await full.count(),1);
     const loc=new URL(await selective.getAttribute('href'),base);
     assert.equal(loc.searchParams.get('q'),q);assert.equal(loc.searchParams.has('state'),false);assert.equal(loc.hash,'#template-results');
     assert.equal(await full.getAttribute('href'),d.list+'#template-results');
     await size(selective,'Gezielter Statusreset');await size(full,'Vollständiger Reset');
     if(n===0){await keyboardFocus(p,selective);await p.keyboard.press('Enter');}
     else await activate(selective,touch);
     await p.waitForURL(u=>u.searchParams.get('q')===q&&!u.searchParams.has('state')&&u.hash==='#template-results');
     resets++;assert.equal(await search.inputValue(),q);assert.equal(await status.inputValue(),'');
     await checkScope(1);assert.equal(await result.locator('a[href="'+(n===0?c.first:c.second)+'"]').count(),1);
     assert.equal(await target.getAttribute('tabindex'),'-1');
     assert(await target.evaluate(e=>e.matches(':target')),'Exact result anchor');
     await open(p,url(d.list,q,'draft'));await reflow(p,width,enlarged);
     await activate(full,touch);await p.waitForURL(u=>!u.search&&u.hash==='#template-results');
     resets++;assert.equal(await search.inputValue(),'');assert.equal(await status.inputValue(),'');await checkScope(4);
    }
    for(const [q,state] of [['Nicht vorhandenes Suchwort',''],['','draft']]){
     await open(p,url(d.list,q,state));await checkScope(0);assert.equal(await selective.count(),0);assert.equal(await full.count(),1);
    }
    await open(p,url(d.list,'Brücke & Rathaus #2',c.state));await checkScope(1);
    assert.equal(await empty.count(),0);assert.equal(writes,0);assert.equal(external,0);
   }finally{await ctx.close();}
  }
  assert.equal(resets,12);
  assert((await (await fetch(base+'/__fixture__/state/')).json()).unchanged);
  console.log('Template empty search browser: 3 real roles/viewport profiles, 6 preserved special-character searches and 6 full resets, 6 single-filter empty states and 3 matched states, exact anchors, focus/touch/reflow, unauthorized templates absent, records unchanged.');
 }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs) console.error(logs.slice(-3000));process.exitCode=1;});
