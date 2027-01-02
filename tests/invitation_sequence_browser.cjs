/* Real archived invitation revision file downloads. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const {readFile}=require('node:fs/promises');
const {spawnSync}=require('node:child_process');
const {createHash}=require('node:crypto');
const base='http://127.0.0.1:8822';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/invitation_sequence_fixture.py'],{stdio:['ignore','pipe','pipe']});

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
    const section=document.querySelector('#einladungen');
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
function properties(bytes){
 const physical=bytes.toString('utf8').split('\r\n');assert.equal(physical.at(-1),'');
 assert(physical.some(x=>x.startsWith(' ')));
 for(const line of physical){assert(Buffer.byteLength(line,'utf8')<=75);assert(!line.includes('\r')&&!line.includes('\n'));}
 const logical=[];
 for(const line of physical){if(line.startsWith(' ')){assert(logical.length);logical[logical.length-1]+=line.slice(1);}else logical.push(line);}
 assert.equal(logical.filter(x=>x==='BEGIN:VEVENT').length,1);assert.equal(logical.filter(x=>x==='END:VEVENT').length,1);
 const event=logical.slice(logical.indexOf('BEGIN:VEVENT')+1,logical.indexOf('END:VEVENT'));
 const pairs=event.map(line=>{const p=line.indexOf(':');assert(p>0);return [line.slice(0,p),line.slice(p+1)];});
 assert.equal(new Set(pairs.map(p=>p[0])).size,pairs.length);return Object.fromEntries(pairs);
}
const escape=s=>s.replace(/,/g,'\\,').replace(/;/g,'\\;');
const digest=bytes=>createHash('sha256').update(bytes).digest('hex');
(async()=>{
 let browser;let downloads=0;
 try {
  const d=await ready();browser=await chromium.launch();
  for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
   const c=d.cases[i];let reference;
   for(const role of ['member','clerk']){
    const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,acceptDownloads:true,viewport:{width,height:900}});
    const credentials=c[role];await ctx.addCookies([{name:credentials.cookieName,value:credentials.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
    try{
     const p=await ctx.newPage();let writes=0,external=0;
     p.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
     await open(p,c.detail);
     const cards=p.locator('#einladungen .meeting-invitation');assert.equal(await cards.count(),3);
     await reflow(p,width,enlarged);
     const current=[];
     for(const [k,row] of [c.rows[0],c.rows[2],c.rows[1],c.rows[0]].entries()){
      const link=cards.locator('a[href="'+row.url+'"]');
      assert.equal(await link.count(),1);
      const event=p.waitForEvent('download');
      if(k===0){await keyboardFocus(p,link);await p.keyboard.press('Enter');}else await activate(link,touch);
      const download=await event;assert.equal(download.suggestedFilename(),'sitzung-'+c.meetingId+'-r'+row.revision+'.ics');
      const bytes=await readFile(await download.path());await download.delete();
      const pty=properties(bytes);
      assert.equal(pty.UID,c.meetingId+'@beschlussmanufaktur');assert.equal(pty.SEQUENCE,String(row.revision-1));
      assert.equal(pty.DTSTART,row.start);assert.equal(pty.DTEND,row.end);
      assert.equal(pty.SUMMARY,escape(c.title));assert.equal(pty.LOCATION,escape(c.location));
      assert(!bytes.includes(Buffer.from([0xef,0xbf,0xbd])),'No replacement bytes');
      current.push(digest(bytes));if(row.revision===1)assert.equal(digest(bytes),c.oldDigest);
      downloads++;
     }
     assert.equal(current[0],current[3]);
     if(reference)assert.deepEqual(current,reference);else reference=current;
     assert.notEqual(c.rows[0].start,c.rows[1].start);assert.equal(c.rows[1].start,c.rows[2].start);
     assert.equal(writes,0);assert.equal(external,0);
    }finally{await ctx.close();}
   }
  }
  assert.equal(downloads,24);
  assert((await (await fetch(base+'/__fixture__/state/')).json()).unchanged);
  console.log('Invitation sequence browser: 24 actual archived ICS downloads, 3 viewport profiles and 2 authorized roles each; UID, SEQUENCE 0/1/2, exact archived UTC endpoints, UTF8 folding/escaping, historical file byte-identical before and after revision, archive unchanged, no dispatch.');
 }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs) console.error(logs.slice(-3000));process.exitCode=1;});
