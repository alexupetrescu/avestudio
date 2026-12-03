'use strict';
let schoolReviewView='classrooms', schoolZipFiles=[], detectedSchools=[], wizardTarget=null, wizardBusy=false;
let folderBrowserSchool=null, folderBrowserResult=null, folderBrowseRequest=0;
const assignmentApproved=(asset,childId)=>asset.review==='approved'||(asset.approved_child_ids||[]).includes(childId);
const reviewable=asset=>!asset.blocked&&!asset.error&&asset.review!=='rejected';
const deliveryNeeded=(asset,childId)=>!asset.delivery_child_ids||asset.delivery_child_ids.includes(childId);
const requirementRoleOrder=['photo','calendar','card_1','card_3','retro','keyring','magnet','puzzle','other'];
function missingDesigns(childId) {
  return (job.child_requirements?.[childId]?.roles||[]).filter(row=>row.missing&&['calendar','card_1','card_3'].includes(row.role));
}
function childRequirementsText(childId,approvalText) {
  const summary=job.child_requirements?.[childId];
  if(!summary)return `<small>${esc(approvalText)}</small>`;
  const rows=[...summary.roles].sort((a,b)=>requirementRoleOrder.indexOf(a.role)-requirementRoleOrder.indexOf(b.role));
  const label=role=>role==='photo'?'Photos':roleNames[role]||role;
  const needed=rows.filter(row=>row.copies).map(row=>`${label(row.role)} ×${row.copies}${row.photo_source?' (photo)':''}`).join(' · ');
  const added=rows.filter(row=>row.required&&!row.photo_source).map(row=>`<span class="${row.missing?'requirement-missing':''}">${esc(label(row.role))}: ${row.files}${row.missing?' (missing)':''}</span>`).concat(rows.filter(row=>row.photo_source&&row.missing).map(row=>`<span class="requirement-missing">${esc(label(row.role))}: needs a photo</span>`),summary.not_ordered?.length?[`Not ordered: ${summary.not_ordered.length} designs`]:[]).join(' · ')||'None';
  return `<small class="child-print-needs" title="Print quantities are copies. One JPEG can supply multiple printed copies.">${needed?'Print copies: '+esc(needed):summary.has_orders?'Print recipe needed':'No print order'}${summary.unconfigured.length?` <span class="requirement-missing">Recipe needed: ${esc(summary.unconfigured.join(', '))}</span>`:''}</small><small class="child-file-counts">Added files: ${added}${approvalText?` · <span>${esc(approvalText)}</span>`:''}</small>`;
}

