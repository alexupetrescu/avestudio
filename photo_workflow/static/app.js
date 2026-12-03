'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const roleNames = {photo:'Photo',calendar:'Calendar',card_1:'Card 1',card_3:'Card 3',retro:'Retro',keyring:'Keyring',magnet:'Magnet',puzzle:'Puzzle',other:'Other',excluded:'Excluded'};
let state = null, job = null, tab = 'setup', page = 0, pollTimer = null, draftRecipes = {};
let children = {}, classes = {}, references = {};
let importTarget=null, referenceChild=null, referencePage=0;
let referenceUploadPending=false, referenceDragDepth=0;
let currentView='library', libraryPage=0;
const busy = () => job && ['running','queued'].includes(job.status);
function notice(message, error=false) { $('notice').textContent=message; $('notice').classList.toggle('error',error); $('notice').hidden=!message; }
async function api(path, body, raw=false) {
  const options = body === undefined ? {} : {method:'POST',headers:{'X-Workflow-Token':state.token,'Content-Type':raw?'application/octet-stream':'application/json'},body:raw?body:JSON.stringify(body)};
  const response = await fetch(path,options);
  const value = await response.json();
  if(!response.ok) throw new Error(value.error || 'The operation failed.');
  return value;
}
function guard(fn) { return async (...args) => {try{notice('');await fn(...args);}catch(error){notice(error.message,true);}}; }
function designMatchExplanation(asset) {
  const kind=asset.assignment_source?.kind;
  if(kind==='approved-photo-filename')return 'Linked to a confirmed source photo; check this design before approving.';
  if(kind==='approved-photo-examples')return 'Suggested using confirmed photos of this child; check before approving.';
  if(kind==='conflicting-source-evidence')return 'The source filename and face result disagree. Assign this design manually.';
  return '';
}
function printSourceRole(product) {return product.source_role||(['retro','magnet'].includes(product.role)?'photo':product.role);}
function printProductLabel(product) {
  if(product.role==='retro'&&printSourceRole(product)==='photo')return 'Retro 10×12 · ordinary photo';
  if(product.role==='magnet'&&printSourceRole(product)==='photo')return 'Magnet 7×7 · ordinary photo';
  return product.product.replaceAll('_',' ');
}
async function init() {
  state=await api('/api/state'); renderJobs();
  $('input-root').textContent=state.input;
  const requested=location.hash.startsWith('#batch/')?location.hash.slice(7):null;
  if(requested&&state.jobs.some(item=>item.id===requested))await openJob(requested);
  else showLibrary(false);
}
function renderJobs() {
  const previous=job?.id||localStorage.getItem('ave-photo-desk-job');
  const current=state.jobs.find(item=>item.id===previous);
  $('jobs').innerHTML=`<button class="job-button ${currentView==='library'?'active':''}" id="library-nav">Classroom library<small>All schools and sessions</small></button>`+(current?`<div class="sidebar-label current-work-label">CURRENT BATCH</div><button class="job-button ${currentView==='workspace'?'active':''}" data-job="${esc(current.id)}">${esc(current.name)}<small>${esc(current.school)}</small><small>${current.classes} classrooms · ${current.children} children</small></button>`:'');
  $('library-nav').onclick=()=>showLibrary();
  $('jobs').querySelectorAll('[data-job]').forEach(button=>button.onclick=guard(()=>openJob(button.dataset.job)));
}
function showLibrary(updateHash=true) {
  clearTimeout(pollTimer);currentView='library';
  $('workspace').hidden=true;$('library').hidden=!state.jobs.length;$('empty').hidden=!!state.jobs.length;
  if(updateHash&&location.hash!=='#library')location.hash='library';
  renderJobs();renderLibrary();scheduleLibraryPoll();
}
function classroomLibrary() {
  const grouped=new Map();
  for(const batch of state.jobs)for(const classroom of batch.classrooms||[]) {
    if(!grouped.has(classroom.id))grouped.set(classroom.id,{...classroom,versions:[]});
    grouped.get(classroom.id).versions.push(batch);
  }
  return [...grouped.values()];
}
const libraryText=value=>String(value).normalize('NFD').replace(/\p{Diacritic}/gu,'').toLocaleLowerCase();
function renderLibrary() {
  const classrooms=classroomLibrary();
  const fillFilter=(id,values,label)=>{
    const previous=$(id).value;
    $(id).innerHTML=`<option value="">${label}</option>`+[...new Set(values)].sort((a,b)=>a.localeCompare(b)).map(value=>`<option value="${esc(value)}">${esc(value)}</option>`).join('');
    if(values.includes(previous))$(id).value=previous;
  };
  fillFilter('library-school',classrooms.map(c=>c.school),'All schools');fillFilter('library-session',classrooms.map(c=>c.session),'All sessions');
  $('library-stats').innerHTML=[[classrooms.length,'Imported classrooms'],[new Set(classrooms.map(c=>c.school)).size,'Schools'],[new Set(classrooms.map(c=>c.session)).size,'Sessions'],[state.jobs.length,'Saved batches']].map(([number,label])=>`<div class="stat"><strong>${number}</strong><span>${label}</span></div>`).join('');
  const query=libraryText($('library-search').value),school=$('library-school').value,session=$('library-session').value,sort=$('library-sort').value;
  const results=classrooms.filter(c=>(!school||c.school===school)&&(!session||c.session===session)&&libraryText(`${c.name} ${c.school} ${c.session}`).includes(query)).sort((a,b)=>sort==='recent'?b.versions[0].updated.localeCompare(a.versions[0].updated):sort==='school'?a.school.localeCompare(b.school)||a.name.localeCompare(b.name):a.name.localeCompare(b.name));
  const pages=Math.max(1,Math.ceil(results.length/18));libraryPage=Math.min(libraryPage,pages-1);
  $('library-results').textContent=`${results.length} of ${classrooms.length} classrooms · Repeated imports are grouped under the same classroom. Each saved batch keeps its own reviews.`;
  $('library-grid').innerHTML=results.slice(libraryPage*18,libraryPage*18+18).map(c=>{
    const latest=c.versions[0];
    return `<article class="library-card"><span class="library-session">${esc(c.session||'No session')}</span><h2>${esc(c.name||'Unnamed classroom')}</h2><p class="library-school">${esc(c.school)}</p><p class="library-card-meta">${c.children} children · ${c.versions.length} saved batch${c.versions.length===1?'':'es'}</p>${c.versions.length>1?`<label class="library-version-label">Saved batch<select data-library-version="${esc(c.id)}">${c.versions.map(v=>`<option value="${esc(v.id)}">${esc(new Date(v.created).toLocaleString())} · ${v.approved} approved · ${v.id.slice(0,6)}</option>`).join('')}</select></label>`:`<p class="library-card-detail">${latest.indexed} indexed JPEGs · ${latest.approved} approved<br>Last saved ${esc(new Date(latest.updated).toLocaleString())}</p>`}<button class="secondary full" data-open-class="${esc(c.id)}" data-default-batch="${esc(latest.id)}">${latest.classes>1?`Open shared batch · ${latest.classes} classrooms`:'Open classroom'}</button></article>`;
  }).join('')||'<div class="no-results">No classrooms match these filters.</div>';
  $('library-grid').querySelectorAll('[data-open-class]').forEach(button=>button.onclick=guard(async()=>{
    const select=[...$('library-grid').querySelectorAll('[data-library-version]')].find(el=>el.dataset.libraryVersion===button.dataset.openClass);
    await openJob(select?.value||button.dataset.defaultBatch);
    if(typeof renderClassroomReview==='function') {
      $('review-classroom').value=button.dataset.openClass;$('classroom-children').innerHTML='';renderClassroomReview();
      if(job.assets.length)switchTab('review');
    }
  }));
  $('library-page').textContent=`Page ${libraryPage+1} of ${pages}`;$('library-previous').disabled=libraryPage===0;$('library-next').disabled=libraryPage>=pages-1;
}
function scheduleLibraryPoll() {
  clearTimeout(pollTimer);
  if(currentView!=='library'||!state.jobs.some(item=>['running','queued'].includes(item.status)))return;
  pollTimer=setTimeout(guard(async()=>{state=await api('/api/state');if(currentView==='library'){renderJobs();renderLibrary();scheduleLibraryPoll();}}),3000);
}
async function openJob(id) {
  clearTimeout(pollTimer); job=await api('/api/jobs/'+id); page=0;
  currentView='workspace';$('library').hidden=true;
  if(location.hash!=='#batch/'+id)location.hash='batch/'+id;
  localStorage.setItem('ave-photo-desk-job',id);
  children=Object.fromEntries(job.document.children.map(c=>[c.id,c]));
  classes=Object.fromEntries(job.document.classes.map(c=>[c.id,c]));
  references={}; for(const reference of job.document.references) {
    const usable=job.reference_summary.children.find(c=>c.child_id===reference.child_id)?.checks.find(c=>c.id===reference.id)?.status==='ready';
    if(!references[reference.child_id] || usable || (!references[reference.child_id].image && reference.image)) references[reference.child_id]=reference;
  }
  $('empty').hidden=true; $('workspace').hidden=false;
  renderJobs(); renderSetup(); renderProgress(); renderReview(); renderExport(); switchTab(tab);
  schedulePoll();
}
async function refresh() {
  if(!job) return;
  const id=job.id; state=await api('/api/state');
  await openJob(id);
}
function schedulePoll() {
  clearTimeout(pollTimer);
  if(!busy()) return;
  pollTimer=setTimeout(guard(async()=>{
    const updated=await api('/api/jobs/'+job.id);
    if(['running','queued'].includes(updated.status)) {job=updated;renderProgress();if(job.operation==='check_references')renderReferences();schedulePoll();}
    else {await refresh(); if(job.status==='failed') notice(job.message,true); else notice(job.message);}
  }),1500);
}
function switchTab(value) {
  tab=value;
  for(const name of ['setup','review','export']) $(name+'-panel').hidden=name!==tab;
  document.querySelectorAll('[data-tab]').forEach(button=>button.classList.toggle('active',button.dataset.tab===tab));
  if(tab==='export') guard(renderPrintPlan)();
}
function referenceURL(childId) {
  const reference=references[childId];
  return reference?.image ? `/api/jobs/${job.id}/reference/${encodeURIComponent(reference.id)}?v=${reference.sha256}` : null;
}
function renderSetup() {
  const previousRole=$('role-filter').value, previousChild=$('child-filter').value;
  const schools=[...new Set(job.document.classes.map(c=>c.school))];
  $('job-name').textContent=job.document.classes.length===1?job.document.classes[0].name:`${job.document.classes.length} classrooms · ${schools.join(' · ')}`;
  $('session-label').textContent=[...new Set(job.document.classes.map(c=>c.session))].join(' / ')+' · '+schools.join(' · ');
  $('job-subtitle').textContent=`${job.document.classes.length} classrooms · ${job.document.children.length} children · Saved locally ${new Date(job.updated).toLocaleString()}`;
  const approved=job.assets.filter(a=>a.review==='approved').length;
  const missing=job.document.children.filter(c=>!references[c.id]).length;
  $('stats').innerHTML=[[job.document.children.length,'Children'],[job.document.references.length,'Reference portraits / vectors'],[job.assets.filter(a=>!a.blocked).length,'Eligible JPEGs'],[approved,'Approved files']].map(([number,label])=>`<div class="stat"><strong>${number}</strong><span>${label}</span></div>`).join('');
  $('classes').innerHTML=job.document.classes.map(c=>`<label class="class-option"><input type="checkbox" value="${esc(c.id)}" ${job.config.class_ids.includes(c.id)?'checked':''}><span>${esc(c.name)}</span><small>${job.document.children.filter(k=>k.class_id===c.id).length} children</small></label>`).join('');
  $('classes').querySelectorAll('input').forEach(input=>input.onchange=guard(async()=>{
    await api(`/api/jobs/${job.id}/configure`,{class_ids:[...$('classes').querySelectorAll('input:checked')].map(el=>el.value)});await refresh();
  }));
  const warnings=[...(missing?[`${missing} children have no reference in this snapshot.`]:[]),...job.document.warnings];
  $('reference-warnings').hidden=!warnings.length;
  $('reference-warnings').textContent=warnings.length?`${warnings[0]}${warnings.length>1?` ${warnings.length-1} additional export notices.`:''} You can still review and assign files manually.`:'';
  renderReferences();
  $('dataset').value=job.config.dataset; $('device-select').value=job.config.device;
  $('threshold').value=job.config.threshold; $('margin').value=job.config.margin;
  $('pilot-limit').value=job.config.pilot_limit||50;
  $('input-root').textContent=job.config.source_label||'No school folder chosen. Use Start a school to select a folder.';
  draftRecipes=JSON.parse(JSON.stringify(job.config.recipes));renderRecipes();
  $('role-filter').innerHTML='<option value="all">All file types</option>'+Object.entries(roleNames).filter(([key])=>key!=='excluded').map(([key,label])=>`<option value="${key}">${label}</option>`).join('');
  $('child-filter').innerHTML='<option value="all">All children</option>'+job.document.children.map(c=>`<option value="${esc(c.id)}">${esc(c.name)} · ${esc(classes[c.class_id].name)}</option>`).join('');
  if(previousRole==='all'||roleNames[previousRole]) $('role-filter').value=previousRole;
  if(previousChild==='all'||children[previousChild]) $('child-filter').value=previousChild;
}
function renderProgress() {
  const running=busy();
  $('progress-box').hidden=!running;
  $('progress-message').textContent=job.message;
  $('progress').max=job.total||1; $('progress').value=job.progress||0;
  for(const id of ['scan','match','pilot','export','save-settings','save-recipes','browse','approve-visible','add-classrooms','check-references','import','empty-import','resync-open']) $(id).disabled=running;
  $('classes').querySelectorAll('input').forEach(input=>input.disabled=running);
  $('references').querySelectorAll('button').forEach(button=>button.disabled=running);
  $('match').disabled=$('pilot').disabled=running||!job.assets.length||!job.reference_summary.can_match||!job.engine.settings_current;
  $('match-guidance').hidden=job.reference_summary.can_match&&!job.config.matching_stale;
  $('match-guidance').textContent=!job.reference_summary.can_match?'Open References & input. Check the references, then replace or explicitly skip children needing attention before matching.':'Classrooms or references changed. Run face matching again to refresh suggestions. Existing manual reviews stay saved.';
  $('export').disabled=running||!job.assets.some(a=>a.review==='approved');
  $('process-school').disabled=running||!job.config.dataset||job.config.dataset==='.';
  $('recheck-designs').disabled=running||!job.reference_summary.can_match||!job.engine.settings_current||!job.assets.some(a=>['calendar','card_1','card_3'].includes(a.role)&&!a.assigned.length&&!a.manual&&!a.blocked&&!a.error&&a.review!=='rejected');
  if(typeof renderClassroomReview==='function')renderClassroomReview();
  $('device').textContent='YuNet + SFace · local CPU';
  if(!job.engine.settings_current){$('match-guidance').hidden=false;$('match-guidance').textContent='This batch contains previous-engine sorting data. Reset it before testing YuNet + SFace.';}
}
function renderReferences() {
  const summary=job.reference_summary, query=$('reference-search').value.toLocaleLowerCase();
  $('reference-summary').textContent=`${summary.ready} ready · ${summary.unresolved} need attention in selected classrooms`;
  const labels={ready:'Ready',problem:'Needs a better photo',unchecked:'Not checked',skipped:'Skipped'};
  const rows=summary.children.filter(row=>{
    const child=children[row.child_id];
    return (!$('reference-problems').checked||!['ready','skipped'].includes(row.status)) && `${child.name} ${classes[child.class_id].name}`.toLocaleLowerCase().includes(query);
  });
  $('references').innerHTML=rows.map(row=>{
    const child=children[row.child_id], url=referenceURL(child.id), portraits=new Map();
    if(job.sibling_settings?.[child.id]&&child.sibling_first_name)job.document.references.filter(ref=>ref.child_id===child.id&&ref.image&&ref.person_name).forEach(ref=>portraits.set(ref.person_key||child.id,ref));
    const pictures=portraits.size?`<div class="reference-portraits">${[...portraits.values()].map(ref=>`<figure><img loading="lazy" src="/api/jobs/${job.id}/reference/${encodeURIComponent(ref.id)}" alt="Reference for ${esc(ref.person_name)}"><figcaption>${esc(ref.person_name)}</figcaption></figure>`).join('')}</div>`:url?`<img loading="lazy" src="${url}" alt="Reference for ${esc(child.name)}">`:'<span class="reference-placeholder">No portrait</span>';
    return `<div class="reference-row ${row.status}">${pictures}<div class="reference-info"><strong>${esc(child.name)}</strong><small>${esc(classes[child.class_id].name)}${job.config.class_ids.includes(child.class_id)?'':' · not selected'}</small><span class="reference-status">${labels[row.status]}</span><small>${esc(row.message)}</small></div><div class="reference-actions"><button class="secondary" data-replace-reference="${esc(child.id)}" ${busy()?'disabled':''}>${row.status==='ready'?'Change photo':'Choose better photo'}</button><button class="text-button" data-skip-reference="${esc(child.id)}" ${busy()?'disabled':''}>${row.status==='skipped'?'Include in matching':'Skip automatic matching'}</button></div></div>`;
  }).join('')||'<p class="quiet">No references match this filter.</p>';
  $('references').querySelectorAll('[data-replace-reference]').forEach(button=>button.onclick=()=>openReference(button.dataset.replaceReference));
  $('references').querySelectorAll('[data-skip-reference]').forEach(button=>button.onclick=guard(async()=>{
    const childId=button.dataset.skipReference, row=summary.children.find(r=>r.child_id===childId);
    await api(`/api/jobs/${job.id}/reference/${encodeURIComponent(childId)}`,{skipped:row.status!=='skipped'});await refresh();
  }));
}
function openReference(childId) {
  referenceChild=childId;referencePage=0;
  referenceUploadMessage('');referenceDragDepth=0;$('upload-reference').classList.remove('drag-over');
  $('reference-title').textContent=children[childId].name+' · '+classes[children[childId].class_id].name;
  $('reference-current').textContent=job.reference_summary.children.find(r=>r.child_id===childId).message;
  $('reference-current').nextElementSibling.textContent=job.sibling_settings?.[childId]?'Choose a clear reference showing both siblings together. Both faces are enrolled for their one shared package.':'Choose a clear photo of this child alone, with the face visible. It will be checked before matching can run.';
  $('reference-photo-search').value='';renderReferencePhotos();$('reference-dialog').showModal();
}
function renderReferencePhotos() {
  const query=$('reference-photo-search').value.toLocaleLowerCase();
  const assets=job.assets.filter(a=>!a.blocked&&!a.error&&['photo','other'].includes(a.role)&&a.path.toLocaleLowerCase().includes(query));
  const pages=Math.max(1,Math.ceil(assets.length/24));referencePage=Math.min(referencePage,pages-1);
  $('reference-photo-grid').innerHTML=assets.slice(referencePage*24,referencePage*24+24).map(a=>`<button class="reference-photo" data-reference-asset="${esc(a.id)}"><img loading="lazy" src="/api/jobs/${job.id}/preview/${a.id}" alt="${esc(a.name)}"><span>${esc(a.path)}</span><strong>Use as reference</strong></button>`).join('')||'<p class="quiet">Scan your JPEG folder to choose from its photos, or upload a portrait above.</p>';
  $('reference-photo-grid').querySelectorAll('[data-reference-asset]').forEach(button=>button.onclick=guard(()=>saveReference({asset_id:button.dataset.referenceAsset})));
  $('reference-page-label').textContent=`${assets.length} photos · Page ${referencePage+1} of ${pages}`;
  $('reference-previous').disabled=referencePage===0;$('reference-next').disabled=referencePage>=pages-1;
}
async function saveReference(body, raw=false) {
  if(referenceUploadPending||busy()) throw new Error('Wait for the current operation to finish before changing a portrait.');
  referenceUploadPending=true;
  referenceUploadMessage('Uploading the portrait…');
  $('upload-reference').setAttribute('aria-busy','true');
  $('reference-dialog').querySelectorAll('button').forEach(button=>button.disabled=true);
  try {
    await api(`/api/jobs/${job.id}/reference/${encodeURIComponent(referenceChild)}`,body,raw);
    $('reference-dialog').close();switchTab('setup');await refresh();notice('Replacement saved locally. Checking reference usability; JPEG matching has not started.');
  } catch(error) {referenceUploadMessage(error.message,true);throw error;}
  finally {
    referenceUploadPending=false;$('upload-reference').setAttribute('aria-busy','false');
    $('reference-dialog').querySelectorAll('button').forEach(button=>button.disabled=false);
    if($('reference-dialog').open)renderReferencePhotos();
  }
}
function referenceUploadMessage(message,error=false) {
  const status=$('reference-upload-status');status.textContent=message;status.hidden=!message;
  status.classList.toggle('upload-error',error);
}
async function uploadReferenceFiles(files) {
  try {
    if(files.length!==1)throw new Error('Choose one portrait at a time for this child.');
    const file=files[0], supported=['image/jpeg','image/png','image/webp'];
    if(!supported.includes(file.type)&&!((!file.type||file.type==='application/octet-stream')&&/\.(jpe?g|png|webp)$/i.test(file.name)))
      throw new Error('Choose a JPEG, PNG or WebP image.');
    if(!file.size)throw new Error('This image file is empty. Choose another portrait.');
    if(file.size>64*1024*1024)throw new Error('Choose a portrait no larger than 64 MB.');
    await saveReference(file,true);
  } catch(error) {referenceUploadMessage(error.message,true);throw error;}
}
function hasDraggedFiles(event) {return [...(event.dataTransfer?.types||[])].includes('Files');}
function clearReferenceDrag() {referenceDragDepth=0;$('upload-reference').classList.remove('drag-over');}
function configuration() {
  return {dataset:$('dataset').value.trim()||'.',device:$('device-select').value,
    threshold:Number($('threshold').value),margin:Number($('margin').value),
    pilot_limit:Number($('pilot-limit').value),
    class_ids:[...$('classes').querySelectorAll('input:checked')].map(el=>el.value)};
}
async function saveSettings() {await api(`/api/jobs/${job.id}/configure`,configuration());}
async function operate(operation) {
  if(operation!=='export') await saveSettings();
  await api(`/api/jobs/${job.id}/${operation}`,{});
  await refresh();
  if(operation==='scan'||operation==='match'||operation==='pilot') switchTab('review');
  if(operation==='pilot'){$('review-filter').value='processed';renderGrid();}
}
function filteredAssets() {
  const query=$('search').value.toLocaleLowerCase(), decision=$('review-filter').value, role=$('role-filter').value, child=$('child-filter').value;
  return job.assets.filter(a=>!a.blocked && (typeof schoolReviewView==='undefined'||schoolReviewView!=='unsorted'||(a.review!=='rejected'&&(!a.assigned.length||a.error))) && (decision==='all'||(decision==='processed'?a.suggestion_model===job.engine.model:decision==='unassigned'?!a.assigned.length:a.review===decision)) && (role==='all'||a.role===role) && (child==='all'||a.assigned.includes(child)) && `${a.path} ${(a.groups||[]).join(' ')}`.toLocaleLowerCase().includes(query));
}
function renderReview() {
  const validation=job.validation;
  $('validation-summary').textContent=`${validation.processed} processed · ${validation.with_suggestions} with suggestions · ${validation.reviewed} manually confirmed · ${validation.exact} exact · ${validation.corrected} corrected · ${validation.wrong_extra_assignments} wrong extra assignments · ${validation.missed_assignments} missed assignments`;
  $('show-pilot').disabled=!validation.processed;
  const eligible=job.assets.filter(a=>!a.blocked);
  const pending=eligible.filter(a=>a.delivery_pending??a.review==='pending').length, unknown=eligible.filter(a=>!a.assigned.length).length;
  $('review-summary').textContent=`${eligible.length} files · ${pending} need review · ${unknown} unassigned. Approvals and corrections are preserved when matching runs again.`;
  renderGrid();
  if(typeof renderClassroomReview==='function')renderClassroomReview();
}
function renderGrid() {
  if(!job) return;
  const results=filteredAssets(), pages=Math.max(1,Math.ceil(results.length/24));
  page=Math.min(page,pages-1);
  const selectedChild=children[$('child-filter').value];
  $('child-context').innerHTML=selectedChild?`${referenceURL(selectedChild.id)?`<img class="context-reference" src="${referenceURL(selectedChild.id)}" alt="Reference for ${esc(selectedChild.name)}">`:''}<span><strong>${esc(selectedChild.name)}</strong><small>${esc(classes[selectedChild.class_id].name)} · ${esc(selectedChild.orders.map(o=>o.code+' ×'+o.quantity).join(', '))}</small></span>`:'<span class="quiet">Check the visible files before approving. Unassigned files remain in review.</span>';
  $('approve-visible').disabled=busy()||job.config.matching_stale||!results.slice(page*24,page*24+24).some(a=>(a.delivery_pending??a.review==='pending')&&a.assigned.length&&!a.error);
  $('photo-grid').innerHTML=results.slice(page*24,page*24+24).map(asset=>`<button class="photo-card" data-asset="${esc(asset.id)}"><div class="image"><img loading="lazy" src="/api/jobs/${job.id}/preview/${asset.id}" alt="${esc(asset.name)}"></div><div class="caption"><span class="badge ${asset.review}">${esc(roleNames[asset.role])} · ${esc(asset.review)}</span><h3 title="${esc(asset.path)}">${esc(asset.name)}</h3><p>${esc(asset.error||asset.assigned.map(id=>children[id]?.name).join(', ')||'Awaiting assignment')}</p></div></button>`).join('')||'<div class="no-results">'+(job.assets.length?'No files match these filters.':'Scan your JPEG folder, then run face matching or assign photos manually.')+'</div>';
  $('photo-grid').querySelectorAll('[data-asset]').forEach(button=>button.onclick=()=>openReview(button.dataset.asset));
  $('page-label').textContent=`${results.length} files · Page ${page+1} of ${pages}`;
  $('previous').disabled=page===0; $('next').disabled=page>=pages-1;
}
function openReview(id) {
  const asset=job.assets.find(a=>a.id===id);
  const ordered=[...job.document.children].sort((a,b)=>Number(asset.assigned.includes(b.id))-Number(asset.assigned.includes(a.id))||a.name.localeCompare(b.name));
  $('review-detail').innerHTML=`<div class="detail-grid"><div><div class="detail-image"><img src="/api/jobs/${job.id}/preview/${asset.id}" alt="${esc(asset.name)}"></div><p class="detail-meta">${esc(asset.path)}<br>${asset.width||'?'} × ${asset.height||'?'} px · ${(asset.bytes/1024/1024).toFixed(1)} MB</p></div><div><span class="eyebrow">REVIEW FILE</span><h2>${esc(asset.name)}</h2>${asset.error?`<p class="warning">${esc(asset.error)}</p>`:''}${designMatchExplanation(asset)?`<p class="notice">${esc(designMatchExplanation(asset))}</p>`:''}<label for="detail-role">File type</label><select id="detail-role">${Object.entries(roleNames).filter(([key])=>key!=='excluded').map(([key,label])=>`<option value="${key}" ${key===asset.role?'selected':''}>${label}</option>`).join('')}</select><p class="detail-distance">${asset.faces.length?`${asset.faces.length} detected faces. `:''}${asset.faces.map((f,index)=>`Face ${index+1}: ${f.child_id?esc(children[f.child_id]?.name)+' · distance '+f.distance:'No candidate'}${f.accepted?' · suggested':' · unassigned'}<br>${esc(f.reason||'')} ${f.quality?.width_px?'Face size '+f.quality.width_px+' × '+f.quality.height_px+' px.':''}`).join('<br><br>')}</p><label for="detail-child-search">Assign to children</label><input type="search" id="detail-child-search" placeholder="Find a child or class…"><div class="child-options">${ordered.map(c=>`<label class="child-choice" data-search="${esc((c.name+' '+classes[c.class_id].name).toLocaleLowerCase())}"><input type="checkbox" value="${esc(c.id)}" ${asset.assigned.includes(c.id)?'checked':''}>${referenceURL(c.id)?`<img loading="lazy" src="${referenceURL(c.id)}" alt="Reference">`:'<span class="badge">No portrait</span>'}<span>${esc(c.name)}<small>${esc(classes[c.class_id].name)} · ${esc(c.orders.map(o=>o.code+' ×'+o.quantity).join(', ')||'No order')}</small></span></label>`).join('')}</div><div class="detail-buttons"><button class="primary" id="approve-file" ${busy()?'disabled':''}>Approve assignment</button><button class="secondary danger" id="reject-file" ${busy()?'disabled':''}>Exclude file</button><button class="secondary" id="reset-file" ${busy()?'disabled':''}>Keep for review</button></div><p class="quiet">A shared photo can belong to several children. Layouts and photos are reviewed individually.</p></div></div>`;
  $('detail-child-search').oninput=()=>{const query=$('detail-child-search').value.toLocaleLowerCase();$('review-detail').querySelectorAll('.child-choice').forEach(row=>row.hidden=!row.dataset.search.includes(query));};
  const decide=decision=>guard(async()=>{
    const child_ids=[...$('review-detail').querySelectorAll('input[type=checkbox]:checked')].map(el=>el.value);
    await api(`/api/jobs/${job.id}/review/${asset.id}`,{decision,child_ids,role:$('detail-role').value});
    $('review-dialog').close(); const oldPage=page; await refresh();page=oldPage;renderGrid();
  });
  $('approve-file').onclick=decide('approved');$('reject-file').onclick=decide('rejected');$('reset-file').onclick=decide('pending');
  $('review-dialog').showModal();
}
function renderExport() {
  const last=job.config.last_export;
  $('export-summary').innerHTML=last?`<div class="output-result"><strong>${last.print_complete?'Approved copies exported':'Grouped copies exported; print order needs attention'}</strong><p><code>${esc(last.folder)}</code></p><p>${last.files} copied files · ${last.unreviewed} files still awaiting review</p>${last.print_issues.length?`<p>${last.print_issues.length} print selections are unresolved. The partial print folder is labelled <strong>Print_INCOMPLETE</strong>.</p>`:''}</div>`:'<p class="quiet">No output has been created for this job. The first export starts only when you click the button above.</p>';
  if(last)$('export-summary').insertAdjacentHTML('beforeend',last.print_layout==='product-folders-v1'?'<p class="quiet">Lab JPEGs are directly inside each product/size folder, named by child, classroom and copy number.</p>':'<p class="quiet">This earlier export uses child subfolders. Export again for flat product/size folders with child names in the filenames.</p>');
}
async function renderPrintPlan() {
  if(job&&typeof renderPrintChoices==='function')return renderPrintChoices();
}

