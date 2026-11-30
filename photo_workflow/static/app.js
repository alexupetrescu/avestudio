'use strict';
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const roleNames = {photo:'Photo',calendar:'Calendar',card_1:'Card 1',card_3:'Card 3',retro:'Retro',keyring:'Keyring',magnet:'Magnet',puzzle:'Puzzle',other:'Other',excluded:'Excluded'};
let state = null, job = null, tab = 'setup', page = 0, pollTimer = null, draftRecipes = {};
let children = {}, classes = {}, references = {};
const busy = () => job && ['running','queued'].includes(job.status);
function notice(message, error=false) { $('notice').textContent=message; $('notice').classList.toggle('error',error); $('notice').hidden=!message; }
async function api(path, body, raw=false) {
  const options = body === undefined ? {} : {method:'POST',headers:{'X-Workflow-Token':state.token,'Content-Type':raw?'application/zip':'application/json'},body:raw?body:JSON.stringify(body)};
  const response = await fetch(path,options);
  const value = await response.json();
  if(!response.ok) throw new Error(value.error || 'The operation failed.');
  return value;
}
function guard(fn) { return async (...args) => {try{notice('');await fn(...args);}catch(error){notice(error.message,true);}}; }
async function init() {
  state=await api('/api/state'); renderJobs();
  $('input-root').textContent=state.input;
  const previous=localStorage.getItem('ave-photo-desk-job');
  if(previous && state.jobs.some(item=>item.id===previous)) await openJob(previous);
  else if(state.jobs.length) await openJob(state.jobs[0].id);
}
function renderJobs() {
  $('jobs').innerHTML=state.jobs.map(item=>`<button class="job-button ${job?.id===item.id?'active':''}" data-job="${esc(item.id)}">${esc(item.name)}<small>${esc(new Date(item.created).toLocaleDateString())} · ${esc(item.status)}</small></button>`).join('');
  $('jobs').querySelectorAll('[data-job]').forEach(button=>button.onclick=guard(()=>openJob(button.dataset.job)));
}
async function openJob(id) {
  clearTimeout(pollTimer); job=await api('/api/jobs/'+id); page=0;
  localStorage.setItem('ave-photo-desk-job',id);
  children=Object.fromEntries(job.document.children.map(c=>[c.id,c]));
  classes=Object.fromEntries(job.document.classes.map(c=>[c.id,c]));
  references={}; for(const reference of job.document.references) if(!references[reference.child_id] || reference.image) references[reference.child_id]=reference;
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
    if(['running','queued'].includes(updated.status)) {job=updated;renderProgress();schedulePoll();}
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
  return reference?.image ? `/api/jobs/${job.id}/reference/${encodeURIComponent(reference.id)}` : null;
}
function renderSetup() {
  const previousRole=$('role-filter').value, previousChild=$('child-filter').value;
  const schools=[...new Set(job.document.classes.map(c=>c.school))];
  $('job-name').textContent=schools.join(' · ')||'Website export';
  $('session-label').textContent=[...new Set(job.document.classes.map(c=>c.session))].join(' / ');
  $('job-subtitle').textContent=`${job.document.classes.length} classes · Exported ${new Date(job.document.exported_at).toLocaleString()}`;
  const approved=job.assets.filter(a=>a.review==='approved').length;
  const missing=job.document.children.filter(c=>!references[c.id]).length;
  $('stats').innerHTML=[[job.document.children.length,'Children'],[job.document.references.length,'Reference portraits / vectors'],[job.assets.filter(a=>!a.blocked).length,'Eligible JPEGs'],[approved,'Approved files']].map(([number,label])=>`<div class="stat"><strong>${number}</strong><span>${label}</span></div>`).join('');
  $('classes').innerHTML=job.document.classes.map(c=>`<label class="class-option"><input type="checkbox" value="${esc(c.id)}" ${job.config.class_ids.includes(c.id)?'checked':''}><span>${esc(c.name)}</span><small>${job.document.children.filter(k=>k.class_id===c.id).length} children</small></label>`).join('');
  const warnings=[...(missing?[`${missing} children have no reference in this snapshot.`]:[]),...job.document.warnings];
  $('reference-warnings').hidden=!warnings.length;
  $('reference-warnings').textContent=warnings.length?`${warnings[0]}${warnings.length>1?` ${warnings.length-1} additional export notices.`:''} You can still review and assign files manually.`:'';
  $('references').innerHTML=job.document.children.filter(c=>referenceURL(c.id)).slice(0,14).map(c=>`<img loading="lazy" src="${referenceURL(c.id)}" alt="Reference portrait for ${esc(c.name)}" title="${esc(c.name)}">`).join('');
  $('dataset').value=job.config.dataset; $('device-select').value=job.config.device;
  $('threshold').value=job.config.threshold; $('margin').value=job.config.margin;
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
  for(const id of ['scan','match','export','save-settings','save-recipes','browse','approve-visible']) $(id).disabled=running;
  $('match').disabled=running||!job.assets.length||!job.document.references.length;
  $('export').disabled=running||!job.assets.some(a=>a.review==='approved');
  $('device').textContent=state.device==='Not loaded'?'Face model loads when needed':`${state.device.toUpperCase()} processing`;
}
function configuration() {
  return {dataset:$('dataset').value.trim()||'.',device:$('device-select').value,
    threshold:Number($('threshold').value),margin:Number($('margin').value),
    class_ids:[...$('classes').querySelectorAll('input:checked')].map(el=>el.value)};
}
async function saveSettings() {await api(`/api/jobs/${job.id}/configure`,configuration());}
async function operate(operation) {
  if(operation!=='export') await saveSettings();
  await api(`/api/jobs/${job.id}/${operation}`,{});
  await refresh();
  if(operation==='scan'||operation==='match') switchTab('review');
}
function filteredAssets() {
  const query=$('search').value.toLocaleLowerCase(), decision=$('review-filter').value, role=$('role-filter').value, child=$('child-filter').value;
  return job.assets.filter(a=>!a.blocked && (decision==='all'||(decision==='unassigned'?!a.assigned.length:a.review===decision)) && (role==='all'||a.role===role) && (child==='all'||a.assigned.includes(child)) && `${a.path} ${(a.groups||[]).join(' ')}`.toLocaleLowerCase().includes(query));
}
function renderReview() {
  const eligible=job.assets.filter(a=>!a.blocked);
  const pending=eligible.filter(a=>a.review==='pending').length, unknown=eligible.filter(a=>!a.assigned.length).length;
  $('review-summary').textContent=`${eligible.length} files · ${pending} need review · ${unknown} unassigned. Approvals and corrections are preserved when matching runs again.`;
  renderGrid();
}
function renderGrid() {
  if(!job) return;
  const results=filteredAssets(), pages=Math.max(1,Math.ceil(results.length/24));
  page=Math.min(page,pages-1);
  const selectedChild=children[$('child-filter').value];
  $('child-context').innerHTML=selectedChild?`${referenceURL(selectedChild.id)?`<img class="context-reference" src="${referenceURL(selectedChild.id)}" alt="Reference for ${esc(selectedChild.name)}">`:''}<span><strong>${esc(selectedChild.name)}</strong><small>${esc(classes[selectedChild.class_id].name)} · ${esc(selectedChild.orders.map(o=>o.code+' ×'+o.quantity).join(', '))}</small></span>`:'<span class="quiet">Check the visible files before approving. Unassigned files remain in review.</span>';
  $('approve-visible').disabled=busy()||!results.slice(page*24,page*24+24).some(a=>a.review==='pending'&&a.assigned.length&&!a.error);
  $('photo-grid').innerHTML=results.slice(page*24,page*24+24).map(asset=>`<button class="photo-card" data-asset="${esc(asset.id)}"><div class="image"><img loading="lazy" src="/api/jobs/${job.id}/preview/${asset.id}" alt="${esc(asset.name)}"></div><div class="caption"><span class="badge ${asset.review}">${esc(roleNames[asset.role])} · ${esc(asset.review)}</span><h3 title="${esc(asset.path)}">${esc(asset.name)}</h3><p>${esc(asset.error||asset.assigned.map(id=>children[id]?.name).join(', ')||'Awaiting assignment')}</p></div></button>`).join('')||'<div class="no-results">'+(job.assets.length?'No files match these filters.':'Scan your JPEG folder, then run face matching or assign photos manually.')+'</div>';
  $('photo-grid').querySelectorAll('[data-asset]').forEach(button=>button.onclick=()=>openReview(button.dataset.asset));
  $('page-label').textContent=`${results.length} files · Page ${page+1} of ${pages}`;
  $('previous').disabled=page===0; $('next').disabled=page>=pages-1;
}
function openReview(id) {
  const asset=job.assets.find(a=>a.id===id);
  const ordered=[...job.document.children].sort((a,b)=>Number(asset.assigned.includes(b.id))-Number(asset.assigned.includes(a.id))||a.name.localeCompare(b.name));
  $('review-detail').innerHTML=`<div class="detail-grid"><div><div class="detail-image"><img src="/api/jobs/${job.id}/preview/${asset.id}" alt="${esc(asset.name)}"></div><p class="detail-meta">${esc(asset.path)}<br>${asset.width||'?'} × ${asset.height||'?'} px · ${(asset.bytes/1024/1024).toFixed(1)} MB</p></div><div><span class="eyebrow">REVIEW FILE</span><h2>${esc(asset.name)}</h2>${asset.error?`<p class="warning">${esc(asset.error)}</p>`:''}<label for="detail-role">File type</label><select id="detail-role">${Object.entries(roleNames).filter(([key])=>key!=='excluded').map(([key,label])=>`<option value="${key}" ${key===asset.role?'selected':''}>${label}</option>`).join('')}</select><p class="detail-distance">${asset.faces.length?`${asset.faces.length} detected faces. `:''}${asset.faces.map(f=>f.child_id?`${esc(children[f.child_id]?.name)}: distance ${f.distance}${f.accepted?' (suggested)':' (uncertain)'}`:'Unknown face').join('<br>')}</p><label for="detail-child-search">Assign to children</label><input type="search" id="detail-child-search" placeholder="Find a child or class…"><div class="child-options">${ordered.map(c=>`<label class="child-choice" data-search="${esc((c.name+' '+classes[c.class_id].name).toLocaleLowerCase())}"><input type="checkbox" value="${esc(c.id)}" ${asset.assigned.includes(c.id)?'checked':''}>${referenceURL(c.id)?`<img loading="lazy" src="${referenceURL(c.id)}" alt="Reference">`:'<span class="badge">No portrait</span>'}<span>${esc(c.name)}<small>${esc(classes[c.class_id].name)} · ${esc(c.orders.map(o=>o.code+' ×'+o.quantity).join(', ')||'No order')}</small></span></label>`).join('')}</div><div class="detail-buttons"><button class="primary" id="approve-file" ${busy()?'disabled':''}>Approve assignment</button><button class="secondary danger" id="reject-file" ${busy()?'disabled':''}>Exclude file</button><button class="secondary" id="reset-file" ${busy()?'disabled':''}>Keep for review</button></div><p class="quiet">A shared photo can belong to several children. Layouts and photos are reviewed individually.</p></div></div>`;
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
}
async function renderPrintPlan() {
  if(!job) return;
  const {plan,issues}=await api(`/api/jobs/${job.id}/print-plan`);
  const byChild={};
  for(const child of job.document.children) {
    const rows=[];
    for(const order of child.orders) for(const product of job.config.recipes[order.code]||[]) rows.push({...product,copies:product.copies*order.quantity});
    if(rows.length||issues.some(i=>i.child_id===child.id)) byChild[child.id]=rows;
  }
  const approved=job.assets.filter(a=>a.review==='approved'&&!a.blocked&&!a.error);
  $('print-plan').innerHTML=Object.entries(byChild).map(([childId,rows])=>`<div class="print-child"><h3>${esc(children[childId].name)} <span class="quiet">${esc(classes[children[childId].class_id].name)}</span></h3>${issues.filter(i=>i.child_id===childId&&!i.product).map(i=>`<p class="warning">${esc(i.message)}</p>`).join('')}${rows.map(product=>{
    const key=childId+':'+product.product, current=job.config.print_selections[key]||plan.find(p=>p.child_id===childId&&p.product===product.product)?.asset_id||'';
    const options=approved.filter(a=>a.assigned.includes(childId));
    const issue=issues.find(i=>i.child_id===childId&&i.product===product.product);
    return `<div class="print-row"><span>${esc(product.product)}</span><select data-selection="${esc(key)}" ${busy()?'disabled':''}><option value="">Choose an approved JPEG…</option>${options.map(a=>`<option value="${a.id}" ${a.id===current?'selected':''}>${esc(a.path)} · ${esc(roleNames[a.role])}</option>`).join('')}</select><span>× ${product.copies}</span></div>${issue?`<p class="quiet">${esc(issue.message)}</p>`:''}`;
  }).join('')}</div>`).join('')||'<p class="quiet">There are no package orders in this snapshot.</p>';
  $('print-plan').querySelectorAll('[data-selection]').forEach(select=>select.onchange=guard(async()=>{
    const selections={...job.config.print_selections};
    if(select.value) selections[select.dataset.selection]=select.value;else delete selections[select.dataset.selection];
    await api(`/api/jobs/${job.id}/configure`,{print_selections:selections});job.config.print_selections=selections;await renderPrintPlan();
  }));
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
  $('recipe-editor').innerHTML=Object.entries(draftRecipes).map(([code,rows])=>`<div class="print-child"><div class="inline spread"><h3>Package ${esc(code)}</h3><button class="secondary" data-add-product="${esc(code)}">Add product</button></div>${rows.map((row,index)=>`<div class="recipe-row" data-code="${esc(code)}" data-index="${index}"><input data-field="product" aria-label="Product in package ${esc(code)}" value="${esc(row.product)}"><select data-field="role" aria-label="Source file type">${Object.entries(roleNames).filter(([key])=>key!=='excluded').map(([key,label])=>`<option value="${key}" ${row.role===key?'selected':''}>${label}</option>`).join('')}</select><input data-field="copies" type="number" min="1" max="99" aria-label="Copies per package" value="${row.copies}"><button class="secondary danger" data-remove-product="${index}" data-code="${esc(code)}" aria-label="Remove product">×</button></div>`).join('')}</div>`).join('');
  $('recipe-editor').querySelectorAll('[data-field]').forEach(input=>input.onchange=()=>{const row=input.closest('.recipe-row');draftRecipes[row.dataset.code][Number(row.dataset.index)][input.dataset.field]=input.dataset.field==='copies'?Number(input.value):input.value;});
  $('recipe-editor').querySelectorAll('[data-add-product]').forEach(button=>button.onclick=()=>{draftRecipes[button.dataset.addProduct].push({product:'new_product',role:'photo',copies:1});renderRecipes();});
  $('recipe-editor').querySelectorAll('[data-remove-product]').forEach(button=>button.onclick=()=>{draftRecipes[button.dataset.code].splice(Number(button.dataset.removeProduct),1);renderRecipes();});
}
$('import').onclick=$('empty-import').onclick=()=>{$('bundle').value='';$('bundle').click();};
$('bundle').onchange=guard(async()=>{
  const file=$('bundle').files[0];if(!file)return;
  $('import').disabled=true; $('empty-import').disabled=true;notice('Importing the website snapshot you selected…');
  try{const result=await api('/api/import',file,true);state=await api('/api/state');tab='setup';await openJob(result.id);notice('Snapshot imported. Choose your JPEG folder when ready.');}
  finally{$('import').disabled=false;$('empty-import').disabled=false;}
});
document.querySelectorAll('[data-tab]').forEach(button=>button.onclick=()=>switchTab(button.dataset.tab));
$('scan').onclick=guard(()=>operate('scan'));$('match').onclick=guard(()=>operate('match'));$('export').onclick=guard(()=>operate('export'));
$('pause').onclick=guard(async()=>{await api(`/api/jobs/${job.id}/pause`,{});notice('Pause requested. The current file will finish first.');});
$('approve-visible').onclick=guard(async()=>{const visible=filteredAssets().slice(page*24,page*24+24).filter(a=>a.review==='pending'&&a.assigned.length&&!a.error);$('approve-visible').disabled=true;for(const asset of visible)await api(`/api/jobs/${job.id}/review/${asset.id}`,{decision:'approved',child_ids:asset.assigned,role:asset.role});await refresh();notice(`${visible.length} visible assignments approved.`);});
$('settings-toggle').onclick=()=>{switchTab('setup');$('settings-panel').hidden=!$('settings-panel').hidden;};
$('save-settings').onclick=guard(async()=>{await saveSettings();notice('Settings saved.');});
$('save-recipes').onclick=guard(async()=>{await api(`/api/jobs/${job.id}/configure`,{recipes:draftRecipes});job.config.recipes=JSON.parse(JSON.stringify(draftRecipes));await renderPrintPlan();notice('Package recipes saved.');});
$('add-package').onclick=guard(()=>{const code=$('new-package-code').value.trim();if(!/^[A-Za-z0-9][A-Za-z0-9-]{0,11}$/.test(code))throw new Error('Use a package code containing letters, numbers or hyphens.');if(draftRecipes[code])throw new Error('That package already exists.');draftRecipes[code]=[{product:'new_product',role:'photo',copies:1}];$('new-package-code').value='';renderRecipes();});
$('browse').onclick=guard(()=>browse($('dataset').value||'.'));
$('reload-plan').onclick=guard(renderPrintPlan);
for(const id of ['search','review-filter','role-filter','child-filter']) $(id).addEventListener(id==='search'?'input':'change',()=>{page=0;renderGrid();});
$('previous').onclick=()=>{page--;renderGrid();};$('next').onclick=()=>{page++;renderGrid();};
guard(init)();
