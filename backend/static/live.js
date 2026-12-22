'use strict';
const heartbeat=document.querySelector('#live-heartbeat');
const connection=document.querySelector('#live-connection');
let originalVersion=connection?.dataset.version ? Number(connection.dataset.version) : null;
async function pulse(){
  try{
    if(heartbeat){const res=await fetch(heartbeat.dataset.url,{method:'POST',headers:{'X-CSRFToken':heartbeat.querySelector('[name=csrfmiddlewaretoken]').value},body:new FormData(heartbeat)});if(!res.ok)throw Error('Schriftführung ist abgelaufen oder übernommen. Neu laden und prüfen.');}
    const res=await fetch(connection.dataset.status);if(!res.ok)throw Error('Arbeitskontext oder Verbindung nicht verfügbar.');const status=await res.json();
    if(originalVersion!==null&&status.version!==originalVersion)connection.textContent='Der Sitzungsstand hat sich geändert. Vor weiterer Bearbeitung neu laden; ungesicherte Texte vorher kopieren.';
    else connection.textContent=heartbeat?'Sitzungshoheit aktiv · Verbindung bestätigt':'Ansicht · Verbindung bestätigt';
    if(originalVersion===null)originalVersion=status.version;
  }catch(error){connection.textContent='Verbindung unterbrochen oder Sitzungshoheit geändert. Ungesicherte Texte erhalten und aktuellen Stand prüfen.';}
}
if(connection){pulse();setInterval(pulse,30000);}
for(const form of document.querySelectorAll('form[method=post]'))form.addEventListener('submit',()=>{const id=form.querySelector('[name=event_id]');if(id&&crypto.randomUUID)id.value=crypto.randomUUID();});

// Prevent accidental double submissions and require an explicit end confirmation.
for(const form of document.querySelectorAll('form[method=post]')){
  form.addEventListener('submit',event=>{
    const submitter=event.submitter;
    if(submitter?.dataset.confirmAbort==="true" && !window.confirm("Abstimmung wirklich abbrechen? Dieser Versuch wird nicht gewertet.")){event.preventDefault();return;}
    if(submitter?.dataset.confirmLiveEnd==='true'&&!window.confirm('Sitzung wirklich endgültig beenden? Die Livebearbeitung kann danach nicht fortgesetzt werden.')){
      event.preventDefault();return;
    }
    if(form.dataset.submitting==='true'){event.preventDefault();return;}
    form.dataset.submitting='true';
    if(submitter)submitter.setAttribute('aria-disabled','true');
  });
}

// A TOP change or a separate attendance form must not silently discard the note.
const noteField = document.querySelector('#live-current textarea[name="markdown"]');
if (noteField) {
  let saving = false;
  noteField.form.addEventListener('submit', event => { saving = !event.defaultPrevented; });
  window.addEventListener('pageshow', () => { saving = false; });
  window.addEventListener('beforeunload', event => {
    if (!saving && noteField.value !== noteField.defaultValue) {
      event.preventDefault();
      event.returnValue = true;
    }
  });
}
