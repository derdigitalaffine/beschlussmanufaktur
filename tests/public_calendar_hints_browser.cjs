/* Real anonymous calendar filter correction and navigation. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8819';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/public_calendar_hints_fixture.py'],{stdio:['ignore','pipe','pipe']});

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
    const section=document.querySelector('.bm-public-search-region');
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
 let browser;let combinations=0;
 try {
  const d=await ready();browser=await chromium.launch();
  const url=(month,org)=>'/kalender/?'+new URLSearchParams({monat:month,...(org?{organisation:org}:{})});
  for(const [width,js,touch,enlarged] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]]){
   const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
   try{
    const p=await ctx.newPage();let writes=0,external=0;
    p.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
    const resultIds=()=>p.locator('.bm-public-upcoming-list h3 a').evaluateAll(nodes=>nodes.map(el=>el.id.replace('public-calendar-link-','')));
    const hint=p.locator('.bm-public-empty');
    async function validate(expected,ids){
     assert.deepEqual(await resultIds(),ids);
     if(expected){assert.equal(await hint.count(),1);assert.equal((await hint.innerText()).trim(),expected);}
     else assert.equal(await hint.count(),0);
     await reflow(p,width,enlarged);
     const select=p.locator('#calendar-organisation');
     const options=await select.locator('option').evaluateAll(elements=>elements.map(el=>el.value));
     assert.deepEqual(options,['',d.a,d.b]);
     const body=await p.locator('body').innerText();assert(!body.includes('Fremde Testgemeinde')&&!body.includes('Fremde Testsitzung')&&!body.includes('Altdatum ohne Zone')&&!body.includes('Zurückgezogener Testtermin'));
     for(const id of [d.foreignRecord,d.legacy,d.removed])assert.equal(await p.locator('#public-calendar-link-'+id).count(),0);
    }
    const invalid='Der gewählte Monat ist ungültig.',unavailable='Die Körperschaft ist hier nicht verfügbar.',correction='Bitte wählen Sie neu.';
    const cases=[[d.month,d.a,null,[d.one]],['2026-13',d.a,invalid+' '+correction,[]],[d.month,d.foreign,unavailable+' '+correction,[]],['2026-13',d.foreign,invalid+' '+unavailable+' '+correction,[]]];
    for(const [month,org,message,ids] of cases){
     await open(p,url(month,org));await validate(message,ids);combinations++;
     const select=p.locator('#calendar-organisation');
     assert.equal(await select.inputValue(),org===d.foreign?'':d.a);
     assert.equal(await p.locator('input[name=monat]').inputValue(),d.month);
    }
    const select=p.locator('#calendar-organisation'),submit=p.getByRole('button',{name:'Auswahl anzeigen'});
    await keyboardFocus(p,select);await size(select,'Körperschaft');await size(submit,'Auswahl anzeigen');
    await select.selectOption(d.b);const nav=p.waitForNavigation();await activate(submit,touch);await nav;
    assert.equal(new URL(p.url()).searchParams.get('monat'),d.month);assert.equal(new URL(p.url()).searchParams.get('organisation'),d.b);
    await validate(null,[d.two]);
    await select.selectOption(d.a);const nav2=p.waitForNavigation();await activate(submit,touch);await nav2;
    await validate(null,[d.one]);const next=p.getByRole('link',{name:'Nächster Monat'});await size(next,'Nächster Monat');
    await activate(next,touch);await p.waitForURL(u=>u.searchParams.get('monat')===d.next);
    assert.equal(new URL(p.url()).searchParams.get('organisation'),d.a);await validate(null,[d.nextRecord]);
    const previous=p.getByRole('link',{name:'Vorheriger Monat'});
    await activate(previous,touch);await p.waitForURL(u=>u.searchParams.get('monat')===d.month);await validate(null,[d.one]);
    await open(p,url(d.previous,d.a));await validate('Für diesen Monat und diese Auswahl sind keine Sitzungstermine veröffentlicht.',[]);
    assert.equal(writes,0);assert.equal(external,0);
   }finally{await ctx.close();}
  }
  assert.equal(combinations,12);
  assert((await (await fetch(base+'/__fixture__/state/')).json()).unchanged);
  console.log('Public calendar hints browser: 12 actual filter combinations, 6 native correction form GETs and 6 month navigation GETs, 3 empty months; both hints together, exact selected scope, no foreign/withdrawn/legacy records, keyboard/touch/reflow and records unchanged.');
 }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs) console.error(logs.slice(-3000));process.exitCode=1;});
