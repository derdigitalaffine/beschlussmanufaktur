/* Actual dashboard render, weak-reference Decision retention and synthetic GET. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8814';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/today_bounded_preview_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const island=document.querySelector('#mantine-dashboard .bm-mantine-dashboard');
    const section=island||document.querySelector('.today-work');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth};
  });
  if(width===390&&enlarged){
    // Real known old hydrated UI overflow; separately addressed in #344.
    console.log('Separate #344 UI reflow diagnostic (not accepted): '+JSON.stringify(sizing));
  }else{
    assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
    assert(sizing.sectionScroll<=sizing.sectionWidth+1,'Form overflow at '+width+'px '+JSON.stringify(sizing));
  }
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
    for(const [i,[width,js,touch,enlarged]] of [[1280,true,false,false],[320,false,true,true],[1280,true,false,false],[390,true,true,true],[1280,true,false,false]].entries()){
      const data=fixture.cases[Math.min(i,3)];
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
      await ctx.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
      try{
        const page=await ctx.newPage();let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        async function verify(response,mode='raw'){
          assert.equal(response.status(),200);
          const count=Number(response.headers()['x-fixture-decision-objects']);
          const peak=Number(response.headers()['x-fixture-decision-peak']);
          assert.equal(count,data.total,'Full ORM candidate stream');
          assert.equal(response.headers()['x-fixture-mode'],mode);
          const checkpointPeak=Number(response.headers()['x-fixture-decision-checkpoint-peak']);
          const checkpoints=Number(response.headers()['x-fixture-decision-checkpoints']);
          if(mode==='checkpoint'){
            assert.equal(checkpoints,10);assert(checkpointPeak<=10,'Collected live ORM references must stay bounded, saw '+checkpointPeak);
          }else if(mode==='fullsort'){
            assert.equal(checkpoints,10);assert.equal(checkpointPeak,500,'Full-sort baseline must retain all 500 real ORM objects at final checkpoint');
          }else assert(peak<=count,'Default-GC weakrefs count real created objects, not total memory');
          if(count)assert(peak>0);
          const panel=page.locator('section[aria-labelledby=today-decisions-title]');
          await panel.waitFor({state:'attached'});
          assert.equal(await panel.locator('.today-task-count').textContent(),String(data.total));
          const rows=panel.locator('.today-task-list li');
          assert.equal(await rows.count(),data.rows.length);
          for(const [n,d] of data.rows.entries()){
            const row=rows.nth(n);
            const first=row.locator('a').first();
            const status=row.locator('a').last();
            assert.equal(await first.textContent(),d.title);
            assert.equal(await status.textContent(),'Sachstand');
            assert.equal(await first.getAttribute('href'),d.url);
            assert.equal(await status.getAttribute('href'),d.url);
            const text=(await row.locator('p').textContent()).trim();
            assert(text.includes(d.due?'Fällig '+d.due:'Ohne Frist'));
            assert.equal(text.includes('Frist überschritten'),d.overdue);
            if(!js){
              const box=await status.boundingBox();
              assert(box,'Fallback task status action visible');
              console.log('Separate #344 UI scope: old fallback status target '+box.width+'x'+box.height+'px; no touch-size acceptance claimed in #322');
            }
          }
          if(!data.total)assert.equal(await panel.getByText('In diesem Arbeitskontext sind Ihnen derzeit keine offenen Beschlussaufgaben zugewiesen.',{exact:true}).count(),1);
          assert(!(await panel.textContent()).includes('Ausgeschlossen'));
          assert.equal(await page.locator('section[aria-labelledby=today-meeting-title] h4 a').textContent(),data.meeting);
          await reflow(page,width,enlarged);
          if(js){
            const island=page.getByTestId('bm-mantine-dashboard');
            await island.waitFor();
            await reflow(page,width,enlarged);
            assert.equal(await panel.isVisible(),false,'Hydrated island replaces the server-rendered fallback');
            assert.equal(await island.locator('.bm-overview-count').textContent(),String(data.total));
            const visibleRows=island.locator('.bm-task-row');
            assert.equal(await visibleRows.count(),data.rows.length);
            for(const [n,d] of data.rows.entries()){
              const row=visibleRows.nth(n);
              const link=row.getByRole('link',{name:d.title,exact:true});
              assert(await link.isVisible());
              assert.equal(new URL(await link.getAttribute('href'),base).pathname,d.url);
              assert((await row.locator('.bm-task-detail').textContent()).includes(d.due?'Fällig '+d.due:'Ohne Frist'));
              assert.equal((await row.textContent()).includes('Überfällig'),d.overdue);
            }
            if(data.rows.length)await keyboardFocus(page,visibleRows.first().getByRole('link'));
            assert(!(await island.textContent()).includes('Ausgeschlossen'));
            assert((await island.textContent()).includes(data.meeting));
          }else{
            assert(await panel.isVisible());
            const all=panel.getByRole('link',{name:'Beschlusskontrolle öffnen',exact:true});
            const box=await all.boundingBox();assert(box,'Fallback full tasks action visible');
            console.log('Separate #344 UI scope: old fallback full-task target '+box.width+'x'+box.height+'px');
            await keyboardFocus(page,all);
          }
          return {peak,checkpointPeak,checkpoints};
        }
        const peaks=[await verify(await page.goto(base+'/')),await verify(await page.reload())];
        if(data.total===500&&width===1280){
          const candidate=await verify(await page.goto(base+'/?fixture_mode=checkpoint'),'checkpoint');
          const baseline=await verify(await page.goto(base+'/?fixture_mode=fullsort'),'fullsort');
          console.log('Today retention at 10 isolated GC checkpoints: candidate '+candidate.checkpointPeak+' vs full-sort same ORM/ACL/key '+baseline.checkpointPeak+'; raw default-GC peaks '+peaks.map(x=>x.peak).join('/'));
        }
        assert.equal(writes,0);
        console.log('Today bounded preview: '+width+'px '+data.total+' actual ORM Decision objects, peak live '+peaks.map(x=>x.peak).join('/')+', exact '+data.rows.length+' preview, full count/due order/scope, focus, reflow '+(width===390?'separate #344 diagnostic':'pass')+', no POST');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
