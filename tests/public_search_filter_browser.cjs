/* Real anonymous public search/filter controls; synthetic scoped data. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8808';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/public_search_filter_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-public-search-region');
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
    for(const [width,js,touch,enlarged] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]]){
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        const advanced=page.locator('.bm-public-more-filters'),summary=advanced.locator('summary');
        const kind=page.getByLabel('Dokumentart',{exact:true}),org=page.getByLabel('Körperschaft',{exact:true}),committee=page.getByLabel('Gremium',{exact:true});
        const submit=page.getByRole('button',{name:'Veröffentlichungen suchen',exact:true});
        const search=page.getByLabel('Suchbegriff',{exact:true});
        async function verifyOptions(){
          assert.deepEqual((await committee.locator('option').evaluateAll(nodes=>nodes.map(el=>[el.value,el.textContent.trim()]))).sort(),
            [['','Alle Gremien'],...fixture.cases.map(d=>[d.id,d.label])].sort());
          assert(!(await page.locator('#inhalt').textContent()).includes('Nicht sichtbar auf diesem Host'));
          assert(!(await page.locator('#inhalt').textContent()).includes('Nicht sichtbares Gremium'));
        }
        async function verifyResult(data){
          assert.equal(await page.locator('#public-result-count').textContent(),'1 Treffer · Nur freigegebene Fassungen');
          const links=page.locator('.bm-public-results article h3 a');
          assert.equal(await links.count(),1);
          assert.equal(new URL(await links.first().getAttribute('href'),base).pathname,data.url);
          const chip=page.getByRole('link',{name:'Filter Gremium: '+data.label+' entfernen',exact:true});
          assert.equal(await chip.count(),1);
          assert.equal(await committee.inputValue(),data.id);
          assert.equal(await committee.getAttribute('aria-invalid'),null);
          await size(chip,'Active committee filter chip');
        }
        async function apply(){
          await Promise.all([page.waitForNavigation(),activate(submit,touch)]);
          await page.getByRole('heading',{name:'Veröffentlichte Informationen',exact:true}).waitFor();
          await reflow(page,width,enlarged);
        }
        await open(page,'/');
        await page.locator('#public-upcoming-heading').waitFor();
        await reflow(page,width,enlarged);
        await size(submit,'Search submit');await size(search,'Search input');
        await keyboardFocus(page,search);
        await activate(summary,touch);
        await verifyOptions();
        await reflow(page,width,enlarged);
        await size(committee,'Committee select');await size(org,'Organization select');
        await kind.selectOption('meeting');
        for(const data of fixture.cases){
          await committee.selectOption(data.id);
          await apply();await verifyOptions();await verifyResult(data);
        }
        const chip=page.getByRole('link',{name:'Filter Gremium: '+fixture.cases[3].label+' entfernen',exact:true});
        await Promise.all([page.waitForNavigation(),activate(chip,touch)]);
        assert.equal(await page.locator('#public-result-count').textContent(),'4 Treffer · Nur freigegebene Fassungen');
        assert.equal(await committee.inputValue(),'');
        const invalid='/?art=unbekannt&organisation='+fixture.foreign+'&gremium='+fixture.hidden;
        await open(page,invalid);await reflow(page,width,enlarged);
        assert.equal(await page.locator('#public-result-count').textContent(),'0 Treffer · Nur freigegebene Fassungen');
        for(const [field,id] of [[kind,'public-kind-correction'],[org,'public-organization-correction'],[committee,'public-committee-correction']]){
          assert.equal(await field.getAttribute('aria-invalid'),'true');
          assert((await field.getAttribute('aria-describedby')).split(' ').includes(id));
          assert.equal(await page.locator('#'+id).count(),1);
          assert(await page.locator('#'+id).isVisible());
        }
        assert(!(await page.locator('#inhalt').textContent()).includes('Nicht sichtbares Gremium'));
        assert(!(await page.locator('#inhalt').textContent()).includes('Nicht sichtbar auf diesem Host'));
        await kind.selectOption('meeting');await org.selectOption(fixture.cases[1].org);await committee.selectOption(fixture.cases[1].id);
        await apply();await verifyResult(fixture.cases[1]);
        for(const field of [kind,org,committee])assert.equal(await field.getAttribute('aria-invalid'),null);
        const reset=page.getByRole('link',{name:'Alle Filter zurücksetzen',exact:true});
        await size(reset,'Reset all filters');
        await Promise.all([page.waitForNavigation(),activate(reset,touch)]);
        await page.locator('#public-upcoming-heading').waitFor();
        await search.fill('   ');await apply();
        assert.equal(await search.inputValue(),'');
        await page.locator('#public-upcoming-heading').waitFor();
        assert.equal(await page.locator('.bm-public-active-filters').count(),0);
        assert.equal(writes,0);
        console.log('Public filter clarity: '+width+'px four exact committee selections, chip removal, three independent invalid states, corrected search, whitespace start, no foreign metadata or POST');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
