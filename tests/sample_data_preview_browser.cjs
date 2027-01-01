/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8796';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/sample_data_preview_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-task-section');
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
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,fixture.url);
        await page.getByRole('heading',{name:'Markierte Beispieldaten',exact:true}).waitFor();
        const card=page.locator('.bm-sample-card');
        const preview=card.getByRole('link',{name:'Entfernungsvoraussetzungen prüfen',exact:true});
        const report=card.locator('#sample-preview-'+data.id);
        const remove=card.locator('details');
        assert.equal(await card.count(),1);
        assert.equal(await report.count(),0);
        assert((await card.textContent()).includes(data.count+' ursprünglich erfasste Stammdatensätze'));
        assert((await card.textContent()).includes('Verwaltungsrolle für die erzeugende Person'));
        assert.equal(await remove.getAttribute('open'),null);
        await reflow(page,width,enlarged);
        await size(preview,'Read-only preview');
        await keyboardFocus(page,preview);
        assert.equal(await preview.getAttribute('href'),fixture.url+'?check='+data.id+'#sample-preview-'+data.id);
        await Promise.all([page.waitForURL(url=>url.searchParams.get('check')===data.id&&url.hash==='#sample-preview-'+data.id),activate(preview,touch)]);
        await report.waitFor();
        assert.equal(await report.getAttribute('role'),'status');
        assert.equal(await report.getAttribute('tabindex'),'-1');
        assert.equal(await page.evaluate(()=>document.activeElement.id),'sample-preview-'+data.id);
        assert((await report.textContent()).includes('Nur eine lesende Momentaufnahme'));
        assert((await report.textContent()).includes('erneut serverseitig geprüft'));
        await reflow(page,width,enlarged);
        if(data.state==='unchanged'){
          assert((await report.textContent()).includes('Vorprüfung: keine Sperre festgestellt.'));
          const summary=remove.locator('summary');
          await size(summary,'Removal warning disclosure');
          assert.equal(await remove.getAttribute('open'),null);
          await activate(summary,touch);
          assert.equal(await remove.getAttribute('open'),'');
          assert((await remove.textContent()).includes('nicht rückgängig zu machen'));
          const action=remove.getByRole('button',{name:'Markierte Beispieldaten vollständig löschen',exact:true});
          assert.equal(await action.count(),1);
          assert.equal(await remove.locator('input[name=bundle]').inputValue(),data.id);
          assert.equal(await remove.locator('input[name=action]').inputValue(),'remove');
          assert.equal(await remove.locator('input[name=csrfmiddlewaretoken]').count(),1);
          // Deliberately never activate the destructive action.
          await activate(summary,touch);
        }else{
          assert((await report.textContent()).includes('Vorprüfung: Entfernung gesperrt.'));
          assert((await report.textContent()).includes(data.state==='changed'?'Beispieldaten wurden verändert oder ergänzt.':'Körperschaft ist nicht mehr als Testdaten markiert.'));
          assert.equal(await remove.count(),0);
          assert.equal(await card.locator('input[name=action][value=remove]').count(),0);
        }
        await page.reload();
        await report.waitFor();
        assert.equal(await card.count(),1);
        assert.equal(writes,0,'No removal or creation POST');
        await open(page,fixture.url+'?check=nicht-vorhanden');
        await page.getByText('Für diese Auswahl ist kein Testpaket vorhanden.',{exact:true}).waitFor();
        assert.equal(await report.count(),0);
        assert.equal(await card.count(),1);
        assert.equal(writes,0);
        console.log('Sample data preview browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' '+data.state+' read-only prerequisite result, focus/status/reflow/44px, invalid selection; no create/delete POST.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
