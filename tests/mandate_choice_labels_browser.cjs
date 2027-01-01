/* Real internal mandate native selection. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8799';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/mandate_choice_labels_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false],[1280,false,false,false]].entries()){
      const data=fixture.cases[i];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST'&&new URL(req.url()).pathname===fixture.url)writes++;});
        await open(page,fixture.url);
        await page.getByRole('heading',{name:'Mandat / Fraktionszugehörigkeit',exact:true}).waitFor();
        const form=page.locator('.bm-task-main form');
        const choices=form.locator('#id_substitutes_for');
        const save=form.getByRole('button',{name:'Stammdaten speichern',exact:true});
        async function verify(){
          const actual=await choices.locator('option').evaluateAll(nodes=>nodes.map(el=>({id:el.value,label:el.textContent.trim()})));
          assert.equal(actual.length,data.choices.length+1);
          assert.equal(actual[0].id,'');
          assert.deepEqual(actual.slice(1),data.choices.map(d=>({id:d.id,label:d.label})));
          for(const d of data.excluded)assert(!actual.some(o=>o.id===d.id));
          for(const other of fixture.cases.filter((_,index)=>index!==i)){
            for(const d of other.choices)assert(!actual.some(o=>o.id===d.id));
          }
          await reflow(page,width,enlarged);await size(choices,'Mandate selector');
        }
        await verify();assert.equal(await choices.inputValue(),'');
        await keyboardFocus(page,choices);
        if(data.chosen){
          await choices.selectOption({label:data.chosen.label});
          assert.equal(await choices.inputValue(),data.chosen.id);
          await form.locator('#id_committee').selectOption(data.committee);
          await form.locator('#id_term').selectOption(data.term);
          await form.locator('#id_function').selectOption(data.function);
          await form.locator('#id_person').selectOption(data.person);
          await form.locator('#id_starts_on').fill('2025-01-01');
          await form.locator('#id_ends_on').fill('2029-12-31');
          await form.locator('#id_reason').fill('Synthetische Zuordnung');
          await form.locator('#id_voting').check();
          await size(save,'Save');
          const response=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===fixture.url),activate(save,touch)]);
          assert.equal(response[0].status(),302);
          await page.getByRole('heading',{name:'Mandate & Zugehörigkeiten',exact:true}).waitFor();
          assert.equal(new URL(page.url()).pathname,fixture.registry);
          const created=page.locator('#besetzungen').getByRole('link',{name:new RegExp('^'+data.name+' ·')});
          assert.equal(await created.count(),1);
          const edit=await created.getAttribute('href');
          await open(page,edit);await verify();
          assert.equal(await choices.inputValue(),data.chosen.id);
          assert.equal(await form.locator('#id_person').inputValue(),data.person);
          assert.equal(await form.locator('#id_expected_version').inputValue(),'1');
          await page.reload();await verify();assert.equal(await choices.inputValue(),data.chosen.id);
          assert.equal(writes,1);
        }else assert.equal(writes,0);
        console.log('Mandate choice browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' '+data.choices.length+' exact regular mandate options, same-name/date/archive labels, no foreign or existing substitute, 44px focus/reflow'+(data.chosen?', synthetic CSRF selection saved and exact UUID on edit/reload':'')+'.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
