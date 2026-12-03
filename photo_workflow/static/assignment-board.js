'use strict';
let assignmentJob=null,assignmentPage=0,assignmentSaving=false,assignmentDrag=null;
let assignmentSelected=new Map();
let assignmentLastChild=null;
let assignmentPointer=null,assignmentSuppressClick=false;
const assignmentPageSize=24;
const assignableUnsorted=asset=>reviewable(asset)&&asset.role!=='excluded'&&!asset.assigned.length;

function assignmentStatus(message,error=false) {
  $('assignment-board-status').textContent=message;
  $('assignment-board-status').hidden=!message;
  $('assignment-board-status').classList.toggle('assignment-error',error);
}
function clearAssignmentDrag() {
  if(assignmentPointer?.frame)cancelAnimationFrame(assignmentPointer.frame);
  if(assignmentPointer?.element.hasPointerCapture(assignmentPointer.pointerId))assignmentPointer.element.releasePointerCapture(assignmentPointer.pointerId);
  assignmentPointer=null;
  assignmentDrag=null;
  document.getElementById('assignment-drag-ghost')?.remove();
  $('assignment-board').classList.remove('is-dragging');
  $('assignment-children').querySelectorAll('.is-drop-target').forEach(element=>element.classList.remove('is-drop-target'));
}
function updateAssignmentSelection() {
  const disabled=assignmentSaving||busy();
  $('assignment-selection-count').textContent=`${assignmentSelected.size} selected across all pages`;
  $('assignment-clear').disabled=disabled||!assignmentSelected.size;
  $('assignment-images').querySelectorAll('[data-assignment-image]').forEach(element=>{
    const selected=assignmentSelected.has(element.dataset.assignmentImage);
    element.classList.toggle('is-selected',selected);
    element.querySelector('input').checked=selected;
  });
  $('assignment-children').querySelectorAll('[data-assign-selected]').forEach(button=>{
    button.disabled=disabled||!assignmentSelected.size;
    button.textContent=assignmentSelected.size?`Assign ${assignmentSelected.size} selected`:'Assign selected';
  });
}
function prepareAssignmentBoard() {
  if(assignmentJob===job.id)return;
  assignmentJob=job.id;assignmentPage=0;assignmentSelected.clear();assignmentLastChild=null;clearAssignmentDrag();
  $('assignment-image-search').value='';$('assignment-child-search').value='';assignmentStatus('');
  $('assignment-image-role').innerHTML='<option value="all">All image types</option>'+Object.entries(roleNames).filter(([role])=>role!=='excluded').map(([role,label])=>`<option value="${esc(role)}">${esc(label)}</option>`).join('');
  $('assignment-classroom').innerHTML='<option value="all">All classrooms</option>'+job.document.classes.map(classroom=>`<option value="${esc(classroom.id)}">${esc(classroom.name)}</option>`).join('');
  $('assignment-classroom').value=$('review-classroom').value||'all';
}
function renderAssignmentBoard() {
  if(!job||schoolReviewView!=='assign')return;
  prepareAssignmentBoard();
  const unsorted=job.assets.filter(assignableUnsorted),byId=new Map(unsorted.map(asset=>[asset.id,asset]));
  for(const [id,item] of assignmentSelected)if(byId.get(id)?.review_revision!==item.revision)assignmentSelected.delete(id);
  const query=libraryText($('assignment-image-search').value),role=$('assignment-image-role').value;
  const images=unsorted.filter(asset=>(role==='all'||asset.role===role)&&libraryText(asset.path).includes(query)).sort((a,b)=>a.path.localeCompare(b.path));
  const pages=Math.max(1,Math.ceil(images.length/assignmentPageSize));assignmentPage=Math.min(assignmentPage,pages-1);
  const disabled=assignmentSaving||busy(),imageScroll=$('assignment-images').scrollTop,childScroll=$('assignment-children').scrollTop;
  const unreadable=job.assets.filter(asset=>!asset.blocked&&asset.review!=='rejected'&&asset.error).length;
  $('assignment-images-count').textContent=`${images.length} shown · ${unsorted.length} unsorted in this school${unreadable?` · ${unreadable} need file correction`:''}`;
  $('assignment-images').innerHTML=images.slice(assignmentPage*assignmentPageSize,(assignmentPage+1)*assignmentPageSize).map(asset=>
    `<article class="assignment-image" data-assignment-image="${esc(asset.id)}" draggable="false" aria-disabled="${disabled}" title="Drag ${esc(asset.name)} onto a child"><button class="assignment-preview" data-assignment-preview="${esc(asset.id)}" aria-label="Review ${esc(asset.name)}" draggable="false" ${disabled?'disabled':''}><img loading="lazy" src="/api/jobs/${job.id}/preview/${asset.id}" alt="${esc(asset.name)}" draggable="false"><span>${esc(roleNames[asset.role]||asset.role)} · Drag or view larger</span></button><label title="${esc(asset.path)}"><input type="checkbox" data-assignment-select="${esc(asset.id)}" aria-label="Select ${esc(asset.name)}" ${disabled?'disabled':''}><span>${esc(asset.name)}</span></label><small>${esc(asset.path)}</small></article>`
  ).join('')||'<p class="assignment-empty">No unsorted images match. Try another image type or filename, or use Refresh after processing.</p>';
  $('assignment-page').textContent=`Page ${assignmentPage+1} of ${pages}`;
  $('assignment-previous').disabled=disabled||assignmentPage===0;$('assignment-next').disabled=disabled||assignmentPage>=pages-1;
  const classId=$('assignment-classroom').value,childQuery=libraryText($('assignment-child-search').value);
  const roster=job.document.children.filter(child=>(classId==='all'||child.class_id===classId)&&libraryText(`${child.name} ${classes[child.class_id].name}`).includes(childQuery)).sort((a,b)=>a.name.localeCompare(b.name));
  $('assignment-children-count').textContent=`${roster.length} children · Drop onto their card`;
  $('assignment-children').innerHTML=roster.map(child=>
    `<article class="assignment-child ${missingDesigns(child.id).length?'child-missing-designs':''} ${assignmentLastChild===child.id?'assignment-last-child':''}" data-assignment-child="${esc(child.id)}" aria-label="Drop images onto ${esc(child.name)}"><div class="assignment-child-heading">${referenceURL(child.id)?`<button class="assignment-reference-button" data-assignment-reference="${esc(child.id)}" aria-label="View larger reference for ${esc(child.name)}" title="View larger reference" draggable="false"><img loading="lazy" src="${referenceURL(child.id)}" alt="Reference for ${esc(child.name)}" draggable="false"></button>`:'<span class="assignment-no-reference">No portrait</span>'}<div><h4>${esc(child.name)}</h4><p>${esc(classes[child.class_id].name)}</p>${childRequirementsText(child.id,'')}</div></div><div class="assignment-child-actions"><button class="secondary" data-assignment-review="${esc(child.id)}">Review child</button><button class="primary" data-assign-selected="${esc(child.id)}" disabled>Assign selected</button></div></article>`
  ).join('')||'<p class="assignment-empty">No children match this classroom or search.</p>';
  for(const id of ['assignment-image-search','assignment-image-role','assignment-classroom','assignment-child-search','assignment-refresh'])$(id).disabled=disabled;
  $('assignment-children').querySelectorAll('[data-assignment-reference]').forEach(button=>button.onclick=()=>{
    const child=children[button.dataset.assignmentReference],url=referenceURL(child.id);
    if(!url)return;
    $('assignment-reference-title').textContent=child.name;
    $('assignment-reference-class').textContent=classes[child.class_id].name;
    $('assignment-reference-image').src=url;
    $('assignment-reference-image').alt='Reference portrait for '+child.name;
    $('assignment-reference-dialog').showModal();
  });
  $('assignment-children').querySelectorAll('[data-assignment-review]').forEach(button=>{
    button.disabled=assignmentSaving;
    button.onclick=()=>{
      const child=children[button.dataset.assignmentReview];
      setSchoolReviewView('classrooms');$('review-classroom').value=child.class_id;renderClassroomReview();
      const row=[...$('classroom-children').querySelectorAll('details')].find(element=>element.dataset.child===child.id);
      if(row){row.open=true;row.scrollIntoView({block:'center',behavior:'smooth'});}
    };
  });
  $('assignment-images').querySelectorAll('[data-assignment-select]').forEach(input=>input.onchange=()=>{
    const asset=byId.get(input.dataset.assignmentSelect);
    if(input.checked){
      if(assignmentSelected.size>=500){input.checked=false;assignmentStatus('Select up to 500 images at a time.',true);return;}
      assignmentSelected.set(asset.id,{id:asset.id,revision:asset.review_revision});
    }else assignmentSelected.delete(asset.id);
    updateAssignmentSelection();
  });
  $('assignment-images').querySelectorAll('[data-assignment-preview]').forEach(button=>button.onclick=()=>openReview(button.dataset.assignmentPreview));
  $('assignment-images').querySelectorAll('[data-assignment-image]').forEach(element=>{
    element.onpointerdown=event=>{
      assignmentSuppressClick=false;
      if(event.button!==0||assignmentSaving||busy()||event.target.closest('input,label'))return;
      const asset=byId.get(element.dataset.assignmentImage);
      assignmentPointer={pointerId:event.pointerId,element,asset,startX:event.clientX,startY:event.clientY,x:event.clientX,y:event.clientY};
    };
  });
  $('assignment-children').querySelectorAll('[data-assign-selected]').forEach(button=>button.onclick=()=>void assignBoardImages(button.dataset.assignSelected,[...assignmentSelected.values()]));
  updateAssignmentSelection();$('assignment-images').scrollTop=imageScroll;$('assignment-children').scrollTop=childScroll;
}
function assignmentDropTarget(x,y) {
  return document.elementFromPoint(x,y)?.closest('[data-assignment-child]');
}
function assignmentDragFrame() {
  if(!assignmentPointer||!assignmentDrag)return;
  const {x,y}=assignmentPointer;
  for(const id of ['assignment-images','assignment-children']) {
    const pane=$(id),rect=pane.getBoundingClientRect();
    if(x>=rect.left&&x<=rect.right&&y>=rect.top&&y<=rect.bottom){
      if(y<rect.top+35)pane.scrollTop-=8;
      else if(y>rect.bottom-35)pane.scrollTop+=8;
    }
  }
  const target=assignmentDropTarget(x,y);
  $('assignment-children').querySelectorAll('[data-assignment-child]').forEach(element=>element.classList.toggle('is-drop-target',element===target));
  assignmentPointer.frame=requestAnimationFrame(assignmentDragFrame);
}
document.addEventListener('pointermove',event=>{
  const pointer=assignmentPointer;
  if(!pointer||event.pointerId!==pointer.pointerId)return;
  pointer.x=event.clientX;pointer.y=event.clientY;
  if(!assignmentDrag) {
    if(Math.hypot(pointer.x-pointer.startX,pointer.y-pointer.startY)<6)return;
    if(assignmentSaving||busy()){clearAssignmentDrag();return;}
    if(!assignmentSelected.has(pointer.asset.id)){
      assignmentSelected.clear();assignmentSelected.set(pointer.asset.id,{id:pointer.asset.id,revision:pointer.asset.review_revision});updateAssignmentSelection();
    }
    assignmentDrag={job:job.id,items:[...assignmentSelected.values()]};
    pointer.element.setPointerCapture(pointer.pointerId);
    const ghost=document.createElement('div');ghost.id='assignment-drag-ghost';ghost.setAttribute('aria-hidden','true');
    ghost.innerHTML=`<img src="/api/jobs/${job.id}/preview/${pointer.asset.id}" alt=""><span>${assignmentDrag.items.length} image${assignmentDrag.items.length===1?'':'s'}</span>`;
    document.body.append(ghost);$('assignment-board').classList.add('is-dragging');assignmentDragFrame();
  }
  event.preventDefault();
  const ghost=$('assignment-drag-ghost');ghost.style.left=(pointer.x+14)+'px';ghost.style.top=(pointer.y+14)+'px';
},{passive:false});
document.addEventListener('pointerup',event=>{
  if(!assignmentPointer||event.pointerId!==assignmentPointer.pointerId)return;
  const drag=assignmentDrag,target=drag&&assignmentDropTarget(event.clientX,event.clientY);
  if(drag){event.preventDefault();assignmentSuppressClick=true;}
  clearAssignmentDrag();
  if(target&&drag.job===job?.id&&!assignmentSaving&&!busy())void assignBoardImages(target.dataset.assignmentChild,drag.items);
});
document.addEventListener('pointercancel',clearAssignmentDrag);
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&assignmentPointer){event.preventDefault();clearAssignmentDrag();}});
$('assignment-images').addEventListener('click',event=>{
  if(assignmentSuppressClick&&event.detail>0){assignmentSuppressClick=false;event.preventDefault();event.stopImmediatePropagation();}
},true);
async function assignBoardImages(childId,items) {
  if(assignmentSaving||busy()||!items.length||assignmentJob!==job?.id||!children[childId])return;
  const identifier=job.id,childName=children[childId].name;
  assignmentSaving=true;renderAssignmentBoard();assignmentStatus(`Adding ${items.length} image${items.length===1?'':'s'} to ${childName}…`);
  try {
    const result=await api(`/api/jobs/${identifier}/add-to-child`,{child_id:childId,scope:'unsorted',items});
    if(job?.id!==identifier)return;
    for(const item of items)assignmentSelected.delete(item.id);
    assignmentLastChild=childId;await refresh();
    if(job?.id===identifier)assignmentStatus(`${result.added} image${result.added===1?'':'s'} added to ${childName}. Pending review—use Review child to check and approve.`);
  }catch(error){
    if(job?.id===identifier){
      try{await refresh();}catch(refreshError){/* Keep the original, actionable assignment error. */}
      if(job?.id===identifier)assignmentStatus(error.message,true);
    }
  }finally{assignmentSaving=false;renderAssignmentBoard();}
}
$('assignment-image-search').oninput=()=>{assignmentPage=0;$('assignment-images').scrollTop=0;renderAssignmentBoard();};
$('assignment-image-role').onchange=()=>{assignmentPage=0;$('assignment-images').scrollTop=0;renderAssignmentBoard();};
$('assignment-classroom').onchange=()=>{$('assignment-children').scrollTop=0;renderAssignmentBoard();};
$('assignment-child-search').oninput=()=>{$('assignment-children').scrollTop=0;renderAssignmentBoard();};
$('assignment-previous').onclick=()=>{assignmentPage--;$('assignment-images').scrollTop=0;renderAssignmentBoard();};
$('assignment-next').onclick=()=>{assignmentPage++;$('assignment-images').scrollTop=0;renderAssignmentBoard();};
$('assignment-clear').onclick=()=>{assignmentSelected.clear();updateAssignmentSelection();};
$('assignment-refresh').onclick=guard(async()=>{clearAssignmentDrag();await refresh();assignmentStatus('Images and children refreshed.');});
