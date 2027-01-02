/* Real authenticated registry, per-page query counts and synthetic mandate labels. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8811';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/registry_mandate_queries_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('#besetzungen');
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
    for(const [i,[width,js,touch,enlarged]] of [[1280,true,false,false],[320,false,true,true],[1280,true,false,false],[390,true,true,true]].entries()){
      const data=fixture.cases[i];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        async function verify(response){
          assert.equal(response.status(),200);
          assert.equal(response.headers()['x-fixture-mandate-queries'],'1');
          await page.getByRole('heading',{name:'Mandate & Zugehörigkeiten',exact:true}).waitFor();
          const rows=page.locator('#besetzungen .registry-list li');
          assert.equal(await rows.count(),data.rows.length);
          assert.deepEqual((await rows.locator('h3 a').evaluateAll(nodes=>nodes.map(el=>el.getAttribute('href')))).sort(),data.rows.map(x=>x.url).sort());
          assert.equal(await rows.getByText('Vertretung',{exact:true}).count(),data.rows.length-1);
          await reflow(page,width,enlarged);
          for(const d of data.rows){
            const row=rows.filter({has:page.locator('a[href="'+d.url+'"]')});
            const link=row.getByRole('link',{name:d.name+' · '+data.committee+' · Testfunktion · Beginn 01.01.2024',exact:true});
            assert.equal(await link.count(),1);
            assert.equal(await link.textContent(),d.name);
            assert.equal(await row.getByText('Vertretung',{exact:true}).count(),d.badge?1:0);
            assert.deepEqual(await row.locator('time').evaluateAll(nodes=>nodes.map(el=>el.getAttribute('datetime'))),['2024-01-01','2029-12-31']);
          }
          assert(!(await page.locator('#besetzungen').textContent()).includes('Reguläres Mandat '+((i+1)%4)));
          await keyboardFocus(page,rows.first().locator('h3 a'));
          await size(page.getByRole('link',{name:'Mandat / Zugehörigkeit hinzufügen',exact:true}),'Add mandate navigation');
        }
        await verify(await page.goto(base+fixture.url));
        await verify(await page.reload());
        assert.equal(writes,0);
        console.log('Registry mandate queries: '+width+'px '+(data.rows.length-1)+' substitute badges, exactly one mandate SELECT for rendered GET/reload, exact scoped links and dates, focus/reflow, no POST');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
