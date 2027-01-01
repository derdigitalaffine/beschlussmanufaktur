/* Real signed-in browser lists, personal historical ICS and local acknowledgement. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8780';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/invitation_list_projection_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('#einladungen');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.sectionScroll<=sizing.sectionWidth+1,'Invitation section overflow at '+width+'px');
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
  assert(focused,'Keyboard reaches invitation area');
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
  assert.equal(response.status(),200,path);
  await page.locator('#einladungen').waitFor();
}
const cardFor=(page,revision)=>page.locator('.meeting-invitation').filter({
  has:page.getByRole('heading',{name:'Versandstand '+revision,exact:true})
});
const seen=(card,revision)=>card.getByRole('button',{name:'Kenntnisnahme vermerken: Versandstand '+revision,exact:true});
(async()=>{
  let browser;
  try{
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(let i=0;i<cases.length;i++){
      const [width,javaScriptEnabled,touch,enlarged]=cases[i],data=fixture.cases[i];
      const primary=await login(browser,data.primary,{javaScriptEnabled,hasTouch:touch,acceptDownloads:true,viewport:{width,height:900}});
      const other=await login(browser,data.other);
      const empty=await login(browser,data.empty);
      try{
        const page=await primary.newPage();
        let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,data.detail+'#einladungen');
        await reflow(page,width,enlarged);
        const section=page.locator('#einladungen'),cards=section.locator('.meeting-invitation');
        assert.equal(await cards.count(),24);
        assert.deepEqual(await cards.locator('h3').allTextContents(),data.rows.slice().reverse().map(x=>'Versandstand '+x.revision));
        assert.equal(await section.getByText('Neuester in diesem Arbeitskontext',{exact:true}).count(),1);
        for(const row of data.rows){
          const card=cardFor(page,row.revision);
          assert.equal(await card.count(),1);
          assert(await card.locator('time.meeting-invitation-created').getAttribute('datetime'));
          assert.equal(await card.getByText(row.delivered?'Technisch versendet':'Versand ausstehend',{exact:true}).count(),1);
          assert.equal(await card.locator('a[href="'+row.letterUrl+'"]').count(),row.letter?1:0);
          assert.equal(await card.locator('a[href="'+row.pdf+'"]').count(),1);
          assert.equal(await card.getByRole('link',{name:'Kalenderdatei herunterladen: Versandstand '+row.revision,exact:true}).getAttribute('href'),row.ics);
          assert.equal(await seen(card,row.revision).count(),row.seen?0:1);
          if(row.seen)assert.equal(await card.getByText(/^Kenntnisnahme vermerkt am/).count(),1);
        }
        assert.equal(await section.getByText('Fiktiver Transporthinweis',{exact:true}).count(),1);
        const html=await section.innerHTML();
        for(const x of data.excluded)assert(!html.includes(x.ics) && !html.includes(x.seenUrl));
        assert(!html.includes('FIKTIVER GLOBALARCHIVINHALT'));
        assert((await section.textContent()).includes('ersetzen keinen rechtlichen Zugangsnachweis'));
        const jump=page.getByRole('link',{name:'Einladungen & Mappen',exact:true});
        await size(jump,'Invitation navigation');
        await keyboardFocus(page,jump);
        await page.keyboard.press('Enter');
        await page.waitForURL(base+data.detail+'#einladungen');
        const latest=cardFor(page,24);
        await size(latest.getByRole('link',{name:'Kalenderdatei herunterladen: Versandstand 24'}),'Calendar link');
        await size(latest.getByRole('link',{name:'PDF-Gesamtmappe herunterladen: Versandstand 24'}),'PDF link');
        await size(latest.getByRole('link',{name:'Anschreiben als PDF herunterladen: Versandstand 24'}),'Letter link');
        const oldest=data.rows[0];
        const [download]=await Promise.all([
          page.waitForEvent('download'),
          activate(cardFor(page,1).getByRole('link',{name:'Kalenderdatei herunterladen: Versandstand 1',exact:true}),touch),
        ]);
        assert(download.suggestedFilename().endsWith('-r1.ics'));
        const chunks=[];
        for await(const chunk of await download.createReadStream())chunks.push(chunk);
        const ics=Buffer.concat(chunks).toString('utf8').replace(/\r\n /g,'');
        for(const line of ['BEGIN:VCALENDAR','UID:'+data.meetingId+'@beschlussmanufaktur',
          'SUMMARY:'+oldest.title,'DTSTART:'+oldest.dtstart,'LOCATION:Fiktiver Versandort','END:VCALENDAR']){
          assert(ics.split('\r\n').includes(line),'Personal historical ICS: '+line);
        }
        assert(!ics.includes('Gesamtarchivstand')&&!ics.includes('aktuelle Sitzung'));
        assert.equal(writes,0,'Downloads and navigation do not POST');
        const pending=cardFor(page,23);
        const action=seen(pending,23);
        await size(action,'Acknowledgement');
        assert(await pending.locator('form input[name="csrfmiddlewaretoken"]').inputValue());
        const [response]=await Promise.all([
          page.waitForResponse(resp=>resp.request().method()==='POST' && resp.url()===base+data.rows[22].seenUrl),
          activate(action,touch),
        ]);
        assert.equal(response.status(),302);
        await page.waitForURL(base+data.detail);
        await cardFor(page,23).getByText(/^Kenntnisnahme vermerkt am/).waitFor();
        assert.equal(await seen(cardFor(page,23),23).count(),0);
        const acknowledged=await cardFor(page,23).locator('p time').last().getAttribute('datetime');
        await page.reload();
        await cardFor(page,23).getByText(/^Kenntnisnahme vermerkt am/).waitFor();
        assert.equal(await cardFor(page,23).locator('p time').last().getAttribute('datetime'),acknowledged);
        assert.equal(await seen(cardFor(page,1),1).count(),1);
        assert.equal(await cards.count(),24);
        assert.equal(writes,1);
        await reflow(page,width,enlarged);
        const secondary=await other.newPage();
        await open(secondary,data.detail+'#einladungen');
        assert.deepEqual(await secondary.locator('.meeting-invitation h3').allTextContents(),['Versandstand 81']);
        assert.equal(await secondary.locator('a[href="'+data.excluded[1].ics+'"]').count(),1);
        const third=await empty.newPage();
        await open(third,data.detail+'#einladungen');
        assert.equal(await third.locator('.meeting-invitation').count(),0);
        assert.equal(await third.getByRole('heading',{name:'Kein persönlicher Versandstand',exact:true}).count(),1);
        console.log('Personal invitation list '+data.role+' '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')+
          ': 24/1/0 role-scoped revisions, statuses and links, 44px/focus/reflow, real historical ICS download, actual CSRF acknowledgement and persisted marker.');
      }finally{await primary.close();await other.close();await empty.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
