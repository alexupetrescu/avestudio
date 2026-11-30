'use strict';
document.addEventListener('DOMContentLoaded', () => {
  const form=document.getElementById('workflow-import-form');
  if(!form)return;
  const status=document.getElementById('workflow-status'), button=document.getElementById('workflow-upload');
  const progress=document.getElementById('workflow-progress'), links=document.getElementById('workflow-review-link');
  const token=form.querySelector('[name=csrfmiddlewaretoken]').value;
  form.addEventListener('submit', async event=>{
    event.preventDefault();button.disabled=true;links.replaceChildren();
    try {
      const manifestFile=document.getElementById('return-manifest').files[0];
      if(!manifestFile || manifestFile.size>16*1024*1024)throw new Error('Choose album-return.json (maximum 16 MB).');
      const manifest=JSON.parse(await manifestFile.text());
      if(manifest.format!=='avestudio-album-return-v1')throw new Error('This is not a Photo Desk return manifest.');
      const files=new Map([...document.getElementById('return-folder').files].map(file=>[file.webkitRelativePath.split('/').slice(1).join('/'),file]));
      const missing=manifest.entries.filter(entry=>!files.has(entry.path));
      if(missing.length)throw new Error(`${missing.length} photos are missing. Select the completed export folder containing album-return.json.`);
      status.textContent='Preparing a draft delivery…';
      const response=await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':token},body:JSON.stringify(manifest)});
      const delivery=await response.json();if(!response.ok)throw new Error(delivery.error||'Could not prepare the draft delivery.');
      const link=document.createElement('a');link.href=delivery.review_url;link.textContent='Open final delivery review';links.append(link);
      progress.hidden=false;progress.max=delivery.files.length;progress.value=0;
      for(const [index,entry] of delivery.files.entries()) {
        if(!entry.uploaded) {
          const body=new FormData();body.append('image',files.get(entry.path));
          const upload=await fetch(entry.url,{method:'POST',headers:{'X-CSRFToken':token},body});
          const result=await upload.json();if(!upload.ok)throw new Error(result.error||'Upload failed. Select the same export again to resume.');
        }
        progress.value=index+1;status.textContent=`${index+1} / ${delivery.files.length} photos saved in the draft delivery.`;
      }
      status.textContent=delivery.status==='published'?'This batch was already published.':'Upload complete. Open final review and publish only after checking the assignments.';
    } catch(error) {status.textContent=error.message;}
    finally {button.disabled=false;}
  });
});