async function browse(path) {
  const result=await api('/api/folders?path='+encodeURIComponent(path));
  $('folder-browser').hidden=false;
  const parent=path.split('/').slice(0,-1).join('/')||'.';
  $('folder-browser').innerHTML=`<button data-folder="${esc(parent)}">.. Parent folder</button><button id="choose-folder">Use this folder: ${esc(result.path)}</button>`+result.folders.map(f=>`<button data-folder="${esc(f.path)}">▸ ${esc(f.name)}</button>`).join('');
  $('folder-browser').querySelectorAll('[data-folder]').forEach(button=>button.onclick=guard(()=>browse(button.dataset.folder)));
  $('choose-folder').onclick=()=>{$('dataset').value=result.path;$('folder-browser').hidden=true;};
}
function renderRecipes() {
  $('recipe-editor').innerHTML=Object.entries(draftRecipes).map(([code,rows])=>`<div class="print-child"><div class="inline spread"><h3>Package ${esc(code)}</h3><button class="secondary" data-add-product="${esc(code)}">Add product</button></div>${rows.map((row,index)=>`<div class="recipe-row" data-code="${esc(code)}" data-index="${index}"><input data-field="product" aria-label="Product in package ${esc(code)}" value="${esc(row.product)}"><select data-field="source_role" aria-label="Source file type">${Object.entries(roleNames).filter(([key])=>key!=='excluded').map(([key,label])=>`<option value="${key}" ${printSourceRole(row)===key?'selected':''}>${label}</option>`).join('')}</select><input data-field="copies" type="number" min="1" max="99" aria-label="Copies per package" value="${row.copies}"><button class="secondary danger" data-remove-product="${index}" data-code="${esc(code)}" aria-label="Remove product">×</button></div>`).join('')}</div>`).join('');
  $('recipe-editor').querySelectorAll('[data-field]').forEach(input=>input.onchange=()=>{const row=input.closest('.recipe-row');draftRecipes[row.dataset.code][Number(row.dataset.index)][input.dataset.field]=input.dataset.field==='copies'?Number(input.value):input.value;});
  $('recipe-editor').querySelectorAll('[data-add-product]').forEach(button=>button.onclick=()=>{draftRecipes[button.dataset.addProduct].push({product:'new_product',role:'photo',copies:1});renderRecipes();});
  $('recipe-editor').querySelectorAll('[data-remove-product]').forEach(button=>button.onclick=()=>{draftRecipes[button.dataset.code].splice(Number(button.dataset.removeProduct),1);renderRecipes();});
}
$('import').onclick=$('empty-import').onclick=$('library-import').onclick=()=>{importTarget=null;$('bundle').value='';$('bundle').click();};
$('add-classrooms').onclick=()=>{importTarget=job.id;$('bundle').value='';$('bundle').click();};
$('bundle').onchange=guard(async()=>{
  const files=[...$('bundle').files];if(!files.length)return;
  let target=importTarget, completed=0, importError=null;
  $('import').disabled=true; $('empty-import').disabled=true;if(job)$('add-classrooms').disabled=true;
  try {
    for(const file of files) {
      notice(`Importing classroom ZIP ${completed+1} of ${files.length}…`);
      const result=await api(target?`/api/jobs/${target}/import`:'/api/import',file,true);target=result.id;completed++;
    }
  } catch(error) {importError=error;}
  try {
    state=await api('/api/state');tab='setup';if(target)await openJob(target);
    if(completed) {
      await api(`/api/jobs/${target}/check_references`,{});await refresh();
      notice(`${completed} ZIP${completed===1?'':'s'} saved in this batch. Checking reference usability first; JPEG matching starts when you choose it.`);
    }
    if(importError)throw new Error(`${completed} of ${files.length} ZIPs saved. ${importError.message}`);
  } finally {$('import').disabled=busy();$('empty-import').disabled=busy();if(job)$('add-classrooms').disabled=busy();}
});
$('check-references').onclick=guard(()=>operate('check_references'));
$('reference-search').oninput=renderReferences;$('reference-problems').onchange=renderReferences;
$('upload-reference').onclick=()=>{referenceUploadMessage('');$('reference-file').value='';$('reference-file').click();};
$('reference-file').onchange=guard(async()=>{const files=[...$('reference-file').files];if(files.length)await uploadReferenceFiles(files);});
$('upload-reference').addEventListener('dragenter',event=>{
  if(!hasDraggedFiles(event))return;
  event.preventDefault();event.stopPropagation();referenceDragDepth++;
  if(!referenceUploadPending&&!busy())$('upload-reference').classList.add('drag-over');
});
$('upload-reference').addEventListener('dragover',event=>{
  if(!hasDraggedFiles(event))return;
  event.preventDefault();event.stopPropagation();
  event.dataTransfer.dropEffect=referenceUploadPending||busy()?'none':'copy';
});
$('upload-reference').addEventListener('dragleave',event=>{
  event.preventDefault();event.stopPropagation();referenceDragDepth=Math.max(0,referenceDragDepth-1);
  if(!referenceDragDepth)$('upload-reference').classList.remove('drag-over');
});
$('upload-reference').addEventListener('drop',guard(async event=>{
  event.preventDefault();event.stopPropagation();clearReferenceDrag();
  if([...(event.dataTransfer?.items||[])].some(item=>item.webkitGetAsEntry?.()?.isDirectory)) {
    const message='Drop one image file here, rather than a folder.';referenceUploadMessage(message,true);throw new Error(message);
  }
  await uploadReferenceFiles([...(event.dataTransfer?.files||[])]);
}));
window.addEventListener('dragover',event=>{
  if($('reference-dialog').open&&hasDraggedFiles(event)){event.preventDefault();event.dataTransfer.dropEffect='none';}
});
window.addEventListener('drop',event=>{
  if($('reference-dialog').open&&hasDraggedFiles(event)) {
    event.preventDefault();clearReferenceDrag();referenceUploadMessage('Drop the portrait inside the outlined upload area.',true);
  }
});
$('reference-dialog').addEventListener('close',clearReferenceDrag);
$('reference-dialog').addEventListener('cancel',event=>{if(referenceUploadPending)event.preventDefault();});
$('reference-photo-search').oninput=()=>{referencePage=0;renderReferencePhotos();};
$('reference-previous').onclick=()=>{referencePage--;renderReferencePhotos();};
$('reference-next').onclick=()=>{referencePage++;renderReferencePhotos();};
document.querySelectorAll('[data-tab]').forEach(button=>button.onclick=()=>switchTab(button.dataset.tab));
$('pilot').onclick=guard(()=>operate('pilot'));
$('show-pilot').onclick=()=>{$('review-filter').value='processed';$('child-filter').value='all';$('role-filter').value='all';$('search').value='';page=0;renderGrid();};
$('scan').onclick=guard(()=>operate('scan'));$('match').onclick=guard(()=>operate('match'));$('export').onclick=guard(()=>operate('export'));
$('pause').onclick=guard(async()=>{await api(`/api/jobs/${job.id}/pause`,{});notice('Pause requested. The current file will finish first.');});
$('approve-visible').onclick=guard(async()=>{const visible=filteredAssets().slice(page*24,page*24+24).filter(a=>(a.delivery_pending??a.review==='pending')&&a.assigned.length&&!a.error);$('approve-visible').disabled=true;for(const asset of visible)await api(`/api/jobs/${job.id}/review/${asset.id}`,{decision:'approved',child_ids:asset.assigned,role:asset.role});await refresh();notice(`${visible.length} visible assignments approved.`);});
$('settings-toggle').onclick=()=>{switchTab('setup');$('settings-panel').hidden=!$('settings-panel').hidden;};
$('save-settings').onclick=guard(async()=>{await saveSettings();notice('Settings saved.');});
$('save-recipes').onclick=guard(async()=>{await api(`/api/jobs/${job.id}/configure`,{recipes:draftRecipes});await refresh();notice('Package recipes saved.');});
$('add-package').onclick=guard(()=>{const code=$('new-package-code').value.trim();if(!/^[A-Za-z0-9][A-Za-z0-9-]{0,11}$/.test(code))throw new Error('Use a package code containing letters, numbers or hyphens.');if(draftRecipes[code])throw new Error('That package already exists.');draftRecipes[code]=[{product:'new_product',role:'photo',copies:1}];$('new-package-code').value='';renderRecipes();});
$('browse').onclick=guard(()=>browse($('dataset').value||'.'));
$('reload-plan').onclick=guard(renderPrintPlan);
for(const id of ['search','review-filter','role-filter','child-filter']) $(id).addEventListener(id==='search'?'input':'change',()=>{page=0;renderGrid();});
$('previous').onclick=()=>{page--;renderGrid();};$('next').onclick=()=>{page++;renderGrid();};
for(const id of ['library-search','library-school','library-session','library-sort'])$(id).addEventListener(id==='library-search'?'input':'change',()=>{libraryPage=0;renderLibrary();});
$('library-previous').onclick=()=>{libraryPage--;renderLibrary();};$('library-next').onclick=()=>{libraryPage++;renderLibrary();};
window.addEventListener('hashchange',guard(async()=>{
  const requested=location.hash.startsWith('#batch/')?location.hash.slice(7):null;
  if(requested&&state.jobs.some(item=>item.id===requested)){if(currentView!=='workspace'||job?.id!==requested)await openJob(requested);}
  else if(currentView!=='library')showLibrary(false);
}));
guard(init)();
