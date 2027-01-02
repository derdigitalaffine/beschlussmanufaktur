/* Real synthetic import preview file selection and confirmed harmless records. */
const assert=require('node:assert/strict');
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const base='http://127.0.0.1:8826';
const server=spawn(process.env.TEST_PYTHON||'python',['tests/import_preview_fixture.py'],{stdio:['ignore','pipe','pipe']});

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
    const section=document.querySelector('.bm-task-grid');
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
 let browser;let uploads=0,applied=0,nativeBlocks=0,conflicts=0;
 try{
  const d=await ready();browser=await chromium.launch();
  async function store(org){
   const all=await(await fetch(base+'/__fixture__/state/')).json();
   assert.equal(all.invites,0);assert.equal(all.dispatches,0);assert.equal(all.users,3);assert.equal(all.memberships,3);
   return all.rows.find(x=>x.org===org);
  }
  for(const [i,[width,js,touch,enlarged]] of [[320,false,true,true],[390,true,true,true],[1280,true,false,false]].entries()){
   const c=d.cases[i];const ctx=await browser.newContext({javaScriptEnabled:js,hasTouch:touch,viewport:{width,height:900}});
   await ctx.addCookies([{name:c.cookieName,value:c.cookieValue,url:base,httpOnly:true,sameSite:'Strict'}]);
   try{
    const p=await ctx.newPage();let writes=0,external=0;
    p.on('request',req=>{if(req.method()==='POST')writes++;if(!req.url().startsWith(base+'/'))external++;});
    const fixtures=[
     {kind:'registry',effective:'registry',source:'kind,name,starts_on,ends_on,details\ncommittee,Rat Müller,,,"Mehrzeilige\nBeschreibung & Inhalt"\ncommittee,Rat Zweiter,,,\n',ids:['Rat Müller','Rat Zweiter'],label:'Gremien und Stammdaten',fields:['Stammdatenart','Bezeichnung','Gültig ab','Gültig bis','Beschreibung']},
     {kind:'people',effective:'people',source:'name,email,function,faction\nPerson Ä,,Fiktive Aufgabe,\n',ids:['Person Ä'],label:'Personenprofile',fields:['Name','E-Mail','Funktion','Fraktion']},
     {kind:'more_rubin_people',effective:'people',source:'Vorname;Nachname;E-Mail\nTest;Übersicht;\n',ids:['Test Übersicht'],label:'Personenprofile',fields:['Name','E-Mail','Funktion','Fraktion']},
     {kind:'accounts',effective:'accounts',source:'email,role,starts_at,ends_at\ninvite@example.invalid,member,2026-01-01T00:00:00+00:00,\n',ids:['invite@example.invalid'],label:'Konten/Rollen als Einladungen',fields:['E-Mail','Rolle','Rollenbeginn','Rollenende']}
    ];
    async function actualPost(button,status){
     const result=p.waitForResponse(r=>r.request().method()==='POST'&&r.url().startsWith(base+'/'));
     const nav=p.waitForNavigation();await activate(button,touch);assert.equal((await result).status(),status);await nav;
    }
    const confirm=p.locator('input[name=confirm]'),submit=p.getByRole('button',{name:'Geprüfte Daten übernehmen'});
    async function upload(f){
     await open(p,d.url);await reflow(p,width,enlarged);
     await p.locator('select[name=kind]').selectOption(f.kind);
     await p.locator('input[type=file]').setInputFiles({name:'synthetisch.csv',mimeType:'text/csv',buffer:Buffer.from(f.source,'utf8')});
     await actualPost(p.getByRole('button',{name:'Vorschau erstellen'}),302);
     uploads++;const path=new URL(p.url()).pathname;const id=path.split('/').filter(Boolean).at(-1);
     assert.equal(await p.locator('#import-title').innerText(),'Vorschau: '+f.label);
     const rows=p.locator('.bm-import-row');assert.equal(await rows.count(),f.ids.length);
     for(const [n,identity] of f.ids.entries()){
      const item=rows.nth(n),summary=item.locator('summary');
      assert.match(await summary.innerText(),new RegExp('Datensatz '+(n+1)+' · Prüfzeile '+(n+2)+': '+identity.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')));
      if(n===0){await keyboardFocus(p,summary);await p.keyboard.press('Enter');}else await activate(summary,touch);
      assert(await item.evaluate(e=>e.open));assert.deepEqual(await item.locator('dt').allTextContents(),f.fields);
      assert((await item.innerText()).includes('Nicht angegeben'));
     }
     if(f.kind==='registry'&&f.ids[0]==='Rat Müller')assert.equal((await rows.first().locator('dd').last().textContent()).trim(),'Mehrzeilige\nBeschreibung & Inhalt');
     assert.equal(await p.locator('section[aria-labelledby=import-title] time').count(),1);assert.equal(await confirm.isChecked(),false);
     assert.match(await p.locator('.bm-import-confirm').innerText(),f.kind==='accounts'?/Versand beauftragt werden/:/keine Einladungen erstellt/);
     await reflow(p,width,enlarged);
     const batch=(await store(c.org)).batches.find(b=>b.id===id);assert.deepEqual([batch.kind,batch.applied,batch.rows,batch.audits],[f.effective,false,f.ids.length,0]);
     return {path,id};
    }
    async function guard(){
     assert.equal(await confirm.isChecked(),false);let before=writes;
     await activate(submit,touch);assert.equal(writes,before);
     assert(await confirm.evaluate(e=>e.validity.valueMissing&&!e.validity.valid));nativeBlocks++;
    }
    async function accept(batch){
     await confirm.check();await actualPost(submit,302);applied++;
     assert.match(await p.locator('.bm-task-success').innerText(),/Übernommen am/);
     assert.equal(await p.locator('input[name=confirm]').count(),0);
     assert.match(await p.locator('.bm-task-success').innerText(),/keine Einladungen erstellt/);
     const value=(await store(c.org)).batches.find(b=>b.id===batch.id);assert(value.applied&&value.audits===1);
     await reflow(p,width,enlarged);
    }
    for(const f of fixtures){
     let before=await store(c.org);const batch=await upload(f);
     let staged=await store(c.org);assert.deepEqual(staged.registry,before.registry);assert.deepEqual(staged.people,before.people);
     await guard();
     await activate(p.getByRole('link',{name:'Andere CSV-Datei auswählen'}),touch);await p.waitForURL(base+d.url);
     assert.equal((await store(c.org)).batches.find(b=>b.id===batch.id).applied,false);
     await open(p,batch.path);assert.equal(await p.locator('.bm-import-row').count(),f.ids.length);
     if(f.kind==='accounts'){await guard();continue;}
     await accept(batch);
    }
    const duplicate={...fixtures[0],source:'kind,name,starts_on,ends_on,details\ncommittee,Unveränderte Zeile,,,\ncommittee,Spätere Dublette,,,\n',ids:['Unveränderte Zeile','Spätere Dublette']};
    const stale=await upload(duplicate);
    const fresh={...fixtures[0],source:'kind,name,starts_on,ends_on,details\ncommittee,Spätere Dublette,,,\n',ids:['Spätere Dublette']};
    const latest=await upload(fresh);await accept(latest);
    const storedBefore=await store(c.org);await open(p,stale.path);await confirm.check();await actualPost(submit,200);conflicts++;
    assert.match(await p.getByRole('alert').innerText(),/Zeile 3: Stammdatendublette/);
    assert.equal(await p.locator('.bm-import-row').count(),2);
    assert.deepEqual(await store(c.org),storedBefore);
    assert(!storedBefore.registry.includes('Unveränderte Zeile'));assert(storedBefore.registry.includes('Spätere Dublette'));
    assert.equal(storedBefore.registry.length,3);assert.deepEqual([...storedBefore.people].sort(),['Person Ä','Test Übersicht'].sort());
    assert.equal(external,0);
   }finally{await ctx.close();}
  }
  assert.equal(uploads,18);assert.equal(applied,12);assert.equal(nativeBlocks,15);assert.equal(conflicts,3);
  console.log('Import preview browser: 18 genuine CSV uploads (four variants + concurrent duplicate), 12 confirmed harmless applies, 15 native confirmation blocks, 3 rejected stale previews with exact row and no partial writes; account invitations preview only, no invites or dispatch; real 3 viewport profiles and focus/reflow.');
 }finally{if(browser)await browser.close();server.kill();}
})().catch(err=>{console.error(err.stack||err.message);if(logs) console.error(logs.slice(-3000));process.exitCode=1;});
