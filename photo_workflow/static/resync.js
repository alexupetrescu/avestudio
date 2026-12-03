'use strict';
let resyncFile=null,resyncPreview=null,resyncBusy=false,resyncTarget=null;
function renderResyncPreview() {
  const preview=resyncPreview;
  $('resync-apply').disabled=resyncBusy||!preview?.changed;
  if(!preview){$('resync-preview').replaceChildren();return;}
  const names=Object.fromEntries(preview.classrooms.map(c=>[c.id,c.name]));
  $('resync-preview').innerHTML=`<p><strong>${esc(preview.classrooms.map(c=>c.name).join(' · '))}</strong></p><p>${preview.children_added} children added · ${preview.children_removed} removed · ${preview.children_changed} updated · ${preview.portrait_changes} portrait changes</p>${preview.classroom_changes.length?`<p>Classroom or package definitions updated: ${esc(preview.classroom_changes.map(c=>c.name).join(', '))}</p>`:''}${preview.ignored_classrooms?`<p class="quiet">${preview.ignored_classrooms} other classrooms in this ZIP are left out. Add them separately with Add classrooms.</p>`:''}${preview.local_portraits_kept?`<p class="quiet">${preview.local_portraits_kept} locally chosen portraits kept.</p>`:''}${preview.requires_matching?'<p class="warning">The roster or recognition references changed. Check references, then run face matching again. Existing manual reviews stay saved.</p>':'<p class="quiet">Existing photo approvals are kept. Package and name updates do not need another recognition run.</p>'}<div class="resync-changes">${preview.changes.map(child=>`<div><strong>${esc(child.name)}</strong><small>${esc(names[child.class_id]||'')}</small><p>${child.changes.map(esc).join('<br>')}</p></div>`).join('')}</div>`;
}
function openResync() {
  if(!job||busy()||resyncBusy)return;
  resyncTarget=job.id;resyncFile=null;resyncPreview=null;
  $('resync-zip').value='';$('resync-status').textContent='Check avestudio.ro to preview the current classroom data. Nothing is updated yet.';
  renderResyncPreview();$('resync-dialog').showModal();
}
async function resyncTask(action) {
  if(resyncBusy)return;resyncBusy=true;$('resync-choose').disabled=true;$('resync-dialog').querySelector('.dialog-close').disabled=true;renderResyncPreview();
  try {await action();}catch(error){$('resync-status').textContent=error.message;resyncPreview=null;}
  finally {resyncBusy=false;$('resync-choose').disabled=false;$('resync-dialog').querySelector('.dialog-close').disabled=false;renderResyncPreview();}
}
$('resync-open').onclick=openResync;
$('resync-choose').onclick=()=>{$('resync-zip').value='';$('resync-zip').click();};
async function previewResyncFile(file) {
  resyncFile=file;resyncPreview=null;if(!resyncFile)return;
  $('resync-status').textContent='Reading refreshed ZIP and comparing it with your saved school…';
  resyncPreview=await api(`/api/jobs/${resyncTarget}/resync-preview`,resyncFile,true);
  $('resync-status').textContent=resyncPreview.changed?`${resyncFile.name} · Review the changes, then apply them.`:'This ZIP already matches your saved data. No updates are needed.';
}
$('resync-zip').onchange=()=>resyncTask(()=>previewResyncFile($('resync-zip').files[0]));
$('resync-apply').onclick=()=>resyncTask(async()=>{
  if(!resyncPreview?.changed||!resyncFile)return;
  $('resync-status').textContent='Saving a recovery snapshot and applying the updates…';
  const result=await api(`/api/jobs/${resyncTarget}/resync?expected=${encodeURIComponent(resyncPreview.preview_revision)}`,resyncFile,true);
  $('resync-dialog').close();await refresh();
  notice(result.requires_matching?'Website data updated. Check references and rerun matching; saved manual reviews are kept.':'Website data updated. Existing photo approvals are kept. Create a new export to use the updated names and orders.');
});
$('resync-dialog').addEventListener('cancel',event=>{if(resyncBusy)event.preventDefault();});
