/* Real protected-role WSGI/browser reading and authorized synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8786';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/replica_document_orientation_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-replica-detail');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth};
  });
  assert(sizing.scroll<=sizing.viewport+1,'Page overflow at '+width+'px '+JSON.stringify(sizing));
  assert(sizing.sectionScroll<=sizing.sectionWidth+1,'Protected reading overflow at '+width+'px');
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
  assert(focused,'Keyboard reaches protected document section');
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
  await page.locator('.bm-replica-detail').waitFor();
}
async function focusedTarget(page,data,id){
  await page.waitForURL(base+data.detail+'#'+id);
  await page.waitForFunction(id=>document.activeElement.id===id,id);
  const target=page.locator('#'+id);
  assert.equal(await target.getAttribute('tabindex'),'-1');
  const box=await target.boundingBox();
  assert(box&&box.y>=0&&box.y<900,'Native target is visible '+id+' '+JSON.stringify(box));
}
async function download(page,link,touch,filename){
  const [file]=await Promise.all([page.waitForEvent('download'),activate(link,touch)]);
  assert.equal(file.suggestedFilename(),filename);
  const chunks=[];
  for await(const chunk of await file.createReadStream())chunks.push(chunk);
  return Buffer.concat(chunks);
}
(async()=>{
  let browser;
  try{
    const fixture=await ready();
    browser=await chromium.launch();
    const cases=[[320,false,true,true],[390,true,true,true],[1280,true,false,false]];
    for(let i=0;i<cases.length;i++){
      const [width,javaScriptEnabled,touch,enlarged]=cases[i],data=fixture.cases[i];
      const ctx=await login(browser,data,{javaScriptEnabled,hasTouch:touch,acceptDownloads:true,viewport:{width,height:900}});
      try{
        const page=await ctx.newPage();
        let writes=0;page.on('request',req=>{if(req.method()==='POST')writes++;});
        await open(page,data.detail);
        await reflow(page,width,enlarged);
        const heading=await page.locator('.page-heading p').textContent();
        assert.equal(heading,(data.number?data.number+' · ':'')+'Fassung 7 · Intern bereitgestellt');
        const paragraphs=await page.locator('.bm-document-content p').allTextContents();
        assert.deepEqual(paragraphs,fixture.body.split('\n\n'));
        const nav=page.getByRole('navigation',{name:'Abschnitte dieser Vorlage'});
        assert.deepEqual(await nav.locator('a').evaluateAll(nodes=>nodes.map(x=>x.getAttribute('href'))),
          ['#document-body-title','#document-files-title',...(data.edit?['#document-change-title']:[])]);
        const toFiles=nav.getByRole('link',{name:'Unterlagen und Export',exact:true});
        await size(toFiles,'Jump to files');
        await size(nav.getByRole('link',{name:'Vorlagentext',exact:true}),'Jump to text');
        await keyboardFocus(page,toFiles);
        await page.keyboard.press('Enter');
        await focusedTarget(page,data,'document-files-title');
        const aside=page.locator('.bm-document-aside');
        assert.equal(await aside.getByRole('heading',{name:'Anlagen ('+data.files.length+')',exact:true}).count(),1);
        assert.equal(await aside.getByText('Keine weiteren Anlagen bereitgestellt.',{exact:true}).count(),data.files.length?0:1);
        const links=aside.locator('.bm-document-attachments a');
        assert.equal(await links.count(),data.files.length);
        for(let j=0;j<data.files.length;j++){
          const row=data.files[j],link=links.nth(j);
          assert.equal(await link.textContent(),row.name);
          assert.equal(await link.getAttribute('href'),row.url);
          await size(link,'Attachment link');
          if(data.export){
            const bytes=await download(page,link,touch,row.name);
            assert.equal(createHash('sha256').update(bytes).digest('hex'),row.digest);
          }
        }
        const pdf=aside.getByRole('link',{name:'Als PDF ansehen',exact:true});
        const docx=aside.getByRole('link',{name:'Als DOCX exportieren',exact:true});
        await size(pdf,'PDF');await size(docx,'DOCX');
        assert.equal(await pdf.getAttribute('href'),data.pdf);
        assert.equal(await docx.getAttribute('href'),data.docx);
        if(data.export){
          const binary=await download(page,pdf,touch,'vorlage-'+data.id+'.pdf');
          assert(binary.subarray(0,5).toString()==='%PDF-'&&binary.length>1000);
          const document=await download(page,docx,touch,'vorlage-'+data.id+'.docx');
          assert(document.subarray(0,4).equals(Buffer.from([0x50,0x4b,0x03,0x04]))&&document.length>1000);
        }
        const back=aside.getByRole('link',{name:'↑ Zum Vorlagentext',exact:true});
        await size(back,'Return to text');
        await activate(back,touch);
        await focusedTarget(page,data,'document-body-title');
        if(data.edit){
          const jump=nav.getByRole('link',{name:'Änderungsvorschlag',exact:true});
          await size(jump,'Jump to proposal');
          await activate(jump,touch);
          await focusedTarget(page,data,'document-change-title');
          const proposal=aside.getByRole('link',{name:'Änderung zur internen Prüfung vorschlagen →',exact:true});
          await size(proposal,'Open proposal');
          assert.equal(await proposal.getAttribute('href'),data.proposal);
          assert((await aside.textContent()).includes('Ihr Vorschlag wird intern getrennt geprüft'));
          await activate(proposal,touch);
          await page.getByRole('heading',{name:'Vorlagenänderung vorschlagen',exact:true}).waitFor();
          const form=page.locator('form.bm-task-form');
          assert.equal(await form.locator('[name="content"]').inputValue(),fixture.body);
          assert.equal(await form.locator('[name="version"]').inputValue(),'7');
          // Existing proposal form is opened but never submitted.
          await page.goBack();
          await page.locator('.bm-replica-detail').waitFor();
        }else{
          assert.equal(await page.locator('#document-change-title').count(),0);
          assert.equal(await page.locator('a[href="'+data.proposal+'"]').count(),0);
        }
        assert.equal(writes,0,'Reading/navigation/authorized exports only, no proposal submission');
        await reflow(page,width,enlarged);
        assert.deepEqual(await page.locator('.bm-document-content p').allTextContents(),paragraphs);
        console.log('Protected document '+width+'px '+(enlarged?'200%':'100%')+' '+(javaScriptEnabled?'JS':'no-JS')+
          ': 120 complete paragraphs, '+data.files.length+' attachments, 44px/focus/reflow, native jumps and focus targets, '+(data.export?'authorized actual attachment hashes and PDF/DOCX signatures':'read-only view, no download request')+', '+(data.edit?'proposal GET only':'no proposal link')+'.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
