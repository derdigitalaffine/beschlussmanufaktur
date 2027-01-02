/* Real synthetic decision action WSGI, including two-tab version conflict. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8817';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/decision_action_fixture.py'],{stdio:['ignore','pipe','pipe']});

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
  assert.equal(res.status(),200,"Expected permitted detail GET");
}
async function reflow(page,width,enlarged){
  if(enlarged)await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
  const sizing=await page.evaluate(()=>{
    const section=document.querySelector('.decision-detail');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth,
      overflow:[...section.querySelectorAll('*')].filter(el=>el.getBoundingClientRect().right>section.getBoundingClientRect().right+1 || el.scrollWidth>el.clientWidth+2&&el.clientWidth>0).map(el=>[el.tagName,el.className,el.id,Math.round(el.getBoundingClientRect().right),el.scrollWidth,el.clientWidth]).slice(0,20)};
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
 try {
  const fixture=await ready();browser=await chromium.launch();
  async function stored(id){const r=await fetch(base+'/__fixture__/state/');return (await r.json()).rows.find(x=>x.id===id);}
  for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
   const d=fixture.cases[i];const opts={javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}};
   async function context(data){const ctx=await browser.newContext(opts);await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);return ctx;}
   const manager=await context(d),reader=await context(d.viewer),staff=await context(d.staff);
   try {
    const page=await manager.newPage(),read=await reader.newPage(),assigned=await staff.newPage();
    for(const row of d.urls.slice(1)){
     const before=await stored(row.id);await open(page,row.url);
     assert.equal(await page.locator('button[name=action]').count(),0);
     assert.match(await page.locator('.decision-readonly').innerText(),/hier derzeit nur lesbar/);
     assert.equal(await page.locator('.decision-wording').innerText(),'Fiktiver Beschluss');
     await reflow(page,width,enlarged);assert.deepEqual(await stored(row.id),before);
    }
    const row=d.urls[0],before=await stored(row.id);await open(read,row.url);
    assert.equal(await read.locator('button[name=action]').count(),0);assert.equal(await read.locator('.decision-wording').innerText(),'Fiktiver Beschluss');
    await reflow(read,width,enlarged);
    await open(page,row.url);await reflow(page,width,enlarged);
    const disclosure=page.getByText('Zuständigkeit und Frist bearbeiten',{exact:true});
    await keyboardFocus(page,disclosure);await page.keyboard.press('Enter');assert(await disclosure.evaluate(e=>e.parentElement.open));
    const select=page.locator('#decision-responsible'),submit=page.locator('button[value=assign]');
    assert.equal(await select.inputValue(),'unavailable');
    const optsText=await select.locator('option').allTextContents();
    assert.equal(optsText.length,4);assert.equal(optsText.filter(t=>t.includes(d.staffEmail)).length,1);
    assert(optsText.some(t=>t.includes(d.oldEmail)&&t.includes('nicht mehr zuweisbar')));
    assert.equal(await select.getAttribute('aria-describedby'),'decision-assignment-impact');
    assert.match(await page.locator('#decision-assignment-impact').innerText(),/reinen Friständerung/);
    async function save(button,status){const result=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===row.url);
     const nav=page.waitForNavigation();await activate(button,touch);assert.equal((await result).status(),status);await nav;}
    await size(submit,'Zuständigkeit speichern');
    await save(submit,200);assert.match(await page.getByRole('alert').innerText(),/Bitte wählen Sie ausdrücklich/);
    assert.deepEqual(await stored(row.id),before);
    await activate(page.getByText('Zuständigkeit und Frist bearbeiten',{exact:true}),touch);
    await select.selectOption({label:d.staffEmail});await page.locator('#decision-due').fill('2027-01-15');
    await save(submit,302);const after=await stored(row.id);
    assert.equal(after.status,'open');assert.equal(after.version,before.version+1);assert.equal(after.responsible,d.staffId);assert.equal(after.due,'2027-01-15');assert.equal(after.updates.length,1);
    await open(assigned,row.url);assert.equal(await assigned.locator('button[value=assign]').count(),0);
    assert.equal(await assigned.locator('button[value=progress]').count(),1);await reflow(assigned,width,enlarged);
    const other=await manager.newPage();await open(other,row.url);await open(page,row.url);
    await other.locator('#decision-progress').fill('Aktueller synthetischer Sachstand');
    const otherPost=other.waitForResponse(r=>r.request().method()==='POST');const otherNav=other.waitForNavigation();
    await activate(other.locator('button[value=progress]'),touch);assert.equal((await otherPost).status(),302);await otherNav;
    const latest=await stored(row.id);assert.equal(latest.version,after.version+1);
    await page.locator('#decision-progress').fill('Noch nicht gespeicherter älterer Sachstand');await save(page.locator('button[value=progress]'),200);
    assert.match(await page.getByRole('alert').innerText(),/Sachstand wurde geändert/);
    assert.equal(await page.locator('#decision-progress').inputValue(),'Noch nicht gespeicherter älterer Sachstand');
    assert.match(await page.locator('.decision-progress-text').first().innerText(),/Aktueller synthetischer Sachstand/);
    assert.equal(await page.locator('input[name=version]').first().inputValue(),String(latest.version));
    assert.deepEqual(await stored(row.id),latest);
    await reflow(page,width,enlarged);
   } finally {await manager.close();await reader.close();await staff.close();}
  }
  console.log('Decision action browser: 3 viewport cases; 6 read-only leaders, 3 reader and 3 assignee pages, 3 rejected historic assignments, 3 explicit saves, 3 current progress writes and 3 rejected stale writes, persisted latest state; WSGI focus/reflow and assignment warning passed.');
 } finally {if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs) console.error(logs.slice(-3000));process.exitCode=1;});
