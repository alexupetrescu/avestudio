'use client';

import { useCallback, useState, type Ref } from 'react';
import PhotoUploader, { type PhotoPickerHandle } from './PhotoUploader';
import { childPath, crmChildName, type CrmChild } from '@/lib/crm-api';

export default function QuickPhotoUpload({ classId, child, onUploaded, onPendingChange, onClose, pickerRef }: {
  classId: string; child: CrmChild; onUploaded: () => void;
  onPendingChange: (pending: boolean) => void; onClose: () => void;
  pickerRef?: Ref<PhotoPickerHandle>;
}) {
  const [kind, setKind] = useState('reference');
  const [pending, setPending] = useState(false);
  const updatePending = useCallback((value: boolean) => { setPending(value); onPendingChange(value); }, [onPendingChange]);
  return <section id={`quick-photo-${child.id}`} className="crm-quick-photo" aria-label={`Fotografie pentru ${child.last_name} ${child.first_name}`}>
    <div className="crm-quick-heading"><h3>Adaugă foto · {crmChildName(child)}</h3><button type="button" className="crm-button crm-small" disabled={pending} onClick={onClose}>Închide</button></div>
    <label className="crm-photo-kind">Tip fotografie<select value={kind} disabled={pending} onChange={event => setKind(event.target.value)}>
      <option value="reference">Portret · {child.first_name}</option>{child.with_sibling && child.sibling_first_name && <option value="sibling">Portret · {child.sibling_first_name}</option>}<option value="photos">Fotografii în album</option>
    </select></label>
    <p className="crm-help">{kind !== 'photos' ? `Portret clar doar cu ${kind === 'sibling' ? child.sibling_first_name : child.first_name}, cu fața vizibilă.` : 'Aceste fotografii ajung direct în albumul comun.'}</p>
    <PhotoUploader key={kind} pickerRef={pickerRef} path={`${childPath(classId, child.id)}${kind === 'photos' ? 'photos' : 'reference'}/`} reference={kind !== 'photos'} referencePerson={kind === 'sibling' ? 'sibling' : 'primary'} onUploaded={onUploaded} onPendingChange={updatePending} />
  </section>;
}
