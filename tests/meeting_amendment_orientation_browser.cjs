/* Real authenticated amendment detail GETs; no approval or actual submission. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8778';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/meeting_amendment_orientation_fixture.py'],{stdio:['ignore','pipe','pipe']});
let logs='';
server.stderr.on('data',chunk=>{logs+=chunk;});

async function ready(){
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
    const section=document.querySelector('#nachtraege');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.sectionScroll<=sizing.sectionWidth+1,'Amendment section overflow at '+width+'px');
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
  assert(focused,'Keyboard can reach '+await target.innerText());
  assert(await target.evaluate(node=>node.matches(':focus-visible') && getComputedStyle(node).outlineStyle!=='none'),
    'Visible keyboard focus');
}
async function activate(locator,touch){
  if(touch)await locator.tap();else await locator.click();
}
async function field(card,label,value){
  const term=card.locator('.meeting-amendment-values dt').filter({hasText:label});
  assert.equal(await term.count(),1,label);
  // Label match must be exact; value is the complete stored presentation.
  assert.equal((await term.textContent()).trim(),label);
  const dd=term.locator('xpath=following-sibling::dd');
  assert.equal((await dd.textContent()).trim(),value,label);
  assert.equal(await dd.locator('b,mark,u').count(),0,'Stored literal markup stays text');
}

(async()=>{
  let browser;
  try{
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false],[390,false,true,true]];
    for(let i=0;i<cases.length;i++){
      const [width,javaScriptEnabled,touch,enlarged]=cases[i],data=fixture.cases[i];
      const context=await browser.newContext({javaScriptEnabled,hasTouch:touch,viewport:{width,height:900}});
      try{
        await context.addCookies([{name:data.cookieName,value:data.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
        const page=await context.newPage();
        let writes=0;
        page.on('request',req=>{if(req.method()==='POST')writes++;});
        const resp=await page.goto(base+fixture.detail+'#nachtraege');
        assert.equal(resp.status(),200);
        await reflow(page,width,enlarged);
        const section=page.locator('#nachtraege');
        const cards=section.locator('.meeting-amendment');
        if(data.role==='member'){
          assert.equal(await cards.count(),0);
          const html=await page.locator('#inhalt').innerHTML();
          assert(!html.includes('Fiktiver Nachtragsgrund') && !html.includes('Historisches &lt;Feld&gt;'));
          for(const change of fixture.changes)assert(!html.includes(change.action));
          assert.equal(await section.getByText('Zu dieser Sitzung sind keine Nachträge erfasst.',{exact:true}).count(),1);
          assert.equal(writes,0);
          console.log('Meeting amendments member '+width+'px 200% no-JS: existing restricted payload/actions absent.');
          continue;
        }
        assert.equal(await cards.count(),6);
        for(let index=0;index<fixture.changes.length;index++){
          const change=fixture.changes[index];
          const card=cards.filter({has:page.getByText(change.reason,{exact:true})});
          assert.equal(await card.count(),1);
          const kicker=(await card.locator('.ui-kicker').textContent()).trim();
          const ordinal=kicker.match(/^Nachtrag (\d+) · Ausgangsfassung [34]$/)?.[1];
          assert(ordinal,'Existing displayed position is explicitly labelled: '+kicker);
          const summary=card.locator('.meeting-amendment-data summary');
          assert.equal(await summary.innerText(),'Erfasste Änderung anzeigen · Nachtrag '+ordinal);
          assert.equal(await card.getByText(change.state,{exact:true}).count(),1);
          await size(summary,'Amendment disclosure');
          assert.equal(await summary.locator('..').evaluate(node=>node.open),false);
          if(index===0){
            await keyboardFocus(page,summary);
            await page.keyboard.press('Enter');
          }else await activate(summary,touch);
          assert.equal(await summary.locator('..').evaluate(node=>node.open),true);
          await reflow(page,width,enlarged);
          const row=card.locator('.meeting-amendment-values > div').first();
          const columns=await row.evaluate(node=>getComputedStyle(node).gridTemplateColumns.split(' ').length);
          assert.equal(columns,width<=720?1:2,'Labels and values reflow into appropriate columns');
          const allowed=data.role==='chair' && change.current;
          const action=card.locator('form[action="'+change.action+'"]');
          assert.equal(await action.count(),allowed?1:0);
          if(allowed){
            const name='Nachtrag ausdrücklich genehmigen · Nachtrag '+ordinal;
            const button=action.getByRole('button',{name,exact:true});
            assert.equal(await button.count(),1);
            await size(button,'Existing approval target');
            const note=action.getByLabel('Feststellung / Beschluss / rechtliche Grundlage · Nachtrag '+ordinal,{exact:true});
            assert.equal(await note.count(),1);
            assert(await note.evaluate(node=>node.required && node.maxLength===1000));
            assert(await action.locator('[name="csrfmiddlewaretoken"]').inputValue());
          }
        }
        const cardFor=index=>cards.filter({has:page.getByText(fixture.changes[index].reason,{exact:true})});
        const correction=cardFor(0);
        await field(correction,'Neuer / berichtigter Titel','Berichtigter fiktiver Titel <b> &');
        await field(correction,'Bekanntmachungstitel','Leerer Text');
        await field(correction,'Öffentlicher Gegenstand (gespeicherte Angabe)','Nein');
        await field(correction,'Reihenfolge im Sitzungsteil','0');
        await field(correction,'Unterlage zu neuem Gegenstand (Markdown-Text)',fixture.longText);
        await field(correction,'Betroffener TOP (gespeicherte ID)',fixture.itemId);
        await field(correction,'Zusätzliche Vorlagenfassung (gespeicherte ID)','Nicht erfasst (null)');
        await field(correction,'Neuer Beginn (gespeicherte Zeit)','Nicht erfasst (null)');
        await field(correction,'Neues Ende (gespeicherte Zeit)','Nicht erfasst (null)');
        await field(correction,'Gespeichertes Feld: Historisches <Feld>',fixture.nested);
        await field(cardFor(1),'Öffentlicher Gegenstand (gespeicherte Angabe)','Ja');
        await field(cardFor(2),'Zusätzliche Vorlagenfassung (gespeicherte ID)',fixture.templateId);
        await field(cardFor(3),'Betroffener TOP (gespeicherte ID)',fixture.itemId);
        await field(cardFor(4),'Neuer Beginn (gespeicherte Zeit)','2027-01-15T13:15:00+01:00');
        await field(cardFor(4),'Neues Ende (gespeicherte Zeit)','2027-01-15T14:15:00+01:00');
        await field(cardFor(5),'Gespeicherte Änderung',fixture.legacy);
        assert.equal(await section.locator('.meeting-decision-form').count(),data.role==='chair'?3:0);
        assert.equal(writes,0,'No actual approval or other POST');
        await page.reload();
        assert.equal(await section.locator('.meeting-amendment').count(),6);
        assert.equal(await section.locator('.meeting-decision-form').count(),data.role==='chair'?3:0);
        console.log('Meeting amendments '+data.role+' '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')
          +': six complete stored payloads, native 44px disclosure, keyboard/touch, reflow, literal values and only existing current-chair forms verified; no POST.');
      }finally{await context.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(error=>{console.error(error,logs);process.exitCode=1;});
