/* Real signed-in template history and targeted immutable comparison, GET only. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8783';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/template_version_projection_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
async function reflow(page,width,enlarged,selector){
  if(enlarged)await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
  const sizing=await page.evaluate(selector=>{
    const section=document.querySelector(selector);
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth};
  },selector);
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.sectionScroll<=sizing.sectionWidth+1,selector+' overflow at '+width+'px');
  if(enlarged)assert(sizing.rootFont>=32,'Expected 200% root text size');
}
async function size(locator,label){
  const box=await locator.boundingBox();
  assert(box && box.width>=44 && box.height>=44,label+' target '+JSON.stringify(box));
}
async function keyboardFocus(page,target){
  let focused=false;
  for(let i=0;i<100;i++){
    await page.keyboard.press('Tab');
    if(await target.evaluate(node=>document.activeElement===node)){focused=true;break;}
  }
  assert(focused,'Keyboard reaches '+await target.innerText());
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),
    'Visible keyboard focus');
}
async function activate(locator,touch){
  if(touch)await locator.tap();else await locator.click();
}
async function login(browser,credentials,options={}){
  const context=await browser.newContext(options);
  await context.addCookies([{name:credentials.cookieName,value:credentials.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
  return context;
}
async function open(page,path){
  const response=await page.goto(base+path);
  assert.equal(response.status(),200);
  await page.locator('#versionen').waitFor();
}
const normalized=s=>s.replace(/\s+/g,' ').trim();
async function list(page,fixture){
  const section=page.locator('#versionen');
  const links=section.locator('a[id^="template-version-"]');
  assert.equal(await links.count(),24);
  assert.deepEqual(await links.allTextContents(),fixture.archives.slice().reverse().map(x=>'Version '+x.number+' vergleichen'));
  for(const row of fixture.archives){
    const link=section.getByRole('link',{name:'Version '+row.number+' vergleichen',exact:true});
    assert.equal(await link.getAttribute('href'),row.compare);
    const text=normalized(await link.locator('..').textContent());
    assert(text.includes(row.author),'Archive author '+row.number);
    assert(text.includes(row.reason),'Archive reason '+row.number);
    assert(text.includes(normalized(row.date)),'Archive creation date '+row.number+' was '+text);
  }
  const whole=await section.textContent();
  assert(!whole.includes('FIKTIVER ARCHIVINHALT') && !whole.includes('FIKTIVER ÖFFENTLICHER ARCHIVTEXT'));
  for(const row of fixture.archives)assert(!whole.includes(row.digest));
}
(async()=>{
  let browser;
  try{
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(let i=0;i<cases.length;i++){
      const [width,javaScriptEnabled,touch,enlarged]=cases[i],data=fixture.cases[i];
      const ctx=await login(browser,data,{javaScriptEnabled,hasTouch:touch,viewport:{width,height:900}});
      try{
        const page=await ctx.newPage();
        let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,fixture.detail);
        await reflow(page,width,enlarged,'#versionen');
        await list(page,fixture);
        assert((await page.locator('#inhalt-vorlage').textContent()).includes('Fiktiver aktueller Originalwortlaut'));
        const jump=page.getByRole('navigation',{name:'Bereiche dieser Vorlage'}).getByRole('link',{name:'Fassungen',exact:true});
        await size(jump,'Version navigation');
        await keyboardFocus(page,jump);
        await page.keyboard.press('Enter');
        await page.waitForURL(base+fixture.detail+'#versionen');
        const archives=[fixture.archives[0],fixture.archives[11],fixture.archives[23]];
        const row=archives[i];
        const link=page.getByRole('link',{name:'Version '+row.number+' vergleichen',exact:true});
        await size(link,'Version comparison');
        await activate(link,touch);
        await page.getByRole('heading',{name:'Fassungsvergleich',exact:true}).waitFor();
        await reflow(page,width,enlarged,'.bm-diff-workspace');
        const diff=page.locator('pre.bm-document-diff');
        const exact=(await diff.textContent());
        assert(exact.includes('-FIKTIVER ARCHIVINHALT '+row.number+'\n-'+'x'.repeat(99900)+'\n-ENDE ORIGINAL '+row.number+' <tag> &'));
        assert(exact.includes('+Fiktiver aktueller Originalwortlaut\n+Neue Zeile <tag> &'));
        assert.equal(await diff.locator('tag').count(),0);
        const archived=page.locator('details.bm-diff-archive'),summary=archived.locator('summary');
        assert.equal(await archived.evaluate(node=>node.open),false);
        await size(summary,'Full archive disclosure');
        await activate(summary,touch);
        assert.equal(await archived.evaluate(node=>node.open),true);
        assert.equal(await archived.locator('code').textContent(),row.digest);
        const raw=await archived.locator('pre').textContent();
        assert(raw.includes('FIKTIVER ARCHIVINHALT '+row.number) && raw.includes('x'.repeat(99900)) &&
          raw.includes('ENDE ORIGINAL '+row.number+' <tag> &'));
        assert(raw.includes('FIKTIVER ÖFFENTLICHER ARCHIVTEXT '+row.number) && raw.includes('y'.repeat(99900)) &&
          raw.includes('ENDE ÖFFENTLICH '+row.number));
        assert.equal(await archived.locator('pre tag').count(),0);
        await reflow(page,width,enlarged,'.bm-diff-workspace');
        const back=page.getByRole('link',{name:'← Zurück zu Archivfassung '+row.number,exact:true});
        assert.equal(await back.getAttribute('href'),fixture.detail+'#template-version-'+row.number);
        await size(back,'Specific revision return');
        await activate(back,touch);
        await page.waitForURL(base+fixture.detail+'#template-version-'+row.number);
        await page.locator('#versionen').waitFor();
        await list(page,fixture);
        assert.equal(await page.locator(':target').getAttribute('id'),'template-version-'+row.number);
        await open(page,fixture.empty);
        assert.equal(await page.locator('#versionen a[id^="template-version-"]').count(),0);
        assert.equal(writes,0,'History and comparisons are GET only');
        console.log('Template history '+data.role+' '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')+
          ': 24/0 metadata-only revisions, exact names/date/reasons/links, 44px/focus/reflow, complete targeted 200k-character original/public archive and SHA256, exact version return, GET only.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
