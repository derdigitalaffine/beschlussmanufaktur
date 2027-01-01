/* Real internal template creation and native form acceptance. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8798';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/default_kind_consistency_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.template-editor-form');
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
        const forms=page.locator('.template-editor-form'),selection=page.locator('#template-kind'),summary=page.locator('.template-kind-choice summary');
        const extra=forms.locator('#id_extra_fachtext'),subject=forms.locator('#id_subject'),markdown=forms.locator('#id_markdown'),reason=forms.locator('#id_reason');
        const save=forms.getByRole('button',{name:'Vorlage speichern',exact:true});
        async function verify(){
          await page.getByRole('heading',{name:'Neue Vorlage',exact:true}).waitFor();
          assert.equal(await forms.locator('input[name=kind]').inputValue(),data.kind);
          assert.equal(await selection.inputValue(),data.kind);
          assert.equal(await selection.locator('option').evaluateAll(nodes=>nodes.filter(el=>el.textContent.trim()==='Beschlussvorlage').length),1);
          assert.equal(await markdown.inputValue(),data.initial);
          assert.equal(await extra.count(),data.configured?1:0);
          if(data.configured)assert(await extra.evaluate(el=>el.required));
          await reflow(page,width,enlarged);
        }
        await open(page,fixture.url);await verify();
        await keyboardFocus(page,summary);await page.keyboard.press('Enter');
        assert.notEqual(await page.locator('.template-kind-choice').getAttribute('open'),null);
        const choose=page.getByRole('button',{name:'Vorlagenart übernehmen',exact:true});
        await size(selection,'Kind select');await size(choose,'Apply kind');
        await Promise.all([page.waitForURL(u=>u.searchParams.get('kind')===data.kind),activate(choose,touch)]);
        await verify();assert.equal(writes,0);
        await open(page,fixture.url+'?kind='+encodeURIComponent('default:Beschlussvorlage'));await verify();
        // Submit from canonical URL so hidden selected kind remains the POST source.
        await open(page,fixture.url);await verify();
        const value='Fiktiver Entwurf '+i+' – Text bleibt erhalten.',title='Fiktiver Betreff '+i;
        await subject.fill(title);await markdown.fill(value);await reason.fill('Fiktive Anlage');
        const publicSummary=page.locator('#public-draft-editor summary');
        await activate(publicSummary,touch);await forms.locator('#id_public_markdown').fill('Gesonderter Entwurf '+i);
        if(data.configured){
          await size(extra,'Required field');
          await activate(save,touch);
          assert.equal(writes,0,'Native required field blocked save');
          assert.equal(await extra.evaluate(el=>document.activeElement===el),true);
          await extra.fill('   ');
          const bad=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===fixture.url),activate(save,touch)]);
          assert.equal(bad[0].status(),200);
          await page.getByRole('heading',{name:'Eingaben prüfen',exact:true}).waitFor();
          assert.equal(await subject.inputValue(),title);assert.equal(await markdown.inputValue(),value);
          assert.equal(await forms.locator('#id_public_markdown').inputValue(),'Gesonderter Entwurf '+i);
          const errorLink=page.locator('.template-editor-errors a[href="#id_extra_fachtext"]');
          assert.equal(await errorLink.count(),1);
          await activate(errorLink,touch);assert.equal(await page.evaluate(()=>document.activeElement.id),'id_extra_fachtext');
          await reflow(page,width,enlarged);
          await extra.fill('Vollständiger Nachweis '+i);
        }
        await size(save,'Save');
        const good=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===fixture.url),activate(save,touch)]);
        assert.equal(good[0].status(),302);
        await page.getByRole('heading',{name:title,exact:true}).waitFor();
        const path=new URL(page.url()).pathname;
        assert.notEqual(path,fixture.url);
        assert.equal((await page.locator('#inhalt-vorlage').innerText()).trim(),value);
        assert((await page.locator('.template-contextline').textContent()).includes('Fassung 1'));
        assert((await page.locator('#versionen').textContent()).includes('Fiktive Anlage'));
        assert.equal(await page.getByRole('link',{name:'Version 1 vergleichen',exact:true}).count(),1);
        if(data.configured)assert((await page.locator('#vorlage-metadaten').textContent()).includes('fachtext: Vollständiger Nachweis '+i));
        else assert(!(await page.locator('#vorlage-metadaten').textContent()).includes('fachtext'));
        await page.reload();await page.getByRole('heading',{name:title,exact:true}).waitFor();
        assert.equal(new URL(page.url()).pathname,path);
        assert((await page.locator('.template-contextline').textContent()).includes('Fassung 1'));
        assert.equal(writes,data.configured?2:1);
        console.log('Default kind browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' configured='+data.configured+' unique correct default/alias, native choices, '+(data.configured?'required native + server rejection, retained texts, corrected ':'')+'CSRF synthetic draft and persisted version 1; reflow and core targets.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
