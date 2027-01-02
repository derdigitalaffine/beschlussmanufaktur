/* Real anonymous public attachment links and synthetic downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {createHash}=require('node:crypto');
const {readFile}=require('node:fs/promises');
const base='http://127.0.0.1:8805';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/public_attachment_list_fixture.py'],{stdio:['ignore','pipe','pipe']});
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
    const section=document.querySelector('.bm-public-document');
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
      const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,acceptDownloads:true,viewport:{width,height:900}});
      try{
        const page=await ctx.newPage();let writes=0,external=0,downloads=0;
        page.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
        const list=page.locator('.bm-public-attachment-list');
        for(const d of fixture.cases){
          await open(page,d.url);
          await page.getByRole('heading',{name:d.title,exact:true}).waitFor();
          await page.getByText('Fiktiver öffentlicher Text',{exact:true}).waitFor();
          const pdf=page.getByRole('link',{name:'PDF herunterladen',exact:true}),docx=page.getByRole('link',{name:'DOCX herunterladen',exact:true});
          assert.equal(await pdf.getAttribute('href'),d.pdf);
          assert.equal(await docx.getAttribute('href'),d.docx);
          await reflow(page,width,enlarged);
          if(d.attachments.length){
            await page.getByRole('heading',{name:'Veröffentlichte Anlagen ('+d.attachments.length+')',exact:true}).waitFor();
            assert.deepEqual(await list.locator('a').evaluateAll(nodes=>nodes.map(el=>el.getAttribute('href'))),d.attachments.map(a=>a.url));
            for(const [index,a] of d.attachments.entries()){
              const link=list.getByRole('link',{name:'Anlage '+(index+1)+': '+a.name,exact:true});
              assert.equal(await link.count(),1);
              await size(link,'Public attachment link');
              if(index===0){await keyboardFocus(page,link);}
              const downloadPromise=page.waitForEvent('download');
              if(index===0)await page.keyboard.press('Enter');else await activate(link,touch);
              const download=await downloadPromise;
              assert.equal(download.suggestedFilename(),a.name);
              assert.equal(new URL(download.url()).pathname,a.url);
              const bytes=await readFile(await download.path());
              assert.equal(bytes.subarray(0,5).toString(),'%PDF-');
              assert.equal(createHash('sha256').update(bytes).digest('hex'),a.digest);
              await download.delete();downloads++;
            }
          }else{
            assert.equal(await page.locator('#public-attachments-heading').count(),0);
            assert.equal(await list.count(),0);
          }
          await page.reload();await page.getByRole('heading',{name:d.title,exact:true}).waitFor();
          assert.equal(await list.locator('li').count(),d.attachments.length);
        }
        assert.equal(downloads,4);assert.equal(writes,0);assert.equal(external,0);
        console.log('Public attachment browser: '+width+'px '+(enlarged?'200%':'100%')+' JS='+js+' 3/1/0 attachments; distinct visible/accessible duplicate filenames, original order/targets, long-name reflow, native keyboard/touch 44px, 4 real synthetic PDF downloads by exact SHA-256 and filename; no POST.');
      }finally{await ctx.close();}
    }
  }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.message);if(logs)console.error(logs.slice(-3000));process.exitCode=1;});
