'use client';

import { useState, type FormEvent } from 'react';
import { crmApi, errorText, type CrmChild } from '@/lib/crm-api';
import type { SessionPackageOffer } from '@/lib/api';
import PackageQuantity from '@/components/PackageQuantity';
import { hasBasePackage, formatMoney, packagePatch, quantityPatch, packageQuantity, packageTotal, selectedPackages } from '@/lib/crm-packages';

export default function ChildForm({ path, child, offers, onSaved, onCancel }: {
  path: string; child?: CrmChild; offers: SessionPackageOffer[]; onSaved: (child: CrmChild) => void; onCancel?: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const legacy = child?.with_sibling && !child.sibling_first_name ? child.first_name.split(/\s*[&+]\s*/) : [];
  const separated = legacy.length === 2 && legacy.every(part => part.trim());
  const [withSibling, setWithSibling] = useState(child?.with_sibling ?? false);
  const [firstName, setFirstName] = useState(separated ? legacy[0].trim() : child?.first_name || '');
  const [siblingName, setSiblingName] = useState(separated ? legacy[1].trim() : child?.sibling_first_name || '');
  function changeSibling(value: boolean) {
    setWithSibling(value);
    const parts = firstName.split(/\s*[&+]\s*/);
    if (value && !siblingName && parts.length === 2 && parts.every(part => part.trim())) {
      setFirstName(parts[0].trim()); setSiblingName(parts[1].trim());
    }
  }
  const [packages, setPackages] = useState(() => selectedPackages(child, offers));
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true); setError('');
    try {
      const result = await crmApi<{ child: CrmChild }>(path, {
        method: child ? 'PATCH' : 'POST', body: JSON.stringify({ ...Object.fromEntries(form), with_sibling: form.get('with_sibling') === 'on', ...packages }),
      });
      onSaved(result.child);
    } catch (error) { setError(errorText(error)); }
    finally { setBusy(false); }
  }
  return <form className="crm-form" onSubmit={submit}>
    <div className="crm-form-columns">
      <label>Nume<input name="last_name" autoComplete="off" defaultValue={child?.last_name} autoFocus={!child} required maxLength={120} /></label>
      <label>Prenume copil<input name="first_name" autoComplete="off" value={firstName} onChange={event => setFirstName(event.target.value)} required maxLength={120} /></label>
    </div>
    <label className="crm-sibling-choice"><span><input type="checkbox" name="with_sibling" checked={withSibling} onChange={event => changeSibling(event.target.checked)} /> Cu frate/soră</span><small>Un singur pachet și album comun; calendarul preferă o fotografie cu ambii copii.</small></label>
    <div className="crm-sibling-fields" hidden={!withSibling}><label>Prenume frate/soră<input name="sibling_first_name" autoComplete="off" value={siblingName} onChange={event => setSiblingName(event.target.value)} required={withSibling} maxLength={120} /></label><p className="crm-help">După salvare, adaugă câte un portret separat în fișa copiilor. Cantitatea pachetului rămâne cea aleasă mai jos.</p></div>
    <fieldset className="crm-package-options" disabled={busy}><legend>Pachetele copilului</legend>
      {offers.map(item => <div key={item.id} className={`package-choice${packages.package_ids.includes(item.id) ? ' is-selected' : ''}`}><label><input type={item.kind === 'base' ? 'radio' : 'checkbox'} name={item.kind === 'base' ? 'base_package' : undefined} value={item.id} checked={packages.package_ids.includes(item.id)} disabled={(!item.available && !packages.package_ids.includes(item.id)) || (item.kind === 'extra' && !hasBasePackage(packages, offers) && !packages.package_ids.includes(item.id))} onChange={() => setPackages(current => packagePatch(current, item.id, offers))} />
        <span><strong>{item.code}</strong> {item.name} · {formatMoney(item.price)} lei/buc.{!item.available && ' · indisponibil pentru comenzi noi'}</span></label>
        <PackageQuantity quantity={packageQuantity(packages, item.id)} label={`Cantitate ${item.code}`} max={item.available ? 99 : packageQuantity(packages, item.id)} onChange={quantity => setPackages(current => quantityPatch(current, item.id, quantity, offers))} /></div>)}
      <p className="crm-help">Alege un pachet de bază și opționalele dorite. Poți comanda mai multe exemplare: A ×2, C ×3.</p>
    </fieldset>
    <p className="crm-form-total">Total: <strong>{formatMoney(packageTotal(packages, offers))} lei</strong></p>
    {child ? <label>Observații <span className="crm-optional">(opțional)</span><textarea name="notes" defaultValue={child.notes} maxLength={255} rows={2} /></label>
      : <details className="crm-notes"><summary>Observații (opțional)</summary><label><span className="crm-sr-only">Observații</span><textarea name="notes" maxLength={255} rows={2} /></label></details>}
    {!hasBasePackage(packages, offers) && !offers.some(item => item.kind === 'base' && item.available) && <p className="crm-help">Nu există un pachet de bază disponibil. Contactează administratorul.</p>}
    {error && <p className="crm-error" role="alert">{error}</p>}
    <div className="crm-actions"><button className="crm-button crm-primary" disabled={busy || !hasBasePackage(packages, offers)}>{busy ? 'Se salvează…' : child ? 'Salvează modificările' : 'Adaugă copilul'}</button>
      {onCancel && <button className="crm-button" type="button" onClick={onCancel} disabled={busy}>Renunță</button>}</div>
  </form>;
}
