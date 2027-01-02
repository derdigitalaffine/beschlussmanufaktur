/* Real invitation time-offset preview and personal file downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {readFile}=require('node:fs/promises');
const {spawnSync}=require('node:child_process');
const base='http://127.0.0.1:8821';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/invitation_time_offsets_fixture.py'],{stdio:['ignore','pipe','pipe']});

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
    const section=document.querySelector('.bm-letter-preview');
    return {viewport:document.documentElement.clientWidth,scroll:document.documentElement.scrollWidth,
      rootFont:parseFloat(getComputedStyle(document.documentElement).fontSize),
      sectionScroll:section.scrollWidth,sectionWidth:section.clientWidth,overflow:[...section.querySelectorAll("*")].filter(el=>el.getBoundingClientRect().right>section.getBoundingClientRect().right+1 || el.scrollWidth>el.clientWidth+2&&el.clientWidth>0).map(el=>[el.tagName,el.className,el.id,Math.round(el.getBoundingClientRect().right),el.scrollWidth,el.clientWidth]).slice(0,20)};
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
 let browser;let pdfs=0,ics=0,previews=0;
 try {
  const d=await ready();browser=await chromium.launch();
  for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
   const c=d.cases[i];const opts={javaScriptEnabled:js,hasTouch:touch,acceptDownloads:true,viewport:{width,height:900}};
   async function auth(creds){const ctx=await browser.newContext(opts);await ctx.addCookies([{name:creds.cookieName,value:creds.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);return ctx;}
   const manager=await auth(c.clerk),member=await auth(c.member);
   try{
    const p=await manager.newPage(),read=await member.newPage();let writes=0,external=0;
    for(const page of [p,read])page.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
    for(const [j,row] of c.rows.entries()){
     await open(p,row.preview);
     const preview=p.locator('.bm-letter-preview');
     const label=preview.getByText(row.label,{exact:false});
     assert.equal(await label.count(),1);assert((await label.innerText()).includes(row.label));
     await reflow(p,width,enlarged);previews++;
     if(j===0)await keyboardFocus(p,p.getByRole('link',{name:'← Zur Sitzung'}));
     await open(read,row.detail);
     const card=read.locator('#einladungen .meeting-invitation');
     assert.equal(await card.count(),1);
     for(const fmt of ['anschreiben','pdf','ics']){
      const link=card.locator('a[href="'+row.links[fmt]+'"]');assert.equal(await link.count(),1);
      const event=read.waitForEvent('download');await activate(link,touch);
      const download=await event;const fname='sitzung-'+row.meetingId+'-r1'+(fmt==='anschreiben'?'-anschreiben.pdf':'.'+fmt);
      assert.equal(download.suggestedFilename(),fname);
      const bytes=await readFile(await download.path());await download.delete();
      if(fmt==='ics'){
       const lines=bytes.toString('utf8').split(/\r?\n/);assert(lines.includes('DTSTART:'+row.start));assert(lines.includes('DTEND:'+row.end));ics++;
      }else{
       assert.equal(bytes.subarray(0,5).toString(),'%PDF-');
       const parsed=spawnSync(process.env.TEST_PYTHON||'python',['-c','import sys,json;from io import BytesIO;from pypdf import PdfReader;r=PdfReader(BytesIO(sys.stdin.buffer.read()));p=r.pages[0];print(json.dumps({"pages":len(r.pages),"text":" ".join(p.extract_text().split()),"width":float(p.mediabox.width),"height":float(p.mediabox.height)}))'],{input:bytes});
       assert.equal(parsed.status,0,'Read actual browser-downloaded PDF');
       const artifact=JSON.parse(parsed.stdout.toString('utf8'));
       assert(artifact.pages>=1&&artifact.width>0&&artifact.height>0);
       assert(artifact.text.includes(row.label),'Actual PDF label '+row.label);
       if(j===2)assert(!artifact.text.includes('UTC+'));
       pdfs++;
      }
     }
    }
    assert.equal(writes,0);assert.equal(external,0);
   }finally{await manager.close();await member.close();}
  }
  assert.equal(previews,9);assert.equal(pdfs,18);assert.equal(ics,9);
  assert((await (await fetch(base+'/__fixture__/state/')).json()).unchanged);
  console.log('Invitation time offset browser: 9 actual previews, 18 downloaded PDF artifacts parsed, 9 downloaded ICS exact UTC endpoints; normal/spring/repeated autumn, three viewport profiles, personal links, preview reflow/focus, archive unchanged and no dispatch.');
 }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs) console.error(logs.slice(-3000));process.exitCode=1;});
