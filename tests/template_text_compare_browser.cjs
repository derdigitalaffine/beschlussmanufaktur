/* Real template text comparison native acceptance. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8804';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/template_text_compare_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-diff-workspace');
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
        const page=await ctx.newPage();let writes=0,external=0;
        page.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
        const workspace=page.locator('.bm-diff-workspace'),publicSection=workspace.locator('section[aria-labelledby=public-text-diff-heading]');
        const publicDiff=publicSection.locator('pre'),internalDiff=workspace.locator(':scope > pre.bm-document-diff');
        const arc=workspace.locator('.bm-diff-archive'),summary=arc.locator('summary');
        for(const d of data.documents){
          await open(page,d.url);
          await page.getByRole('heading',{name:'Fassungsvergleich',exact:true}).waitFor();
          await workspace.getByRole('heading',{name:'Vorlagentext im Vergleich',exact:true}).waitFor();
          await publicSection.getByRole('heading',{name:'Gesonderte öffentliche Textfassung',exact:true}).waitFor();
          assert((await publicSection.textContent()).includes('Das zeigt keinen tatsächlichen Veröffentlichungsstand an.'));
          assert((await workspace.textContent()).includes('Betreff und Aktenzeichen sind unverändert.'));
          assert((await workspace.locator('.bm-return-version').textContent()).includes('Version 1 → 2'));
          const back=page.getByRole('link',{name:'← Zurück zu Archivfassung 1',exact:true});
          assert.equal(await back.getAttribute('href'),d.return+'#template-version-1');
          await reflow(page,width,enlarged);await size(back,'Return to archive');
          if(d.key==='public-change'){
            assert.equal(await internalDiff.count(),0);
            await workspace.getByText('Keine Unterschiede in den Textzeilen der Vorlage.',{exact:true}).waitFor();
            await publicSection.getByText('Hinzugefügte Zeilen: 3 · Entfernte Zeilen: 1',{exact:true}).waitFor();
            assert.equal(await publicDiff.textContent(),'--- Fassung 1\n+++ Fassung 2\n@@ -1 +1,3 @@\n---- Alter Entwurf\n++++ Neuer Entwurf\n+<Anlage>\n+'+fixture.long);
            assert.equal(await publicDiff.getAttribute('aria-label'),'Gesonderte öffentliche Textfassung – Zeilenvergleich: Entfernte Zeilen beginnen mit Minus, hinzugefügte mit Plus');
            assert.equal(await publicDiff.locator('anlage').count(),0);
            assert(!(await publicSection.textContent()).includes('Interne Notiz'));
            await keyboardFocus(page,publicDiff);
            const scroll=await publicDiff.evaluate(el=>({width:el.clientWidth,scrollWidth:el.scrollWidth,height:el.clientHeight,scrollHeight:el.scrollHeight}));
            // Long diff may wrap or scroll locally; no page-level horizontal overflow.
            if(scroll.scrollHeight>scroll.height){
              await page.keyboard.press('ArrowDown');
              await page.keyboard.press('PageDown');
              try {await page.waitForFunction(el=>el.scrollTop>0,await publicDiff.elementHandle(),{timeout:3000});}
              catch {throw new Error('Keyboard diff scroll failed '+JSON.stringify(await publicDiff.evaluate(el=>({focused:document.activeElement===el,top:el.scrollTop,height:el.clientHeight,scrollHeight:el.scrollHeight,overflowY:getComputedStyle(el).overflowY,pageY:window.scrollY}))));}
              assert(await publicDiff.evaluate(el=>el.scrollTop>0),'Keyboard scrolls long diff locally');
            }
          }else if(d.key==='internal-change'){
            assert.equal(await publicDiff.count(),0);
            await publicSection.getByText('Die gesonderten öffentlichen Texte sind unverändert.',{exact:true}).waitFor();
            assert.equal(await internalDiff.textContent(),'--- Fassung 1\n+++ Fassung 2\n@@ -1 +1 @@\n-Alt intern\n+Neu intern');
            assert.equal(await internalDiff.getAttribute('aria-label'),'Interner Vorlagentext – Zeilenvergleich: Entfernte Zeilen beginnen mit Minus, hinzugefügte mit Plus');
            assert(!(await publicSection.textContent()).includes('Neu intern'));
          }else if(d.key==='added'||d.key==='removed'){
            const expected=d.key==='added'?'Hinzugefügte Zeilen: 1 · Entfernte Zeilen: 0':'Hinzugefügte Zeilen: 0 · Entfernte Zeilen: 1';
            await publicSection.getByText(expected,{exact:true}).waitFor();
            assert.equal(await publicDiff.textContent(),d.key==='added'?'--- Fassung 1\n+++ Fassung 2\n@@ -0,0 +1 @@\n+Neu':'--- Fassung 1\n+++ Fassung 2\n@@ -1 +0,0 @@\n-Alt');
          }else{
            assert.equal(await publicDiff.count(),0);
            const expected=d.key==='empty'?'Beide gespeicherten Textfelder sind leer.':d.key==='line-ending'?'Keine Unterschiede in den sichtbaren Textzeilen, aber die gespeicherten Texte unterscheiden sich bei Zeilenumbrüchen oder Zeilenenden.':'Für diese Archivfassung ist kein öffentlicher Textwert erfasst. Ein Vergleich ist nicht möglich.';
            await publicSection.getByText(expected,{exact:true}).waitFor();
          }
          assert.equal(await arc.getAttribute('open'),null);
          await size(summary,'Archive disclosure');
          await activate(summary,touch);
          assert.notEqual(await arc.getAttribute('open'),null);
          assert.equal((await arc.locator('code').textContent()).trim(),d.digest);
          await reflow(page,width,enlarged);
          await activate(summary,touch);
          assert.equal(await arc.getAttribute('open'),null);
          if(d.key==='public-change'){
            await Promise.all([page.waitForURL(u=>u.pathname===d.return&&u.hash==='#template-version-1'),activate(back,touch)]);
            await page.getByRole('heading',{name:d.title,exact:true}).waitFor();
            const link=page.getByRole('link',{name:'Version 1 vergleichen',exact:true});assert.equal(await page.evaluate(()=>document.activeElement.id),'template-version-1');
            assert.equal(await link.getAttribute('href'),d.url);
            await Promise.all([page.waitForURL(u=>u.pathname===d.url),activate(link,touch)]);
            await page.getByRole('heading',{name:'Fassungsvergleich',exact:true}).waitFor();
            assert.equal(await arc.getAttribute('open'),null);
          }
        }
        assert.equal(writes,0);assert.equal(external,0);
        console.log('Template text comparison browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' eight exact cases, independent internal/public diff, missing/null/empty/add/remove/line-ending, literal long text, focus/local scroll, 44px archive/back, native digest/return; unchanged template/archive/public/audit; GET only.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
