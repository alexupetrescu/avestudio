'use strict';
let childPhotoTarget=null,childPhotoJob=null,childPhotoPage=0,childPhotoBusy=false;
let childPhotoSelection=new Map();
const childPhotoPageSize=24;
function childPhotoCandidates() {
  if(!job||job.id!==childPhotoJob)return [];
  const query=libraryText($('child-photos-search').value),scope=$('child-photos-scope').value,role=$('child-photos-role').value;
  return job.assets.filter(asset=>reviewable(asset)&&asset.role!=='excluded'&&!asset.assigned.includes(childPhotoTarget)
    &&(scope==='all'||!asset.assigned.length)&&(role==='all'||asset.role===role)&&libraryText(asset.path).includes(query))
    .sort((a,b)=>a.path.localeCompare(b.path));
}
function updateChildPhotoSelection() {
  $('child-photos-selected').textContent=`${childPhotoSelection.size} selected across all pages`;
  $('child-photos-add').textContent=childPhotoSelection.size?`Add ${childPhotoSelection.size} selected image${childPhotoSelection.size===1?'':'s'}`:'Add selected images';
  $('child-photos-add').disabled=childPhotoBusy||!childPhotoSelection.size||busy();
  $('child-photos-clear').disabled=childPhotoBusy||!childPhotoSelection.size;
}
function renderChildPhotoPicker() {
  const assets=childPhotoCandidates(),pages=Math.max(1,Math.ceil(assets.length/childPhotoPageSize));
  childPhotoPage=Math.min(childPhotoPage,pages-1);
  $('child-photos-grid').innerHTML=assets.slice(childPhotoPage*childPhotoPageSize,(childPhotoPage+1)*childPhotoPageSize).map(asset=>
    `<article class="child-picker-image ${childPhotoSelection.has(asset.id)?'is-selected':''}"><button class="child-picker-zoom" data-zoom-child-photo="${esc(asset.id)}" aria-label="View larger ${esc(asset.name)}"><img loading="lazy" src="/api/jobs/${job.id}/preview/${asset.id}" alt="${esc(asset.name)}"><span>View larger</span></button><label title="${esc(asset.path)}"><input type="checkbox" data-select-child-photo="${esc(asset.id)}" ${childPhotoSelection.has(asset.id)?'checked':''} ${childPhotoBusy?'disabled':''}><span>${esc(asset.name)}</span></label><small>${esc(roleNames[asset.role]||asset.role)}</small>${asset.assigned.length?`<small>Also assigned to ${esc(asset.assigned.map(id=>children[id]?.name||id).join(', '))}</small>`:'<small>Unsorted</small>'}</article>`
  ).join('')||`<p class="quiet">${job.assets.length?'No images match these filters. Try All school images to add a shared photo.':'Scan the school’s JPEG folder first, then return here to choose photos.'}</p>`;
  $('child-photos-grid').scrollTop=0;
  $('child-photos-grid').querySelectorAll('[data-select-child-photo]').forEach(input=>input.onchange=()=>{
    const asset=job.assets.find(item=>item.id===input.dataset.selectChildPhoto);
    if(input.checked){if(childPhotoSelection.size>=500){input.checked=false;$('child-photos-status').textContent='Add up to 500 images at a time.';return;}childPhotoSelection.set(asset.id,{id:asset.id,revision:asset.review_revision});}
    else childPhotoSelection.delete(asset.id);
    input.closest('article').classList.toggle('is-selected',input.checked);updateChildPhotoSelection();
  });
  $('child-photos-grid').querySelectorAll('[data-zoom-child-photo]').forEach(button=>button.onclick=()=>{
    const asset=job.assets.find(item=>item.id===button.dataset.zoomChildPhoto),reference=referenceURL(childPhotoTarget);
    $('child-photo-preview-title').textContent=children[childPhotoTarget].name+' · '+asset.name;
    $('child-photo-preview-image').src=`/api/jobs/${job.id}/preview/${asset.id}`;
    $('child-photo-preview-caption').textContent=asset.path;
    $('child-photo-preview-reference').hidden=!reference;
    if(reference)$('child-photo-preview-reference').querySelector('img').src=reference;
    $('child-photo-preview').showModal();
  });
  $('child-photos-page').textContent=`${assets.length} image${assets.length===1?'':'s'} · Page ${childPhotoPage+1} of ${pages}`;
  $('child-photos-previous').disabled=childPhotoBusy||childPhotoPage===0;
  $('child-photos-next').disabled=childPhotoBusy||childPhotoPage>=pages-1;
  for(const id of ['child-photos-search','child-photos-scope','child-photos-role','child-photos-refresh'])$(id).disabled=childPhotoBusy;
  $('child-photos-dialog').querySelector('.dialog-close').disabled=childPhotoBusy;
  updateChildPhotoSelection();
}
async function openChildPhotoPicker(childId) {
  if(busy()||childPhotoBusy)return;
  await refresh();
  if(!children[childId]||busy())return;
  childPhotoTarget=childId;childPhotoJob=job.id;childPhotoPage=0;childPhotoSelection=new Map();
  $('child-photos-title').textContent='Add photos to '+children[childId].name;
  $('child-photos-class').textContent=classes[children[childId].class_id].name;
  const reference=referenceURL(childId);$('child-photos-reference').hidden=!reference;if(reference)$('child-photos-reference').src=reference;
  $('child-photos-search').value='';$('child-photos-scope').value='unsorted';
  $('child-photos-role').innerHTML='<option value="all">All image types</option>'+Object.entries(roleNames).filter(([role])=>role!=='excluded').map(([role,label])=>`<option value="${esc(role)}">${esc(label)}</option>`).join('');
  $('child-photos-status').textContent='Select this child’s photos, calendars or cards. Use View larger to compare against the reference.';
  renderChildPhotoPicker();$('child-photos-dialog').showModal();
}
$('child-photos-search').oninput=()=>{childPhotoPage=0;renderChildPhotoPicker();};
$('child-photos-role').onchange=()=>{childPhotoPage=0;renderChildPhotoPicker();};
$('child-photos-scope').onchange=()=>{childPhotoPage=0;childPhotoSelection.clear();renderChildPhotoPicker();};
$('child-photos-previous').onclick=()=>{childPhotoPage--;renderChildPhotoPicker();};
$('child-photos-next').onclick=()=>{childPhotoPage++;renderChildPhotoPicker();};
$('child-photos-clear').onclick=()=>{childPhotoSelection.clear();renderChildPhotoPicker();};
$('child-photos-refresh').onclick=guard(async()=>{await refresh();childPhotoSelection.clear();renderChildPhotoPicker();$('child-photos-status').textContent='Images refreshed. Select the photos you want to add.';});
$('child-photos-add').onclick=async()=>{
  if(childPhotoBusy||!childPhotoSelection.size)return;
  childPhotoBusy=true;renderChildPhotoPicker();$('child-photos-status').textContent='Adding the selected images…';
  try {
    const result=await api(`/api/jobs/${childPhotoJob}/add-to-child`,{child_id:childPhotoTarget,scope:$('child-photos-scope').value,items:[...childPhotoSelection.values()]});
    $('child-photos-dialog').close();await refresh();
    $('classroom-children').querySelectorAll('details').forEach(element=>{if(element.dataset.child===childPhotoTarget)element.open=true;});
    notice(`${result.added} image${result.added===1?'':'s'} added. Check this child’s images, then approve them.`);
  } catch(error) {$('child-photos-status').textContent=error.message;}
  finally {childPhotoBusy=false;renderChildPhotoPicker();}
};
$('child-photos-dialog').addEventListener('cancel',event=>{if(childPhotoBusy)event.preventDefault();});
