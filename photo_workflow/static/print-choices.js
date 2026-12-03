'use strict';
let printChoiceJob=null,printChoiceData=null,printChoiceRequest=0,printChoiceSaving=false;
let printPickerKey=null,printPickerPage=0,printPickerError='';
const printOpenChildren=new Map();
const printChoiceLabels={chosen:'Chosen',single:'One approved source',suggested:'Suggested · review',choose_design:'Choose a design',awaiting_approval:'Awaiting approval',missing:'Needs assignment',resolution:'Needs larger JPEG',check_framing:'Check framing',choice_needs_attention:'Saved choice needs attention'};
const printAsset=id=>job.assets.find(asset=>asset.id===id);
const printLine=row=>printChoiceData.plan.find(line=>line.child_id===row.child_id&&line.product===row.product.product);
const printReady=row=>!!printLine(row);
const printDraft=row=>!printReady(row)&&!row.current_id&&!!row.suggested_id;

function printChoiceStatus(message,error=false) {
  $('print-choice-status').textContent=message;$('print-choice-status').hidden=!message;
  $('print-choice-status').classList.toggle('print-choice-error',error);
}
async function renderPrintChoices() {
  if(!job)return;
  const identifier=job.id,request=++printChoiceRequest;
  if(printChoiceJob!==identifier){
    printChoiceJob=identifier;printChoiceData=null;printOpenChildren.clear();printChoiceStatus('');
    $('print-child-search').value='';$('print-unfinished').checked=true;
    $('print-classroom').innerHTML='<option value="all">All classrooms</option>'+job.document.classes.map(classroom=>`<option value="${esc(classroom.id)}">${esc(classroom.name)}</option>`).join('');
    $('print-classroom').value=$('review-classroom').value||'all';
  }
  const result=await api(`/api/jobs/${identifier}/print-plan`);
  if(job?.id!==identifier||request!==printChoiceRequest)return;
  printChoiceData=result;renderPrintChoiceScreen();
}
function printShownChildren() {
  const query=libraryText($('print-child-search').value),classId=$('print-classroom').value;
  return job.document.children.filter(child=>(classId==='all'||child.class_id===classId)&&libraryText(`${child.name} ${classes[child.class_id].name}`).includes(query))
    .filter(child=>!$('print-unfinished').checked||printChoiceData.choices.rows.some(row=>row.child_id===child.id&&!printReady(row))
      ||child.orders.some(order=>!job.config.recipes[order.code]));
}
function shownPrintDrafts() {
  const childrenShown=new Set(printShownChildren().map(child=>child.id));
  return printChoiceData.choices.rows.filter(row=>childrenShown.has(row.child_id)&&printDraft(row));
}
function printProductCard(row) {
  const effective=row.current_id||printLine(row)?.asset_id||row.suggested_id||row.candidates[0]?.id;
  const asset=printAsset(effective),ready=printReady(row),draft=printDraft(row);
  return `<section class="print-product ${ready?'is-ready':''}" data-print-product="${esc(row.key)}"><div class="print-product-heading"><strong>${esc(printProductLabel(row.product))}</strong><span>×${row.product.copies} ${row.product.copies===1?'copy':'copies'}</span></div><button class="print-product-preview" data-print-open="${esc(row.key)}" ${printChoiceSaving?'disabled':''}>${asset?`<img loading="lazy" src="/api/jobs/${job.id}/preview/${asset.id}" alt="${esc(asset.name)}"><span>${esc(asset.name)}</span>`:'<span>No assigned source</span>'}</button><span class="print-choice-badge ${ready?'is-ready':''}">${esc(ready?(row.current_id?'Chosen':'Ready · one approved source'):printChoiceLabels[row.status]||row.status)}</span><p>${esc(row.message)}</p><div class="print-product-buttons"><button class="secondary" data-print-open="${esc(row.key)}" ${printChoiceSaving?'disabled':''}>${ready?'Change JPEG':'Choose / compare'}</button>${draft?`<button class="primary" data-print-use="${esc(row.key)}" ${printChoiceSaving||busy()?'disabled':''}>Use suggestion</button>`:''}</div></section>`;
}
function renderPrintChoiceScreen() {
  if(!printChoiceData||job?.id!==printChoiceJob)return;
  $('print-plan').querySelectorAll('details[data-print-child]').forEach(element=>printOpenChildren.set(element.dataset.printChild,element.open));
  const shown=printShownChildren(),drafts=shownPrintDrafts(),allRows=printChoiceData.choices.rows;
  const count=allRows.filter(row=>shown.some(child=>child.id===row.child_id)).length;
  const unresolved=allRows.filter(row=>shown.some(child=>child.id===row.child_id)&&!printReady(row)).length;
  $('print-choice-overview').textContent=`${shown.length} children · ${count} products · ${unresolved} unfinished · ${drafts.length} suggestions to review`;
  $('print-apply-suggestions').textContent=`Apply ${drafts.length} shown suggestion${drafts.length===1?'':'s'}`;
  $('print-apply-suggestions').disabled=printChoiceSaving||busy()||!drafts.length;
  for(const id of ['print-classroom','print-child-search','print-unfinished','reload-plan'])$(id).disabled=printChoiceSaving;
  if(printChoiceSaving)$('export').disabled=true;
  $('print-plan').innerHTML=shown.map((child,index)=>{
    const rows=allRows.filter(row=>row.child_id===child.id),drafts=rows.filter(printDraft),unfinished=rows.filter(row=>!printReady(row));
    const visibleRows=$('print-unfinished').checked?unfinished:rows;
    const unknown=child.orders.filter(order=>!job.config.recipes[order.code]);
    return `<details class="print-choice-child" data-print-child="${esc(child.id)}" ${(printOpenChildren.get(child.id)??index===0)?'open':''}><summary>${referenceURL(child.id)?`<img src="${referenceURL(child.id)}" alt="Reference for ${esc(child.name)}">`:''}<span><strong>${esc(child.name)}</strong><small>${esc(classes[child.class_id].name)} · ${rows.length} products · ${unfinished.length} unfinished · ${drafts.length} suggestions</small></span></summary><div class="print-child-tools"><label><input type="checkbox" data-print-siblings="${esc(child.id)}" ${job.sibling_settings?.[child.id]?'checked':''} ${printChoiceSaving||busy()?'disabled':''}> Cu frate/soră · one shared package; calendar with both siblings</label>${drafts.length?`<button class="secondary" data-print-apply-child="${esc(child.id)}" ${printChoiceSaving||busy()?'disabled':''}>Apply ${drafts.length} suggestions for this child</button>`:''}</div>${unknown.map(order=>`<p class="warning">Package ${esc(order.code)} needs a print recipe.</p>`).join('')}<div class="print-products">${visibleRows.map(printProductCard).join('')||'<p class="quiet">No ordered print products.</p>'}</div></details>`;
  }).join('')||'<p class="quiet">No unfinished products match. Clear the filter to see completed choices.</p>';
  $('print-plan').querySelectorAll('[data-print-open]').forEach(button=>button.onclick=()=>openPrintPicker(button.dataset.printOpen));
  $('print-plan').querySelectorAll('[data-print-use]').forEach(button=>button.onclick=()=>{
    const row=allRows.find(row=>row.key===button.dataset.printUse);void savePrintChoices([row],'suggested');
  });
  $('print-plan').querySelectorAll('[data-print-apply-child]').forEach(button=>button.onclick=()=>void savePrintChoices(allRows.filter(row=>row.child_id===button.dataset.printApplyChild&&printDraft(row)),'suggested'));
  $('print-plan').querySelectorAll('[data-print-siblings]').forEach(input=>input.onchange=guard(()=>saveSiblingSetting(input.dataset.printSiblings,input.checked)));
}
async function mutatePrintChoices(payload,success) {
  if(printChoiceSaving||busy()||!printChoiceData||job?.id!==printChoiceJob)return;
  const identifier=job.id;printChoiceSaving=true;renderPrintChoiceScreen();renderPrintPicker();printChoiceStatus('Saving print choices…');
  try {
    await api(`/api/jobs/${identifier}/print-choices`,{revision:printChoiceData.choices.revision,...payload});
    if(job?.id!==identifier)return;
    $('print-photo-dialog').close();await refresh();await renderPrintChoices();
    if(job?.id===identifier)printChoiceStatus(success);
  }catch(error){
    if(job?.id===identifier){
      try{await refresh();await renderPrintChoices();}catch(refreshError){/* Keep the actionable save error. */}
      if(job?.id===identifier){printChoiceStatus(error.message,true);printPickerError=error.message;}
    }
  }finally{printChoiceSaving=false;renderPrintChoiceScreen();renderPrintPicker();if(job?.id===identifier)renderProgress();}
}
function savePrintChoices(rows,mode) {
  if(!rows.length)return;
  return mutatePrintChoices({mode,items:rows.map(row=>({key:row.key,asset_id:mode==='suggested'?row.suggested_id:row.picked_id}))},`${rows.length} print choice${rows.length===1?'':'s'} saved. Identity approvals and copy counts were kept.`);
}
function savePrintPreference(childId,preferGroup) {
  return mutatePrintChoices({mode:'preference',child_id:childId,prefer_group:preferGroup},'Group-photo preference saved. Existing print choices were kept.');
}
function openPrintPicker(key) {
  if(printChoiceSaving)return;
  printPickerKey=key;printPickerPage=0;printPickerError='';renderPrintPicker();$('print-photo-dialog').showModal();
}
function renderPrintPicker() {
  const row=printChoiceData?.choices.rows.find(row=>row.key===printPickerKey);
  if(!row||job?.id!==printChoiceJob)return;
  const child=children[row.child_id],reference=referenceURL(child.id);
  $('print-photo-title').textContent=child.name+' · '+printProductLabel(row.product);
  $('print-photo-description').textContent=`${classes[child.class_id].name} · ${row.product.copies} printed ${row.product.copies===1?'copy':'copies'} from one selected JPEG`;
  $('print-picker-reference').hidden=!reference;if(reference)$('print-picker-reference').src=reference;
  $('print-picker-message').textContent=printPickerError||row.message+' Print-fit estimates do not change the original JPEG.';
  const pages=Math.max(1,Math.ceil(row.candidates.length/24));printPickerPage=Math.min(printPickerPage,pages-1);
  $('print-photo-options').innerHTML=row.candidates.slice(printPickerPage*24,(printPickerPage+1)*24).map(candidate=>{
    const asset=printAsset(candidate.id),chosen=row.current_id===candidate.id||printLine(row)?.asset_id===candidate.id;
    return `<article class="print-photo-option ${chosen?'is-chosen':''}"><button class="print-option-zoom" data-print-zoom="${esc(candidate.id)}" aria-label="View larger ${esc(asset.name)}"><img loading="lazy" src="/api/jobs/${job.id}/preview/${asset.id}" alt="${esc(asset.name)}"><span>View larger</span></button><strong>${esc(asset.name)}</strong><small>${esc(asset.path)}</small><span class="print-choice-badge">${chosen?'Current choice':row.suggested_id===candidate.id?'Suggested':candidate.approved?'Approved assignment':'Awaiting identity approval'}</span><p>${candidate.reasons.map(esc).join(' ')}</p>${candidate.warnings.map(message=>`<p class="print-fit-warning">${esc(message)}</p>`).join('')}<button class="${chosen?'secondary':'primary'}" data-print-pick="${esc(candidate.id)}" ${printChoiceSaving||busy()||!candidate.approved||!candidate.eligible?'disabled':''}>${candidate.siblings_verified===false?(chosen?'Confirm both siblings & keep JPEG':'Confirm both siblings & use JPEG'):(chosen?'Keep this JPEG':'Use this JPEG')}</button></article>`;
  }).join('')||'<p class="quiet">No images of the required source type are assigned. Use Review child’s assignments to add them.</p>';
  $('print-picker-page').textContent=`${row.candidates.length} assigned candidates · Page ${printPickerPage+1} of ${pages}`;
  $('print-picker-previous').disabled=printChoiceSaving||printPickerPage===0;$('print-picker-next').disabled=printChoiceSaving||printPickerPage>=pages-1;
  $('print-picker-review').disabled=printChoiceSaving;$('print-photo-dialog').querySelector('.dialog-close').disabled=printChoiceSaving;
  $('print-photo-options').querySelectorAll('[data-print-pick]').forEach(button=>button.onclick=()=>void savePrintChoices([{...row,picked_id:button.dataset.printPick}],'manual'));
  $('print-photo-options').querySelectorAll('[data-print-zoom]').forEach(button=>button.onclick=()=>{
    const asset=printAsset(button.dataset.printZoom);$('print-large-title').textContent=child.name+' · '+asset.name;
    $('print-large-image').src=`/api/jobs/${job.id}/preview/${asset.id}`;$('print-large-dialog').showModal();
  });
}
$('print-classroom').onchange=renderPrintChoiceScreen;$('print-child-search').oninput=renderPrintChoiceScreen;$('print-unfinished').onchange=renderPrintChoiceScreen;
$('print-apply-suggestions').onclick=()=>void savePrintChoices(shownPrintDrafts(),'suggested');
$('print-picker-previous').onclick=()=>{printPickerPage--;renderPrintPicker();};$('print-picker-next').onclick=()=>{printPickerPage++;renderPrintPicker();};
$('print-picker-review').onclick=()=>{
  const row=printChoiceData.choices.rows.find(row=>row.key===printPickerKey),child=children[row.child_id];
  $('print-photo-dialog').close();switchTab('review');setSchoolReviewView('classrooms');$('review-classroom').value=child.class_id;renderClassroomReview();
  const element=[...$('classroom-children').querySelectorAll('details[data-child]')].find(element=>element.dataset.child===child.id);
  if(element){element.open=true;element.scrollIntoView({block:'center',behavior:'smooth'});}
};
$('print-photo-dialog').addEventListener('cancel',event=>{if(printChoiceSaving)event.preventDefault();});
