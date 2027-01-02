/* Real synthetic meeting agenda minute presentation and navigation. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8818';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/agenda_minutes_fixture.py'],{stdio:['ignore','pipe','pipe']});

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
    const section=document.querySelector('.meeting-detail');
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
 let browser;let visits=0;
 try {
  const fixture=await ready();browser=await chromium.launch();
  for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
   const d=fixture.cases[i];const opts={javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}};
   async function context(data){const ctx=await browser.newContext(opts);await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);return ctx;}
   const manager=await context(d),member=await context(d.member);
   try {
    const page=await manager.newPage(),read=await member.newPage();
    async function run(p,meeting,visible,checkKeyboard){
     await open(p,meeting.url);await reflow(p,width,enlarged);visits++;
     assert.equal(await p.locator('.agenda-reading-row').count(),4);
     for(const [n,row] of meeting.rows.entries()){
      const link=p.locator('#agenda-top-'+row.id);
      const li=link.locator('xpath=ancestor::li');
      const marker=li.getByText(/^Geplant:/);
      assert.equal(await marker.count(),visible&&row.value!==null?1:0,'List duration boundary');
      assert.equal((await link.textContent()).trim(),row.label+' · '+row.title);
      if(visible&&row.value!==null)assert.equal((await marker.innerText()).trim(),'Geplant: '+row.value+' Min.');
      await size(link,'TOP link');
      if(checkKeyboard&&n===0){await keyboardFocus(p,link);await p.keyboard.press('Enter');await p.waitForURL(base+row.url);}
      else{await activate(link,touch);await p.waitForURL(base+row.url);}
      visits++;assert.equal(await p.locator('h1').innerText(),row.title);await reflow(p,width,enlarged);
      const reader=p.locator('.agenda-reader .ui-hero').getByText(/^Geplant:/);
      assert.equal(await reader.count(),visible&&row.value!==null?1:0,'Reader duration boundary');
      if(visible&&row.value!==null)assert.equal((await reader.innerText()).trim(),'Geplant: '+row.value+' Min.');
      const back=p.locator('a[href="'+meeting.url+'#agenda-top-'+row.id+'"]');
      await size(back,'return link');await activate(back,touch);
      await p.waitForURL(base+meeting.url+'#agenda-top-'+row.id);
      assert.equal(await link.count(),1);await reflow(p,width,enlarged);
     }
    }
    await run(page,d.pages[0],true,true);
    await run(page,d.pages[1],false,false);
    await run(read,d.pages[1],false,true);
   } finally {await manager.close();await member.close();}
  }
  assert.equal(visits,45);
  const state=await fetch(base+'/__fixture__/state/');assert((await state.json()).unchanged,'Persisted meetings, items and invitations unchanged');
  console.log('Agenda minutes browser: 3 viewport profiles, 9 meeting lists, 36 actual TOP reader visits/return anchors, 0/None/5/120 and independent ÖS/NÖS labels, appointed member invited/manager invited hidden, persisted records unchanged; actual touch/focus/reflow.');
 } finally {if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs) console.error(logs.slice(-3000));process.exitCode=1;});