function setSchoolReviewView(view) {
  schoolReviewView=view;
  $('classroom-review').hidden=view!=='classrooms';$('file-review').hidden=!['unsorted','files'].includes(view);
  $('assignment-board').hidden=view!=='assign';
  $('unsorted-guidance').hidden=view!=='unsorted';
  for(const name of ['classrooms','unsorted','assign','files'])$(`view-${name}`).setAttribute('aria-pressed',String(view===name));
  if(view==='unsorted'){$('review-filter').value='all';$('child-filter').value='all';$('role-filter').value='all';$('search').value='';page=0;}
  if(job){renderGrid();renderClassroomReview();}
}
function scopeAssets(scope) {return job.assets.filter(a=>reviewable(a)&&a.assigned.some(id=>scope.has(id)&&deliveryNeeded(a,id)));}
function childNeedsApproval(childId) {
  return job.assets.some(a=>reviewable(a)&&a.assigned.includes(childId)&&deliveryNeeded(a,childId)&&!assignmentApproved(a,childId));
}
async function saveSiblingSetting(childId,value) {
  if(busy())return;
  const identifier=job.id;
  const preview=await api(`/api/jobs/${identifier}/print-plan`);
  await api(`/api/jobs/${identifier}/print-choices`,{mode:'siblings',child_id:childId,with_sibling:value,revision:preview.choices.revision});
  if(job?.id!==identifier)return;
  await refresh();
  notice(value?'Cu frate/soră saved. Check a reference showing both siblings before matching. Print quantities are unchanged.':'Sibling setting cleared. Existing assignments and print quantities were kept.');
}
function childContactMarkup(assets,childId,notOrdered=false) {
  return assets.map(asset=>`<figure class="child-contact-image ${assignmentApproved(asset,childId)?'assignment-approved':''}"><button data-open-file="${esc(asset.id)}" title="Open assignment and file details">${asset.error?'<span>Image needs attention</span>':`<img loading="lazy" src="/api/jobs/${job.id}/preview/${asset.id}" alt="${esc(asset.name)}">`}<span>${esc(roleNames[asset.role])}${notOrdered?' · Not ordered':''}</span></button><figcaption title="${esc(asset.path)}">${esc(asset.name)}</figcaption>${!notOrdered&&designMatchExplanation(asset)?`<p class="design-assignment-note">${esc(designMatchExplanation(asset))}</p>`:''}<button class="remove-association" data-remove-asset="${esc(asset.id)}" data-remove-child="${esc(childId)}" ${busy()?'disabled':''}>Not this child</button></figure>`).join('');
}
async function approveSchoolScope(classId,childId) {
  const jobId=job.id;
  const scope=new Set(job.document.children.filter(c=>childId?c.id===childId:c.class_id===classId).map(c=>c.id));
  const assets=scopeAssets(scope);
  await api(`/api/jobs/${jobId}/approve-scope`,{class_id:classId,child_id:childId,items:assets.map(a=>({id:a.id,revision:a.review_revision}))});
  if(job?.id!==jobId)return;
  await refresh();
  if(job?.id!==jobId||currentView!=='workspace'||tab!=='review'||schoolReviewView!=='classrooms'||$('review-classroom').value!==classId)return;
  const cards=[...$('classroom-children').querySelectorAll('details[data-child]')];
  let next;
  if(childId) {
    const roster=job.document.children.filter(c=>c.class_id===classId),index=roster.findIndex(c=>c.id===childId);
    next=[...roster.slice(index+1),...roster.slice(0,index)].find(c=>childNeedsApproval(c.id));
  }
  cards.forEach(el=>{el.open=el.dataset.child===next?.id;});
  if(childId) {
    const target=cards.find(el=>el.dataset.child===(next?.id||childId));
    target?.querySelector('summary').focus({preventScroll:true});
    target?.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'start'});
  }
  notice(!childId?'Classroom assignments approved. Check the school’s unsorted images before delivery.':next?`This child’s assigned images are approved. Next: ${next.name}.`:'This child’s assigned images are approved. No assigned delivery images need approval in this classroom. Check missing images and Unsorted images before delivery.');
}
function renderClassroomReview() {
  if(!job)return;
  const select=$('review-classroom'),previous=select.value;
  select.innerHTML=job.document.classes.map(c=>`<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('');
  if(classes[previous])select.value=previous;
  const classId=select.value,roster=job.document.children.filter(c=>c.class_id===classId);
  const eligible=job.assets.filter(a=>!a.blocked),unsorted=eligible.filter(a=>a.review!=='rejected'&&(!a.assigned.length||a.error));
  const notProcessed=eligible.filter(a=>a.review!=='rejected'&&!a.error&&!a.suggestion_model).length;
  $('view-unsorted').textContent=`Unsorted images (${unsorted.length})`;
  const missing=roster.filter(c=>!job.assets.some(a=>reviewable(a)&&a.assigned.includes(c.id)&&deliveryNeeded(a,c.id)));
  const pending=roster.filter(c=>childNeedsApproval(c.id));
  const missingLayouts=roster.filter(c=>missingDesigns(c.id).length);
  const candidates=scopeAssets(new Set(roster.map(c=>c.id)));
  $('classroom-review-summary').textContent=`${roster.length} children · ${pending.length} need approval · ${missing.length} without images · ${missingLayouts.length} missing ordered calendars/cards · ${notProcessed} school images not matched yet`;
  $('approve-classroom').disabled=busy()||job.config.matching_stale||!candidates.length||!pending.length;
  const open=Object.fromEntries([...$('classroom-children').querySelectorAll('details[data-child]')].map(el=>[el.dataset.child,el.open]));
  $('classroom-children').innerHTML=roster.map(child=>{
    const assets=job.assets.filter(a=>!a.blocked&&a.review!=='rejected'&&a.assigned.includes(child.id));
    const needed=assets.filter(a=>deliveryNeeded(a,child.id)),extras=assets.filter(a=>!deliveryNeeded(a,child.id));
    const approved=needed.length&&needed.every(a=>!a.error&&assignmentApproved(a,child.id));
    return `<details class="classroom-child ${approved?'child-approved':''} ${missingDesigns(child.id).length?'child-missing-designs':''}" data-child="${esc(child.id)}" ${(open[child.id]??!approved)?'open':''}><summary>${referenceURL(child.id)?`<img class="child-review-reference" src="${referenceURL(child.id)}" alt="Reference portrait">`:'<span class="child-review-reference">?</span>'}<span class="child-summary-text"><strong>${esc(child.name)}</strong>${childRequirementsText(child.id,approved?'Delivery images approved':needed.length?'Check delivery images':'No delivery images assigned')}</span></summary><div class="classroom-child-tools"><span class="quiet">${esc(child.orders.map(o=>o.code+' ×'+o.quantity).join(' · ')||'No print order')}</span><div class="child-review-actions"><button class="secondary" data-add-child-photos="${esc(child.id)}" ${busy()?'disabled':''}>Add photos</button><button class="secondary" data-approve-child="${esc(child.id)}" ${busy()||job.config.matching_stale||!needed.some(a=>reviewable(a)&&!assignmentApproved(a,child.id))?'disabled':''}>Approve this child</button></div></div><div class="child-contact-sheet">${childContactMarkup(needed,child.id)||`<div class="child-empty-images"><p>No delivery images assigned yet. Choose this child’s photos from the school’s unsorted images.</p><button class="secondary" data-add-child-photos="${esc(child.id)}" ${busy()?'disabled':''}>Choose from unsorted</button></div>`}</div>${extras.length?`<details class="not-ordered-designs"><summary>Not ordered — ${extras.length} design${extras.length===1?'':'s'}</summary><p>Saved identity matches. These designs are excluded from delivery and need no approval for this order.</p><div class="child-contact-sheet">${childContactMarkup(extras,child.id,true)}</div></details>`:''}</details>`;
  }).join('');
  $('classroom-children').querySelectorAll('[data-open-file]').forEach(button=>button.onclick=()=>openReview(button.dataset.openFile));
  $('classroom-children').querySelectorAll('[data-approve-child]').forEach(button=>button.onclick=guard(()=>approveSchoolScope(classId,button.dataset.approveChild)));
  $('classroom-children').querySelectorAll('details[data-child]').forEach(card=>{
    const label=document.createElement('label');label.className='child-sibling-setting';
    label.innerHTML=`<input type="checkbox" ${job.sibling_settings?.[card.dataset.child]?'checked':''} ${busy()?'disabled':''}> Cu frate/soră`;
    label.title='One shared package and digital album; prefer a calendar showing both siblings.';
    label.querySelector('input').onchange=guard(async event=>{event.target.disabled=true;try{await saveSiblingSetting(card.dataset.child,event.target.checked);}catch(error){event.target.disabled=false;event.target.checked=!event.target.checked;throw error;}});
    card.querySelector('.classroom-child-tools').prepend(label);
  });
  $('classroom-children').querySelectorAll('[data-add-child-photos]').forEach(button=>button.onclick=guard(()=>openChildPhotoPicker(button.dataset.addChildPhotos)));
  $('classroom-children').querySelectorAll('[data-remove-asset]').forEach(button=>button.onclick=guard(async()=>{
    const asset=job.assets.find(a=>a.id===button.dataset.removeAsset);
    await api(`/api/jobs/${job.id}/remove-child/${asset.id}`,{child_id:button.dataset.removeChild,revision:asset.review_revision});
    await refresh();notice('Assignment removed. Images without a child now appear under Unsorted images.');
  }));
  if(schoolReviewView==='assign'&&typeof renderAssignmentBoard==='function')renderAssignmentBoard();
}
$('view-classrooms').onclick=()=>setSchoolReviewView('classrooms');
$('view-unsorted').onclick=()=>setSchoolReviewView('unsorted');
$('view-assign').onclick=()=>setSchoolReviewView('assign');
$('view-files').onclick=()=>setSchoolReviewView('files');
$('review-classroom').onchange=()=>{$('classroom-children').innerHTML='';renderClassroomReview();};
$('approve-classroom').onclick=guard(()=>approveSchoolScope($('review-classroom').value));
$('process-school').onclick=guard(async()=>{await api(`/api/jobs/${job.id}/process`,{});await refresh();});
$('recheck-designs').onclick=guard(async()=>{await api(`/api/jobs/${job.id}/recheck_designs`,{});await refresh();});
const oldShowPilot=$('show-pilot').onclick;
$('show-pilot').onclick=()=>{setSchoolReviewView('files');oldShowPilot();};

function openSchoolWizard(target=null) {
  wizardTarget=target;schoolZipFiles=[];detectedSchools=[];
  $('school-zips').value='';$('school-zip-list').textContent='';$('school-import-status').textContent='';
  renderDetectedSchools();$('school-dialog').showModal();
}
function renderDetectedSchools() {
  $('detected-schools').innerHTML=detectedSchools.map((school,index)=>`<article class="detected-school"><label class="detected-school-title"><input type="checkbox" data-select-school="${index}" ${school.selected?'checked':''}><strong>${esc(school.name)}</strong></label><p>${school.classes.length} classrooms · ${school.classes.reduce((n,c)=>n+c.children,0)} children</p><p class="quiet">${esc(school.classes.map(c=>c.name+' · '+c.session).join(' / '))}</p><div class="school-folder-choice"><span>${esc(school.folder?.path||'Choose the folder containing this school’s edited photos, calendars and cards.')}</span><button class="secondary" data-pick-school="${index}" ${wizardBusy?'disabled':''}>Browse folders</button></div><div class="school-folder-manual"><input type="text" data-folder-path="${index}" aria-label="Folder path for ${esc(school.name)}" value="${esc(school.pathDraft||school.folder?.path||'')}" placeholder="Or paste the folder path from Explorer"><button class="secondary" data-use-path="${index}" ${wizardBusy?'disabled':''}>Use folder path</button></div></article>`).join('');
  $('detected-schools').querySelectorAll('[data-select-school]').forEach(input=>input.onchange=()=>{detectedSchools[Number(input.dataset.selectSchool)].selected=input.checked;updateWizardActions();});
  $('detected-schools').querySelectorAll('[data-folder-path]').forEach(input=>input.oninput=()=>{detectedSchools[Number(input.dataset.folderPath)].pathDraft=input.value;updateWizardActions();});
  $('detected-schools').querySelectorAll('[data-pick-school]').forEach(button=>button.onclick=()=>{
    if(wizardBusy)return;folderBrowserSchool=Number(button.dataset.pickSchool);folderBrowserResult=null;
    $('school-folder-list').replaceChildren();$('school-folder-location').value='';$('school-folder-filter').value='';
    $('school-folder-title').textContent='Choose photo folder · '+detectedSchools[folderBrowserSchool].name;
    $('school-folder-dialog').showModal();browseSchoolFolders('');
  });
  $('detected-schools').querySelectorAll('[data-use-path]').forEach(button=>button.onclick=()=>selectSchoolFolder(Number(button.dataset.usePath),detectedSchools[Number(button.dataset.usePath)].pathDraft));
  $('detected-schools').querySelectorAll('[data-folder-path]').forEach(input=>input.onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();selectSchoolFolder(Number(input.dataset.folderPath),input.value);}});
  updateWizardActions();
}
async function folderHostRequest(endpoint,payload,timeout=15000) {
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),timeout);
  try {
    const appState=await fetch('/api/state',{signal:controller.signal});
    if(!appState.ok)throw new Error('Photo Desk is restarting. Wait a moment, then retry.');
    state=await appState.json();
    const response=await fetch('http://127.0.0.1:8786/'+endpoint,{method:'POST',headers:{'Content-Type':'application/json','X-Workflow-Token':state.token},body:JSON.stringify(payload),signal:controller.signal});
    const result=await response.json();if(!response.ok)throw new Error(result.error||'Folder request failed.');
    return result;
  } catch(error) {
    if(error.name==='AbortError')throw new Error('The folder request timed out. Your path is kept; try again or choose another folder.');
    if(error instanceof TypeError)throw new Error('The local folder helper is unavailable. Run photo_workflow/start.ps1, then retry.');
    throw error;
  } finally {clearTimeout(timer);}
}
async function selectSchoolFolder(index,path) {
  return wizardTask(async()=>{
    if(!path?.trim())throw new Error('Paste a school folder path first, or use Browse folders.');
    detectedSchools[index].pathDraft=path;detectedSchools[index].folder=null;
    $('school-import-status').textContent='Attaching the selected school folder, read-only…';
    const result=await folderHostRequest('choose-folder',{path},90000);
    state=await api('/api/state');renderJobs();
    detectedSchools[index].folder=result;detectedSchools[index].pathDraft=result.path;
    $('school-import-status').textContent='School folder selected. Original JPEGs stay read-only.';
  });
}
function renderSchoolFolderList() {
  const query=$('school-folder-filter').value.toLocaleLowerCase();
  const rows=(folderBrowserResult?.folders||[]).filter(row=>row.name.toLocaleLowerCase().includes(query));
  $('school-folder-list').innerHTML=rows.map(row=>`<button class="school-folder-entry" data-browse-path="${esc(row.path)}">▸ ${esc(row.name)}</button>`).join('')||'<p class="quiet">No subfolders here. You can select the current folder.</p>';
  $('school-folder-list').querySelectorAll('[data-browse-path]').forEach(button=>button.onclick=()=>browseSchoolFolders(button.dataset.browsePath));
}
async function browseSchoolFolders(path) {
  const request=++folderBrowseRequest;
  $('school-folder-status').textContent='Loading folders…';$('school-folder-select').disabled=true;
  try {
    const result=await folderHostRequest('browse-folders',{path});
    if(request!==folderBrowseRequest)return;
    folderBrowserResult=result;$('school-folder-location').value=result.path;$('school-folder-filter').value='';
    $('school-folder-parent').disabled=result.parent===null;
    $('school-folder-select').disabled=!result.path;
    $('school-folder-status').textContent=result.path||'Choose a drive';renderSchoolFolderList();
  } catch(error) {
    if(request!==folderBrowseRequest)return;
    $('school-folder-status').textContent=error.message;
    $('school-folder-select').disabled=!folderBrowserResult?.path;
  }
}
$('school-folder-drives').onclick=()=>browseSchoolFolders('');
$('school-folder-parent').onclick=()=>browseSchoolFolders(folderBrowserResult?.parent||'');
$('school-folder-go').onclick=()=>browseSchoolFolders($('school-folder-location').value);
$('school-folder-location').onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();browseSchoolFolders(event.currentTarget.value);}};
$('school-folder-filter').oninput=renderSchoolFolderList;
$('school-folder-select').onclick=()=>{
  if(!folderBrowserResult?.path)return;
  const index=folderBrowserSchool,path=folderBrowserResult.path;$('school-folder-dialog').close();selectSchoolFolder(index,path);
};
$('school-folder-dialog').addEventListener('close',()=>{folderBrowseRequest++;});
function updateWizardActions() {
  const selected=detectedSchools.filter(s=>s.selected),ready=selected.length&&selected.every(s=>s.folder&&(s.pathDraft===undefined||s.pathDraft===s.folder.path));
  $('create-schools').disabled=$('create-and-process').disabled=wizardBusy||!ready;
  $('choose-school-zips').disabled=wizardBusy;
}
async function wizardTask(task) {
  if(wizardBusy)return;wizardBusy=true;updateWizardActions();
  try {await task();}catch(error){$('school-import-status').textContent=error.message;}
  finally {wizardBusy=false;renderDetectedSchools();}
}
$('import').onclick=$('empty-import').onclick=$('library-import').onclick=()=>openSchoolWizard();
$('add-classrooms').onclick=()=>openSchoolWizard(job.id);
$('choose-school-zips').onclick=()=>{$('school-zips').value='';$('school-zips').click();};
async function inspectSchoolFiles(files) {
  schoolZipFiles=[...files];detectedSchools=[];
  if(!schoolZipFiles.length)return;
  for(let index=0;index<schoolZipFiles.length;index++) {
    $('school-import-status').textContent=`Inspecting ZIP ${index+1} of ${schoolZipFiles.length}…`;
    const result=await api('/api/inspect',schoolZipFiles[index],true);
    for(const classroom of result.classes) {
      const schoolId=String(classroom.school_id);
      let school=detectedSchools.find(s=>s.id===schoolId);
      if(!school){school={id:schoolId,name:classroom.school,classes:[],files:new Set(),selected:true,folder:null};detectedSchools.push(school);}
      if(!school.classes.some(c=>c.id===classroom.id))school.classes.push(classroom);
      school.files.add(index);
      if(wizardTarget&&job?.document.classes.some(c=>String(c.school_id)===schoolId)&&job.config.source_label)school.folder={dataset:job.config.dataset,path:job.config.source_label};
    }
  }
  $('school-zip-list').textContent=schoolZipFiles.map(f=>f.name).join(' · ');
  $('school-import-status').textContent='Select the schools you want and choose a JPEG folder for each. Nothing has been imported yet.';
}
$('school-zips').onchange=()=>wizardTask(()=>inspectSchoolFiles($('school-zips').files));
async function createSchoolBatches(process) {
  const identifiers=[];
  for(const school of detectedSchools.filter(s=>s.selected)) {
    let target=wizardTarget&&job?.document.classes.some(c=>String(c.school_id)===school.id)?wizardTarget:null;
    for(const index of school.files) {
      $('school-import-status').textContent=`Importing ${school.name}…`;
      const result=await api((target?`/api/jobs/${target}/import`:'/api/import')+'?school='+encodeURIComponent(school.id),schoolZipFiles[index],true);
      target=result.id;
    }
    await api(`/api/jobs/${target}/configure`,{dataset:school.folder.dataset,source_label:school.folder.path});
    identifiers.push(target);
  }
  if(process)await api('/api/process-schools',{ids:identifiers});
  state=await api('/api/state');$('school-dialog').close();tab=process?'review':'setup';
  if(identifiers.length===1)await openJob(identifiers[0]);else showLibrary();
  notice(process?'Schools queued. References are checked first; recognition then runs on each school folder.':'School batches imported. Check references or choose Process this school when ready.');
}
$('create-schools').onclick=()=>wizardTask(()=>createSchoolBatches(false));
$('create-and-process').onclick=()=>wizardTask(()=>createSchoolBatches(true));
// Folder selection is per school; container-relative paths are no longer user inputs.
$('dataset').closest('.inline').hidden=true;
document.querySelector('label[for="dataset"]').hidden=true;
const changeFolderButton=document.createElement('button');changeFolderButton.className='secondary full';changeFolderButton.textContent='Choose classrooms and photo folder';changeFolderButton.onclick=()=>openSchoolWizard(job?.id);
$('scan').before(changeFolderButton);
if(job)renderClassroomReview();
