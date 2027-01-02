/* Real internal template detail with synthetic tasks, no publication. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8807';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/template_actions_status_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('#pruefung');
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
      const login=async who=>ctx.addCookies([{name:who.cookieName,value:who.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      await login(data.review);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,data.url);
        await page.getByRole('heading',{name:'Fiktiver Gegenstand '+i,exact:true}).waitFor();
        const steps=page.locator('.template-review-steps li');
        assert.equal(await steps.count(),3);
        const forms=page.locator('.template-review-steps form');
        assert.equal(await forms.count(),2);
        for(let n=1;n<=2;n++){
          const form=page.getByRole('form',{name:'Prüfschritt '+n+': Fachprüfung · Prüfgruppe 1',exact:true});
          const field=form.getByRole('textbox',{name:'Prüfvermerk: Fachprüfung · Prüfgruppe 1 · Schritt '+n,exact:true});
          const approval=form.getByRole('button',{name:'Geprüft freigeben: Fachprüfung · Prüfgruppe 1 · Schritt '+n,exact:true});
          const reject=form.getByRole('button',{name:'Mit Begründung zurückgeben: Fachprüfung · Prüfgruppe 1 · Schritt '+n,exact:true});
          assert.equal(await field.count(),1);
          assert.equal(await approval.count(),1);
          assert.equal(await reject.count(),1);
          assert.equal(await form.locator('input[name=expected_version]').getAttribute('value'),'1');
          await reflow(page,width,enlarged);
          if(n===1)await keyboardFocus(page,field);
        }
        const waiting=steps.filter({hasText:'Spätere Prüfung'});
        assert.equal(await waiting.getByText('Wartet auf vorherige Prüfgruppe',{exact:false}).count(),1);
        assert.equal(await waiting.locator('form').count(),0);
        const task=path=>page.locator('form[action="'+path+'"]');
        assert.equal(await task(data.already).count(),0);
        assert.equal(await task(data.other).count(),0);
        assert.equal(await task(data.mine).count(),1);
        const action=task(data.mine).getByRole('button',{name:/Aufgabe als erledigt markieren: Eintrag/});
        assert.equal(await page.locator('#zusammenarbeit time').count(),1);
        assert.equal(await page.getByRole('region',{name:'Interner Freigabestand'}).count(),0);
        await size(action,'Own task completion');
        await keyboardFocus(page,action);
        await Promise.all([page.waitForNavigation(),activate(action,touch)]);
        await page.getByRole('heading',{name:'Fiktiver Gegenstand '+i,exact:true}).waitFor();
        assert.equal(writes,1);
        assert.equal(await task(data.mine).count(),0);
        assert.equal(await page.locator('#zusammenarbeit time').count(),2);
        const dates=await page.locator('#zusammenarbeit time').evaluateAll(nodes=>nodes.map(x=>x.dateTime));
        assert(dates.every(Boolean));
        await reflow(page,width,enlarged);
        await open(page,data.url);
        assert.deepEqual(await page.locator('#zusammenarbeit time').evaluateAll(nodes=>nodes.map(x=>x.dateTime)),dates);
        await login(data.author);
        await open(page,data.url);
        assert.equal(await task(data.other).count(),1);
        assert.equal(await task(data.mine).count(),0);
        assert.equal(await page.locator('#zusammenarbeit time').count(),2);
        const guard=await (await page.request.get(base+'/__fixture__/unchanged/')).json();
        assert.equal(guard.unchanged,true);
        assert.equal(guard.completed,i+1);
        console.log('Template actions: '+width+'px distinct review names, later group waiting, own completion once, persisted dates, author/reader controls, no review/publication changes');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
