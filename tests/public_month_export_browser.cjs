/* Real anonymous browser month selection and downloads on two loopback hosts. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8781',foreign='http://localhost:8781';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/public_month_export_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
async function reflow(page,width,enlarged){
  if(enlarged)await page.evaluate(()=>document.documentElement.style.setProperty('font-size','200%','important'));
  const sizing=await page.evaluate(()=>{
    const section=document.querySelector('.bm-public-search-region');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.sectionScroll<=sizing.sectionWidth+1,'Month section overflow at '+width+'px');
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
  assert(focused,'Keyboard reaches selected month export');
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),
    'Visible keyboard focus');
}
async function activate(locator,touch){
  if(touch)await locator.tap();else await locator.click();
}
const selected=page=>page.getByRole('link',{name:'Sitzungstermine der Monatsauswahl als Kalenderdatei (ICS)',exact:true});
const globalLink=page=>page.getByRole('link',{name:'Alle Termine als Kalenderdatei (ICS)',exact:true});
const filter=page=>page.getByRole('form',{name:'Sitzungstermine eingrenzen'});
const ids=rows=>rows.map(x=>x.id).sort();
async function open(page,url){
  const response=await page.goto(url);
  assert.equal(response.status(),200);
  await page.getByRole('heading',{name:'Öffentlicher Sitzungskalender',exact:true}).waitFor();
}
async function visible(page,expected){
  const actual=await page.locator('a[id^="public-calendar-link-"]').evaluateAll(links=>links.map(a=>a.id.slice('public-calendar-link-'.length)).sort());
  assert.deepEqual(actual,ids(expected));
  assert.equal(await globalLink(page).getAttribute('href'),'/kalender.ics');
}
async function validSelection(page,dateStart,dateEnd,organization){
  const href=await selected(page).getAttribute('href');
  const url=new URL(href,base);
  assert.equal(url.pathname,'/kalender.ics');
  assert.deepEqual([...url.searchParams.entries()],[['von',dateStart],['bis',dateEnd],...(organization?[['organisation',organization]]:[])]);
}
async function download(page,link,touch,expected){
  const [file]=await Promise.all([page.waitForEvent('download'),activate(link,touch)]);
  assert.equal(file.suggestedFilename(),'sitzungen.ics');
  const chunks=[];
  for await(const chunk of await file.createReadStream())chunks.push(chunk);
  const ics=Buffer.concat(chunks).toString('utf8').replace(/\r\n /g,'');
  assert(ics.startsWith('BEGIN:VCALENDAR\r\n') && ics.endsWith('END:VCALENDAR\r\n'));
  const actual=[...ics.matchAll(/^UID:([0-9a-f-]+)@beschlussmanufaktur\r?$/gm)].map(x=>x[1]).sort();
  assert.deepEqual(actual,ids(expected));
  assert.equal((ics.match(/^BEGIN:VEVENT\r?$/gm)||[]).length,expected.length);
  for(const row of expected)assert(ics.includes('SUMMARY:'+row.title+'\r\n'));
  return ics;
}
(async()=>{
  let browser;
  try{
    const fixture=await ready(),r=fixture.rows;
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(const [width,javaScriptEnabled,touch,enlarged] of cases){
      const ctx=await browser.newContext({javaScriptEnabled,hasTouch:touch,acceptDownloads:true,viewport:{width,height:900}});
      try{
        const page=await ctx.newPage();
        let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,base+'/kalender/?monat=2026-11');
        await reflow(page,width,enlarged);
        await visible(page,[r.first,r.last,r.other]);
        await validSelection(page,'2026-11-01','2026-11-30');
        const options=filter(page).getByLabel('Körperschaft');
        assert.deepEqual(await options.locator('option').evaluateAll(nodes=>nodes.map(x=>x.value)),['',fixture.a,fixture.b]);
        assert((await page.locator('.bm-public-hero').textContent()).includes('höchstens 1000 gültige Termine aus bis zu 5000 passenden Einträgen'));
        assert((await page.locator('.bm-public-hero').textContent()).includes('kann die Datei unvollständig sein.'));
        await size(selected(page),'Month export');
        await size(globalLink(page),'Global export');
        await size(options,'Organization filter');
        await size(filter(page).getByRole('button',{name:'Auswahl anzeigen'}),'Apply filter');
        await keyboardFocus(page,selected(page));
        const firstFile=await download(page,selected(page),touch,[r.first,r.last,r.other]);
        assert(firstFile.includes('DTSTART:20261031T231500Z'));
        await download(page,globalLink(page),touch,[r.first,r.last,r.previous,r.next,r.other,r.newyear,r.leap,r.march]);
        await options.selectOption(fixture.b);
        await activate(filter(page).getByRole('button',{name:'Auswahl anzeigen'}),touch);
        await page.waitForURL(url=>url.searchParams.get('organisation')===fixture.b);
        await selected(page).waitFor();
        await visible(page,[r.other]);
        await validSelection(page,'2026-11-01','2026-11-30',fixture.b);
        await reflow(page,width,enlarged);
        await download(page,selected(page),touch,[r.other]);
        const detail=page.locator('#public-calendar-link-'+r.other.id);
        await size(detail,'Meeting detail');
        await activate(detail,touch);
        await page.getByRole('heading',{name:r.other.title,exact:true}).waitFor();
        assert((await page.locator('article').textContent()).includes('Fiktiver öffentlicher Originaltext'));
        const back=page.getByRole('link',{name:'Zurück zum Sitzungskalender'});
        await activate(back,touch);
        await selected(page).waitFor();
        await visible(page,[r.other]);
        await validSelection(page,'2026-11-01','2026-11-30',fixture.b);
        const next=page.getByRole('link',{name:'Nächster Monat',exact:true});
        await size(next,'Next month');
        await activate(next,touch);
        await page.waitForURL(url=>url.searchParams.get('monat')==='2026-12');
        await page.getByText('Für diesen Monat und diese Auswahl sind keine Sitzungstermine veröffentlicht.',{exact:true}).waitFor();
        await visible(page,[]);
        assert.equal(await selected(page).count(),0);
        const prev=page.getByRole('link',{name:'Vorheriger Monat',exact:true});
        await size(prev,'Previous month');
        await activate(prev,touch);
        await selected(page).waitFor();
        await visible(page,[r.other]);
        await validSelection(page,'2026-11-01','2026-11-30',fixture.b);
        await open(page,base+'/kalender/?monat=2027-01');
        await visible(page,[r.newyear]);
        await validSelection(page,'2027-01-01','2027-01-31');
        await download(page,selected(page),touch,[r.newyear]);
        await open(page,base+'/kalender/?monat=2028-02');
        await visible(page,[r.leap]);
        await validSelection(page,'2028-02-01','2028-02-29');
        await download(page,selected(page),touch,[r.leap]);
        await open(page,base+'/kalender/?monat=ungueltig');
        await visible(page,[]);
        assert.equal(await selected(page).count(),0);
        await open(page,foreign+'/kalender/?monat=2026-11');
        await visible(page,[r.foreign]);
        await validSelection(page,'2026-11-01','2026-11-30');
        await download(page,selected(page),touch,[r.foreign]);
        await download(page,globalLink(page),touch,[r.foreign]);
        assert.equal(writes,0,'Anonymous calendar navigation and exports are GET only');
        console.log('Public month export '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')+
          ': two loopback portal scopes, 44px/focus/reflow, real filtered and global ICS downloads, identical visible UID sets, local month/year/leap boundary, return/empty selection, GET only.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
