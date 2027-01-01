/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8792';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/replica_document_search_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-replica-results');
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
        await page.getByRole('heading',{name:'Bereitgestellte Vorlagen',exact:true}).waitFor();
        const searchForm=page.getByRole('search',{name:'Bereitgestellte Vorlagen durchsuchen',exact:true});
        const field=searchForm.getByRole('searchbox',{name:'Vorlagen durchsuchen',exact:true});
        const submit=searchForm.getByRole('button',{name:'Suchen',exact:true});
        const reset=searchForm.getByRole('link',{name:'Zurücksetzen',exact:true});
        const rows=page.locator('.bm-replica-results article');
        async function verify(expected){
          const expectedRows=expected.map(x=>x.url).sort();
          assert.deepEqual((await rows.locator('a').evaluateAll(nodes=>nodes.map(el=>el.getAttribute('href')))).sort(),expectedRows);
          assert.equal(await rows.count(),expected.length);
          assert.equal(await page.locator('.bm-replica-results a[href="'+data.hidden.url+'"]').count(),0);
          assert(!(await page.locator('.bm-replica-results').textContent()).includes('Fassung 9'));
          assert((await page.locator('.bm-task-section-title').textContent()).includes(expected.length+' zugängliche Vorlage'+(expected.length===1?'':'n')));
          if(!expected.length)await page.getByRole('heading',{name:'Keine passenden Vorlagen',exact:true}).waitFor();
          await reflow(page,width,enlarged);
          for(const d of expected){
            const name='Unterlagen öffnen: '+d.title+(d.number?', '+d.number:'')+', Fassung '+d.version;
            const link=rows.getByRole('link',{name,exact:true});
            assert.equal(await link.count(),1);
            await size(link,'Open protected document');
          }
        }
        async function search(q,expected){
          await field.fill(q);
          await Promise.all([page.waitForURL(url=>url.searchParams.get('q')===q&&url.hash==='#replica-results-title'),activate(submit,touch)]);
          assert.equal(await field.inputValue(),q);
          assert.equal(await page.evaluate(()=>document.activeElement.id),'replica-results-title');
          await verify(expected);
        }
        await verify(data.documents);
        assert.equal(await field.getAttribute('maxlength'),'200');
        await size(field,'Search input');await size(submit,'Search button');await size(reset,'Reset');
        await keyboardFocus(page,field);
        if(data.documents.length){
          const d=data.documents;
          await search('2026/41',d.slice(0,2));await search('Schulweg 2026/41',[d[1]]);
          await search('<Tal> & + %_',[d[2]]);
          await search('Gleicher Titel',d.slice(5));
          await search(fixture.longTitle,[d[4]]);
          // URL requests beyond native input limit use the existing server truncation.
          await open(page,fixture.url+'?q='+fixture.longTitle+'X');
          assert.equal(await field.inputValue(),fixture.longTitle);await verify([d[4]]);
          await search('Nicht bereitgestellte Mustervorlage',[]);
          await Promise.all([page.waitForURL(url=>!url.search&&url.hash==='#replica-results-title'),activate(reset,touch)]);
          await verify(d);
          await search('AZ-9',[d[2]]);
          const link=rows.locator('a');
          await Promise.all([page.waitForURL(url=>url.pathname===d[2].url),activate(link,touch)]);
          await page.getByRole('heading',{name:d[2].title,exact:true}).waitFor();
          assert((await page.locator('.bm-document-content').textContent()).includes('Letzter Originalabsatz.'));
          assert((await page.locator('.page-heading').textContent()).includes('Fassung 2'));
          await Promise.all([page.waitForURL(url=>url.pathname===fixture.url),activate(page.getByRole('link',{name:/Zur Vorlagenübersicht/}).first(),touch)]);
          await verify(d);
          console.log('Protected document search browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' 8 authorized documents; title/number/literal/200 limit, distinct names, native result focus/detail and return, 44px/reflow; GET only.');
        }else{
          await search('2026/41',[]);
          console.log('Protected document search browser: empty context and matching hidden record, zero visible results; GET only.');
        }
        assert.equal(writes,0,'Read only; no proposal or export');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
