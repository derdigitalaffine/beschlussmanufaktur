/* Real protected-role WSGI/browser reading and native registry list. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8797';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/external_records_orientation_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-external-records');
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
    for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false],[1280,true,false,false]].entries()){
      const data=fixture.cases[i];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,fixture.url);
        await page.getByRole('heading',{name:'Bereitgestellte Unterlagen',exact:true}).waitFor();
        await page.getByRole('heading',{name:'Unterlagen im Überblick ('+data.visible.length+')',exact:true}).waitFor();
        const section=page.locator('.bm-external-records'),rows=section.locator('article');
        assert.equal(await rows.count(),data.visible.length);
        const html=await section.innerHTML();
        for(const other of fixture.cases.filter((_,index)=>index!==i)){
          for(const d of other.visible)assert(!html.includes(d.url),'Foreign organization link');
        }
        for(const hidden of data.hidden){assert(!html.includes(hidden.url));assert(!html.includes(hidden.name));}
        assert.deepEqual(await rows.locator('a').evaluateAll(nodes=>nodes.map(el=>el.getAttribute('href'))),data.visible.filter(d=>d.edit).map(d=>d.url));
        await reflow(page,width,enlarged);
        for(const [index,d] of data.visible.entries()){
          const row=rows.nth(index),n=index+1;
          await row.getByRole('heading',{name:d.name,exact:true}).waitFor();
          assert.equal((await row.locator('.bm-external-record-meta').textContent()).trim(),'Eintrag '+n+' · '+d.kind+' · Fassung '+d.version);
          if(d.edit){
            const action=row.getByRole('link',{name:'Änderung zu Eintrag '+n+' vorschlagen: '+d.name+' →',exact:true});
            assert.equal(await action.getAttribute('href'),d.url);await size(action,'Proposal link');
          }else{
            await row.getByText('Nur lesen · kein Vorschlagsrecht in diesem Arbeitskontext',{exact:true}).waitFor();
            assert.equal(await row.locator('a').count(),0);
          }
          if(d.body){
            const details=row.locator('details'),summary=details.locator('summary');
            assert.equal((await summary.textContent()).trim(),'Beschreibung zu Eintrag '+n+' lesen');
            assert.equal(await details.getAttribute('open'),null);
            await size(summary,'Description disclosure');
            if(index===0){await keyboardFocus(page,summary);await page.keyboard.press('Enter');}
            else await activate(summary,touch);
            assert.notEqual(await details.getAttribute('open'),null);
            assert.equal(await details.locator('div').innerText(),d.body);
            assert.equal(await details.locator('div beispiel').count(),0);
            await reflow(page,width,enlarged);
            if(index===0)await page.keyboard.press('Enter');else await activate(summary,touch);
            assert.equal(await details.getAttribute('open'),null);
          }else{
            await row.getByText('Keine Beschreibung hinterlegt.',{exact:true}).waitFor();
            assert.equal(await row.locator('details').count(),0);
          }
        }
        if(!data.visible.length)await page.getByRole('heading',{name:'Derzeit keine freigegebenen Unterlagen',exact:true}).waitFor();
        await page.reload();await page.getByRole('heading',{name:'Unterlagen im Überblick ('+data.visible.length+')',exact:true}).waitFor();
        assert.equal(await section.locator('details[open]').count(),0);
        assert.equal(writes,0,'GET only');
        console.log('Protected registry list browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' '+data.visible.length+' authorized rows, exact kind/version/action links, full native descriptions, keyboard/touch 44px/reflow, reset on reload; GET only.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
