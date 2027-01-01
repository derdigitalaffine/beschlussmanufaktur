/* Real authenticated attachment and consultation UI; synthetic status save only. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8782';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/template_consultation_attachment_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const sections=['#anlagen','#beratungsfolge'].map(id=>{
      const section=document.querySelector(id);
      return {id,scroll:section.scrollWidth,width:section.clientWidth};
    });
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),sections};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  for(const s of sizing.sections)assert(s.scroll<=s.width+1,s.id+' overflow at '+width+'px');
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
  await page.locator('#anlagen').waitFor();
}
const filename='Gleicher Plan & Anlage.txt';
const attachmentRows=page=>page.locator('.template-attachment-list > li');
async function consultation(page,data){
  const list=page.locator('.template-consultation-list > li');
  assert.equal(await list.count(),3);
  assert.deepEqual(await list.locator('h3').allTextContents(),['Position 2 · Fiktiver Rat','Position 5 · Fiktiver Rat','Position 5 · Fiktiver Rat']);
  for(let i=0;i<3;i++){
    const row=data.consultations[i],card=list.nth(i);
    assert.equal(await card.getByText('Eintrag '+(i+1),{exact:true}).count(),1);
    assert.equal(await card.getByText(row.deciding?'Entscheidung':'Vorberatung',{exact:true}).count(),1);
    assert.equal(await card.getByText(row.public?'Öffentliche Beratung vorgesehen':'Nichtöffentliche Beratung vorgesehen',{exact:true}).count(),1);
    if(row.amendment){
      const paragraph=card.locator('.template-consultation-amendment p');
      assert.equal(await paragraph.innerText(),row.amendment);
      assert.equal(await paragraph.locator('eins').count(),0);
    }else assert.equal(await card.getByText('Keine lokale Ergänzung vermerkt.',{exact:true}).count(),1);
    const link=card.getByRole('link',{name:'Lokale Ergänzung: Fiktiver Rat · Position '+row.position+' · Eintrag '+(i+1),exact:true});
    assert.equal(await link.count(),row.mayAmend?1:0);
    if(row.mayAmend){assert.equal(await link.getAttribute('href'),row.url);await size(link,'Local amendment');}
  }
}
async function download(page,link,touch,digest){
  const [file]=await Promise.all([page.waitForEvent('download'),activate(link,touch)]);
  assert.equal(file.suggestedFilename(),filename);
  const chunks=[];
  for await(const chunk of await file.createReadStream())chunks.push(chunk);
  assert.equal(createHash('sha256').update(Buffer.concat(chunks)).digest('hex'),digest);
}
(async()=>{
  let browser;
  try{
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(let i=0;i<cases.length;i++){
      const [width,javaScriptEnabled,touch,enlarged]=cases[i],data=fixture.cases[i];
      const ctx=await login(browser,data.primary,{javaScriptEnabled,hasTouch:touch,acceptDownloads:true,viewport:{width,height:900}});
      const reader=await login(browser,data.reader);
      try{
        const page=await ctx.newPage();
        let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,data.detail);
        await reflow(page,width,enlarged);
        await consultation(page,data);
        const cards=attachmentRows(page);
        assert.equal(await cards.count(),2);
        const section=page.locator('#anlagen');
        assert.equal(await section.locator('a[href="'+data.attachments[2].download+'"]').count(),0);
        const ordered=[];
        for(let j=0;j<2;j++){
          const card=cards.nth(j);
          assert.equal(await card.getByRole('heading',{name:'Anlage '+(j+1),exact:true}).count(),1);
          const link=card.getByRole('link',{name:'Herunterladen: '+filename+' · Anlage '+(j+1),exact:true});
          const href=await link.getAttribute('href');
          const metadata=data.attachments.find(x=>x.download===href);
          assert(metadata&&!metadata.removed);
          ordered.push(metadata);
          await size(link,'Attachment download');
          assert.equal(await card.locator('.template-attachment-facts').getByText(metadata.checked?'Inhalt geprüft':'Inhalt ungeprüft',{exact:true}).count(),1);
          assert.equal(await card.locator('.template-attachment-facts').getByText(metadata.public?'Für Veröffentlichung vorgesehen':'Geschützt',{exact:true}).count(),1);
          assert.equal(await card.locator('details.template-attachment-edit').count(),data.editor?1:0);
        }
        const nav=page.getByRole('navigation',{name:'Bereiche dieser Vorlage'});
        const jump=nav.getByRole('link',{name:'Anlagen',exact:true});
        await size(jump,'Attachments navigation');
        await keyboardFocus(page,jump);
        await page.keyboard.press('Enter');
        await page.waitForURL(base+data.detail+'#anlagen');
        if(data.editor){
          for(let j=0;j<2;j++){
            const card=cards.nth(j),metadata=ordered[j],label=filename+' · Anlage '+(j+1);
            const summary=card.locator('summary');
            assert.equal((await summary.textContent()).trim(),'Anlage bearbeiten: '+label);
            await size(summary,'Attachment disclosure');
            if(j===0){
              await keyboardFocus(page,summary);
              await page.keyboard.press('Enter');
            }else await activate(summary,touch);
            assert(await summary.locator('..').evaluate(node=>node.open));
            const form=card.locator('form');
            assert.equal(await form.getAttribute('action'),metadata.change);
            assert.equal(await form.locator('[name="expected_version"]').inputValue(),'7');
            assert(await form.locator('[name="csrfmiddlewaretoken"]').inputValue());
            assert.equal(await form.locator('[name="checked"]').isChecked(),metadata.checked);
            assert.equal(await form.locator('[name="public"]').isChecked(),metadata.public);
            const save=form.getByRole('button',{name:'Status speichern: '+label,exact:true});
            const remove=form.getByRole('button',{name:'Aus neuer Fassung entfernen: '+label,exact:true});
            await size(save,'Status');await size(remove,'Remove (not activated)');
            await reflow(page,width,enlarged);
            await download(page,card.getByRole('link',{name:'Herunterladen: '+label,exact:true}),touch,metadata.digest);
          }
          assert.equal(writes,0,'Downloads/disclosures are not POSTs');
          const idx=ordered.findIndex(x=>!x.checked),card=cards.nth(idx),row=ordered[idx];
          const form=card.locator('form');
          await form.locator('[name="checked"]').check();
          // Local synthetic status save only; no removal, publication or approval.
          const [response]=await Promise.all([
            page.waitForResponse(resp=>resp.request().method()==='POST' && resp.url()===base+row.change),
            activate(form.getByRole('button',{name:'Status speichern: '+filename+' · Anlage '+(idx+1),exact:true}),touch),
          ]);
          assert.equal(response.status(),302);
          await page.waitForURL(base+data.detail);
          await page.getByText('Fassung 8',{exact:true}).first().waitFor();
          await consultation(page,data);
          assert.equal(await attachmentRows(page).count(),2);
          const current=page.locator('.template-attachment-list > li').filter({has:page.locator('a[href="'+row.download+'"]')});
          assert.equal(await current.locator('.template-attachment-facts').getByText('Inhalt geprüft',{exact:true}).count(),1);
          await page.reload();
          await page.getByText('Fassung 8',{exact:true}).first().waitFor();
          const control=await reader.newPage();
          await open(control,data.detail);
          assert.equal(await control.locator('.template-attachment-edit').count(),0);
          assert.equal(await control.locator('#anlagen').getByText('Inhalt geprüft',{exact:true}).count(),2);
          assert.equal(await control.locator('#anlagen').getByText('Für Veröffentlichung vorgesehen',{exact:true}).count(),1);
          assert.equal(await control.locator('#anlagen').getByText('Geschützt',{exact:true}).count(),1);
          assert.equal(await control.locator('#anlagen .template-attachment-download').count(),2);
          assert.equal(writes,1);
        }else{
          assert.equal(await page.locator('#anlagen form').count(),0);
          assert.equal(await page.locator('#beratungsfolge form[action="'+data.add+'"]').count(),0);
          assert.equal(writes,0);
        }
        assert((await page.locator('#inhalt-vorlage').textContent()).includes('Fiktiver Originalwortlaut'));
        await reflow(page,width,enlarged);
        const empty=await reader.newPage();
        await open(empty,data.empty);
        assert.equal(await empty.getByText('Keine Anlagen vorhanden.',{exact:true}).count(),1);
        assert.equal(await empty.getByText('Es ist noch keine Beratungsfolge vermerkt.',{exact:true}).count(),1);
        assert.equal(await empty.locator('#anlagen form,#beratungsfolge form').count(),0);
        console.log('Template attachments/consultations '+(data.editor?'author':'reader')+' '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')+
          ': same names differentiated, 44px/focus/reflow, original positions and full text, existing actions/reader/empty state'+(data.editor?', two real digest-verified downloads, native CSRF status save only':' (GET only)')+'.');
      }finally{await ctx.close();await reader.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
