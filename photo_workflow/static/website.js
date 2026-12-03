'use strict';
let websiteCode='',websiteCatalog=[],websiteSelected=new Set(),websiteMode='start',websiteBusy=false;
$('empty-import').textContent='Choose website data';
$('library-import').textContent='Import from website';
$('school-dialog').querySelector('h2 + p').textContent='Connect to avestudio.ro to select classrooms, or choose one or several downloaded ZIPs. Preview schools before importing anything.';
const websiteStartButton=document.createElement('button');websiteStartButton.className='primary website-source-button';websiteStartButton.textContent='Connect to avestudio.ro';
$('choose-school-zips').before(websiteStartButton);websiteStartButton.onclick=()=>openWebsiteWizard('start');
const websiteSyncButton=document.createElement('button');websiteSyncButton.className='secondary website-source-button';websiteSyncButton.textContent='Check avestudio.ro';
$('resync-choose').before(websiteSyncButton);websiteSyncButton.onclick=()=>openWebsiteWizard('resync');
$('resync-open').textContent=$('resync-title').textContent='Sync with avestudio.ro';
$('resync-dialog').querySelector('h2 + p').textContent='Check avestudio.ro for the classrooms in this batch. Pull current data, review what changed, then apply the updates to your saved work.';
$('choose-school-zips').className='secondary';
$('resync-choose').className='secondary';
$('resync-choose').textContent='Offline ZIP fallback';
function openWebsiteWizard(mode) {
  if(websiteBusy)return;websiteMode=mode;websiteSelected=new Set();
  $('website-title').textContent=mode==='resync'?'Choose classrooms to resync':'Choose from avestudio.ro';
  $('website-status').textContent=websiteCode?'Connected in this browser session. Refresh the list to check current website data.':'Create a temporary code in website admin to see the available schools and classrooms.';
  $('website-search').value='';renderWebsiteClasses();$('website-dialog').showModal();
}
function websiteSavedClass(id) {return state.jobs.find(batch=>(batch.classrooms||[]).some(c=>c.id===id));}
function renderWebsiteClasses() {
  const query=libraryText($('website-search').value),session=$('website-session').value;
  const allowed=new Set(websiteMode==='resync'?job.document.classes.map(c=>c.id):websiteCatalog.map(c=>c.id));
  const rows=websiteCatalog.filter(c=>allowed.has(c.id)&&(!session||c.session===session)&&libraryText(`${c.name} ${c.school} ${c.session}`).includes(query));
  const grouped=new Map();
  for(const classroom of rows){const key=classroom.school_id+':'+classroom.session;if(!grouped.has(key))grouped.set(key,[]);grouped.get(key).push(classroom);}
  $('website-filters').hidden=!websiteCatalog.length;
  $('website-classrooms').innerHTML=[...grouped.values()].map(group=>`<details class="website-school" ${grouped.size===1?'open':''}><summary><strong>${esc(group[0].school)}</strong><small>${esc(group[0].session)} · ${group.length} classrooms</small></summary><button class="text-button" data-website-group="${esc(group.filter(c=>websiteMode==='resync'||!websiteSavedClass(c.id)).map(c=>c.id).join(','))}" ${websiteBusy?'disabled':''}>Select / clear these classrooms</button>${group.map(c=>{
    const saved=websiteSavedClass(c.id),unavailable=websiteMode==='start'&&saved;
    return `<div class="website-class"><label><input type="checkbox" data-website-class="${esc(c.id)}" ${websiteSelected.has(c.id)?'checked':''} ${unavailable||websiteBusy?'disabled':''}><span><strong>${esc(c.name)}</strong><small>${c.children} children · ${c.portraits} with recorded portraits${saved?' · Saved locally':''}</small></span></label>${unavailable?`<button class="text-button" data-website-open="${esc(saved.id)}" ${websiteBusy?'disabled':''}>Open saved batch to resync</button>`:''}</div>`;
  }).join('')}</details>`).join('')||(websiteCatalog.length?'<p class="quiet">No classrooms match. A resync only updates classrooms in the current saved batch.</p>':'');
  $('website-classrooms').querySelectorAll('[data-website-class]').forEach(input=>input.onchange=()=>{input.checked?websiteSelected.add(input.dataset.websiteClass):websiteSelected.delete(input.dataset.websiteClass);updateWebsiteSelection();});
  $('website-classrooms').querySelectorAll('[data-website-group]').forEach(button=>button.onclick=()=>{
    const ids=button.dataset.websiteGroup.split(',').filter(Boolean),clear=ids.every(id=>websiteSelected.has(id));
    for(const id of ids)clear?websiteSelected.delete(id):websiteSelected.add(id);renderWebsiteClasses();
  });
  $('website-classrooms').querySelectorAll('[data-website-open]').forEach(button=>button.onclick=guard(async()=>{
    $('website-dialog').close();$('school-dialog').close();await openJob(button.dataset.websiteOpen);openResync();
  }));
  updateWebsiteSelection();
}
function updateWebsiteSelection() {
  const selected=websiteCatalog.filter(c=>websiteSelected.has(c.id));
  $('website-selection').textContent=selected.length?`${selected.length} classrooms · ${selected.reduce((sum,c)=>sum+c.children,0)} children selected. ${websiteMode==='resync'?'Changes are previewed before you apply them.':'Next: inspect schools and choose their photo folders.'}`:'';
  $('website-download').disabled=websiteBusy||!selected.length;
}
async function websiteTask(action) {
  if(websiteBusy)return;websiteBusy=true;$('website-connect').disabled=true;$('website-dialog').querySelector('.dialog-close').disabled=true;renderWebsiteClasses();
  try {await action();}catch(error){$('website-status').textContent=error.message;}
  finally {websiteBusy=false;$('website-connect').disabled=false;$('website-dialog').querySelector('.dialog-close').disabled=false;renderWebsiteClasses();}
}
$('website-connect').onclick=()=>websiteTask(async()=>{
  const code=$('website-code').value.trim()||websiteCode;
  $('website-status').textContent='Reading available schools and classrooms from avestudio.ro…';
  const result=await api('/api/website/catalog',{code});websiteCode=code;websiteCatalog=result.classes;websiteSelected.clear();
  $('website-code').value='';$('website-code').placeholder='Connected · paste a new code when needed';
  const previous=$('website-session').value;
  $('website-session').innerHTML='<option value="">All sessions</option>'+[...new Set(websiteCatalog.map(c=>c.session))].sort().map(value=>`<option value="${esc(value)}">${esc(value)}</option>`).join('');
  if(websiteCatalog.some(c=>c.session===previous))$('website-session').value=previous;
  $('website-status').textContent=`${websiteCatalog.length} classroom${websiteCatalog.length===1?'':'s'} available. Select what to import${websiteMode==='resync'?' or resync':''}. Nothing has been saved locally.`;
});
$('website-download').onclick=()=>websiteTask(async()=>{
  if(!websiteSelected.size)return;
  $('website-status').textContent='Downloading only the selected classrooms and their reference portraits…';
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),300000);
  let response;
  try {
    response=await fetch('/api/website/export',{method:'POST',headers:{'Content-Type':'application/json','X-Workflow-Token':state.token},body:JSON.stringify({code:websiteCode,class_ids:[...websiteSelected]}),signal:controller.signal});
    if(!response.ok){const result=await response.json();throw new Error(result.error||'Website export failed.');}
    const file=new File([await response.blob()],'Selected classrooms from avestudio.ro',{type:'application/zip'});
    $('website-dialog').close();
    if(websiteMode==='resync')await resyncTask(()=>previewResyncFile(file));
    else await wizardTask(()=>inspectSchoolFiles([file]));
  } catch(error) {
    if(error.name==='AbortError')throw new Error('The website download timed out. Select fewer classrooms and try again.');
    throw error;
  } finally {clearTimeout(timer);}
});
$('website-search').oninput=renderWebsiteClasses;$('website-session').onchange=renderWebsiteClasses;
$('website-dialog').addEventListener('cancel',event=>{if(websiteBusy)event.preventDefault();});
