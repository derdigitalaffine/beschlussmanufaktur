/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8791';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/mail_inbox_orientation_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
        const page=await ctx.newPage();let writes=0;
        page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,fixture.url);
        await page.getByRole('heading',{name:'Posteingang und Rückläufer',exact:true}).waitFor();
        assert((await page.locator('.page-heading').textContent()).includes(data.org));
        assert((await page.locator('.page-heading').textContent()).includes('kein bestätigter Versand- oder Zugangsnachweis'));
        assert(!(await page.locator('main').textContent()).includes('Nicht im Arbeitskontext'));
        await reflow(page,width,enlarged);
        const rows=page.locator('.bm-mail-item');
        if(!data.ids.length){
          assert.equal(await rows.count(),0);
          await page.getByRole('heading',{name:'Keine Eingänge',exact:true}).waitFor();
          assert.equal(await page.locator('.bm-mail-action').count(),0);
          console.log('Mail inbox browser: '+width+'px empty authorized context; no review controls or foreign mail; GET only.');
        }else{
          assert.equal(await rows.count(),20);
          await page.getByText('Eingänge 1–20 von 22',{exact:true}).waitFor();
          assert.deepEqual(await rows.locator('h3').evaluateAll(nodes=>nodes.map(el=>el.id)),data.ids.slice(0,20).map(id=>'mail-heading-'+id));
          const cats=await rows.locator('dd').evaluateAll(nodes=>nodes.filter(el=>el.previousElementSibling.textContent==='Kategorie').map(el=>el.textContent));
          assert.deepEqual(cats.slice(0,5),['Zustellbericht','Nicht zugeordnete Nachricht','Empfangsgrenze überschritten','Nicht zugeordnete Nachricht','Weitere Kategorie: legacy']);
          assert((await rows.nth(2).textContent()).includes('Ohne Betreff'));
          assert((await rows.nth(2).textContent()).includes('Absender nicht erfasst'));
          assert((await rows.nth(2).textContent()).includes('überschreitet die Empfangsgrenze'));
          assert.equal(await rows.nth(2).locator('summary').count(),0);
          assert.equal(await rows.nth(3).locator('.bm-mail-action').count(),0);
          assert.equal(await rows.nth(4).locator('summary').count(),0);
          for(let index=0;index<2;index++){
            const row=rows.nth(index),summary=row.locator('summary'),review=row.getByRole('button',{name:'Als geprüft markieren Gleicher Betreff Eingang '+(index+1),exact:true});
            assert.equal(await review.count(),1);
            const cdp=await ctx.newCDPSession(page);
            const {root}=await cdp.send('DOM.getDocument',{depth:0});
            const {nodeId}=await cdp.send('DOM.querySelector',{nodeId:root.nodeId,selector:'article.bm-mail-item:has(#mail-heading-'+data.ids[index]+') summary'});
            const {nodes}=await cdp.send('Accessibility.getPartialAXTree',{nodeId,fetchRelatives:false});
            const name=nodes[0]?.name?.value,role=nodes[0]?.role?.value;
            assert.equal(role,'DisclosureTriangle');
            assert.equal(name,'Nachrichtenvorschau anzeigen Gleicher Betreff EINGANG '+(index+1),'Actual Chromium AX disclosure name; role '+role+' name '+name);
            await cdp.detach();
            assert.equal(await row.locator('input[name=receipt]').inputValue(),data.ids[index]);
            assert.equal(await row.locator('details').getAttribute('open'),null);
            await size(summary,'Preview disclosure');await size(review,'Review action');
            if(index===0)await keyboardFocus(page,summary);
            await activate(summary,touch);
            assert.equal(await row.locator('details').getAttribute('open'),'');
            assert((await row.locator('details').textContent()).includes('keine vollständige Nachricht'));
            assert.equal(await row.locator('pre').textContent(),index===0?fixture.preview:'Weitere Vorschau');
            await reflow(page,width,enlarged);
            await activate(summary,touch);assert.equal(await row.locator('details').getAttribute('open'),null);
          }
          const next=page.getByRole('link',{name:/Weiter/});
          await size(next,'Pagination next');
          await Promise.all([page.waitForURL(url=>url.searchParams.get('page')==='2'&&url.hash==='#inbox-title'),activate(next,touch)]);
          await page.getByText('Eingänge 21–22 von 22',{exact:true}).waitFor();
          assert.deepEqual(await rows.locator('h3').evaluateAll(nodes=>nodes.map(el=>el.id)),data.ids.slice(20).map(id=>'mail-heading-'+id));
          assert.equal(await page.evaluate(()=>document.activeElement.id),'inbox-title');
          await reflow(page,width,enlarged);
          const previous=page.locator('.bm-task-pagination').getByRole('link',{name:/Zurück/});
          await Promise.all([page.waitForURL(url=>url.searchParams.get('page')==='1'),activate(previous,touch)]);
          await page.getByText('Eingänge 1–20 von 22',{exact:true}).waitFor();
          assert.equal(await rows.count(),20);
          console.log('Mail inbox browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' 22 authorized entries, category/preview names, literal 3900-char line, native pagination/focus; reflow and 44px; GET only.');
        }
        assert.equal(writes,0,'No review action or mail interaction');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
