'use client';

import Link from 'next/link';
import { use, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import ChildForm from '@/components/crm/ChildForm';
import PackageQuantity from '@/components/PackageQuantity';
import QuickPhotoUpload from '@/components/crm/QuickPhotoUpload';
import { type PhotoPickerHandle } from '@/components/crm/PhotoUploader';
import CrmSortSelect, { useCrmSort } from '@/components/crm/CrmSortSelect';
import useCrmOrders from '@/components/crm/useCrmOrders';
import { childPath, classPath, crmApi, crmChildName, errorText, type CrmChild, type CrmClass } from '@/lib/crm-api';
import { formatMoney, hasBasePackage, packageQuantity } from '@/lib/crm-packages';
import { addedAtLabel, compareCrmItems, matchesCrmSearch } from '@/lib/crm-list';

export default function CrmClassPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [data, setData] = useState<{ class: CrmClass; children: CrmChild[] } | null>(null);
  const [error, setError] = useState('');
  const [orderError, setOrderError] = useState('');
  const [search, setSearch] = useState('');
  const [sort, setSort] = useCrmSort('crm-roster-sort', 'oldest');
  const [adding, setAdding] = useState(false);
  const [editingChild, setEditingChild] = useState<string | null>(null);
  const [newChildVersion, setNewChildVersion] = useState(0);
  const [notice, setNotice] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [quickChild, setQuickChild] = useState<string | null>(null);
  const [uploadPending, setUploadPending] = useState(false);
  const photoPicker = useRef<PhotoPickerHandle>(null);
  const offers = data?.class.offers ?? [];
  const orders = useCrmOrders(id, data?.class.offers, (childId, packages, total) => {
    setData(current => current ? { ...current, children: current.children.map(child => child.id === childId ? { ...child, ...packages, total_lei: total } : child) } : null);
  });

  useEffect(() => {
    let active = true;
    crmApi<{ class: CrmClass; children: CrmChild[] }>(classPath(id))
      .then(result => { if (active) { setData(result); setError(''); } })
      .catch(error => { if (active) setError(errorText(error)); });
    return () => { active = false; };
  }, [id, attempt]);

  function openPhoto(childId: string, camera = false) {
    if (uploadPending) return;
    flushSync(() => setQuickChild(childId));
    if (camera) photoPicker.current?.openCamera(); else photoPicker.current?.chooseFile();
  }
  async function refreshPhoto(childId: string) {
    try {
      const result = await crmApi<{ child: CrmChild }>(childPath(id, childId));
      setData(current => current ? { ...current, children: current.children.map(item => item.id === childId
        ? { ...item, reference_url: result.child.reference_url, sibling_reference_url: result.child.sibling_reference_url, photo_count: result.child.photo_count } : item) } : null);
      setOrderError(''); setNotice('Fotografia a fost salvată.');
    } catch (error) { setOrderError(errorText(error)); }
  }

  const children = (data?.children || []).filter(child => matchesCrmSearch(crmChildName(child), search))
    .sort((a, b) => compareCrmItems({ ...a, name: `${a.last_name} ${a.first_name}` }, { ...b, name: `${b.last_name} ${b.first_name}` }, sort));
  const total = (data?.children.reduce((sum, child) => sum + Math.round(child.total_lei * 100), 0) || 0) / 100;

  return <>
    <nav className="crm-breadcrumb" aria-label="Navigare"><Link href="/crm">Clasele tale</Link><span>/</span><span>{data?.class.name || 'Clasă'}</span></nav>
    {error ? <div className="crm-empty"><p className="crm-error" role="alert">{error}</p><button className="crm-button" onClick={() => setAttempt(attempt + 1)}>Reîncearcă</button></div> : !data ? <p className="crm-empty" role="status">Se încarcă clasa…</p> : <>
      <div className="crm-page-heading"><div><p className="crm-eyebrow">{data.class.school_name}</p><h1>{data.class.name}</h1><p className="crm-muted">{data.class.session_label}{data.class.teacher_name ? ` · ${data.class.teacher_name}` : ''}</p>{data.class.shoot_display && <p className="crm-help">{data.class.shoot_display}</p>}</div>
        <button className="crm-button crm-primary" onClick={() => setAdding(!adding)} aria-expanded={adding}>{adding ? 'Ascunde formularul' : 'Adaugă un copil'}</button></div>

      <details className="crm-pricing-disclosure"><summary>Pachete și prețuri <span>{offers.filter(item => item.available).length} opțiuni pentru această ședință</span></summary><section className="crm-pricing" aria-label="Pachete și prețuri">
        <div className="crm-main-prices">{offers.filter(item => item.kind === 'base').map(item => <div className="crm-price-card" key={item.id}>
          <span className="crm-package-letter">{item.code}</span>{item.image && <img className="crm-package-image" src={item.image} alt="" />}<div><h2>{item.name}</h2><p>{item.description}</p>{item.digital_included && <span className="crm-digital">+ format digital inclus</span>}{!item.available && <p>Indisponibil pentru comenzi noi</p>}</div>
          <div className="crm-price">{item.list_price !== null && item.list_price > item.price && <del>{formatMoney(item.list_price)} lei</del>}<strong>{formatMoney(item.price)} lei</strong></div>
        </div>)}</div>
        <p className="crm-help">Alege un singur tip de pachet de bază și opționalele dorite. Poți comanda mai multe exemplare: A ×2, C ×3.</p>
        <div className="crm-addon-prices">{offers.filter(item => item.kind === 'extra').map(item => <div className="crm-price-card" key={item.id}><span className="crm-package-letter">{item.code}</span><span>{item.name}{!item.available && ' · indisponibil'}</span><strong>{formatMoney(item.price)} lei</strong></div>)}</div>
      </section></details>

      {adding && <section className="crm-card crm-add-child" aria-labelledby="new-child-title"><h2 id="new-child-title">Adaugă copil în {data.class.name}</h2><ChildForm key={newChildVersion} path={`${classPath(id)}children/`} offers={offers} onCancel={() => setAdding(false)} onSaved={child => {
        setData(current => current ? { ...current, children: [...current.children, child] } : null);
        setNewChildVersion(version => version + 1); setNotice(`${child.first_name} ${child.last_name} a fost adăugat.`);
      }} /></section>}
      {notice && <p className="crm-success" role="status">{notice}</p>}
      {orderError && <p className="crm-error crm-roster-error" role="alert">{orderError}</p>}
      <div className="crm-toolbar"><h2>Lista clasei <span className="crm-count">{search ? `${children.length} din ${data.children.length}` : data.children.length} copii</span></h2><div className="crm-list-controls">
        <label className="crm-search"><span className="crm-sr-only">Caută un copil</span><input type="search" placeholder="Caută după nume…" value={search} disabled={uploadPending} onChange={event => setSearch(event.target.value)} /></label>
        <CrmSortSelect compact sort={sort} onChange={setSort} label="Sortează copiii" />
      </div></div>

      {children.length === 0 ? <div className="crm-empty"><h2>{search ? 'Niciun rezultat' : 'Începe cu primul copil'}</h2><p>{search ? 'Încearcă un alt nume.' : 'Adaugă numele copilului, pachetul dorit și portretul.'}</p></div>
        : <div className="crm-compact-roster" aria-label="Copii, pachete și fotografii">{children.map(child => <article key={child.id} className={`crm-roster-item${editingChild === child.id ? ' is-expanded' : ''}`}>
          <div className="crm-roster-heading">
            <Link href={`/crm/classes/${id}/children/${child.id}`} className="crm-child-link" onClick={event => { if (uploadPending) { event.preventDefault(); setOrderError('Finalizează încărcarea sau elimină selecția înainte de a deschide altă pagină.'); } }}>
              <div className="crm-avatar">{child.reference_url ? <img src={child.reference_url} alt="" loading="lazy" /> : <span>{child.first_name[0]}{child.last_name[0]}</span>}</div>
              <div className="crm-child-name"><h3>{crmChildName(child)}</h3><p>{child.photo_count} {child.photo_count === 1 ? 'fotografie' : 'fotografii'} · {child.with_sibling && child.sibling_first_name ? `${Number(!!child.reference_url) + Number(!!child.sibling_reference_url)}/2 portrete` : child.reference_url ? 'Portret adăugat' : 'Fără portret'}</p>
                {!hasBasePackage(child, offers) && <span className="crm-missing-package">Alege un pachet de bază</span>}</div>
            </Link>
            <div className="crm-roster-actions">
              <button type="button" className="crm-button crm-roster-icon" disabled={uploadPending} aria-label={`Adaugă foto pentru ${child.last_name} ${child.first_name}`} title="Adaugă foto" onClick={() => openPhoto(child.id)}><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8" cy="8" r="1.5"/><path d="m3 17 6-6 4 4 3-3 5 5"/></svg></button>
              <button type="button" className="crm-button crm-roster-icon" disabled={uploadPending} aria-label={`Deschide camera pentru ${child.last_name} ${child.first_name}`} title="Deschide camera" onClick={() => openPhoto(child.id, true)}><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="M8 5l1.5-2h5L16 5h4v15H4V5z"/><circle cx="12" cy="12" r="4"/></svg></button>
              <button type="button" className="crm-button crm-roster-icon crm-roster-expand" aria-label={`Modifică pachetele pentru ${child.last_name} ${child.first_name}`} title="Modifică pachetele" aria-expanded={editingChild === child.id} aria-controls={`packages-${child.id}`} onClick={() => setEditingChild(editingChild === child.id ? null : child.id)}><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></button>
            </div>
          </div>
          <div className="crm-roster-order"><span>{offers.filter(item => packageQuantity(child, item.id) > 0).map(item => `${item.code} ×${packageQuantity(child, item.id)}`).join(' · ') || 'Niciun pachet selectat'}</span><strong>{formatMoney(child.total_lei)} lei</strong><span className="crm-roster-save" role="status">{orders.saving[child.id] ? 'Se salvează…' : orders.errors[child.id] ? 'Nesalvat' : ''}</span></div>
            {orders.errors[child.id] && <div className="crm-order-error" role="alert"><p>{orders.errors[child.id]}</p><button type="button" className="crm-button crm-small" onClick={() => orders.retry(child.id)}>Reîncearcă salvarea</button></div>}
          <section id={`packages-${child.id}`} className="crm-roster-editor" hidden={editingChild !== child.id} aria-label={`Pachete pentru ${child.last_name} ${child.first_name}`}>
            <div className="crm-roster-editor-heading"><h3>Modifică pachetele</h3><button type="button" className="crm-text-button" onClick={() => setEditingChild(null)}>Închide</button></div>
            <p className="crm-help">Comanda existentă este deja selectată. Modificările se salvează automat.</p>
            <Link className="crm-sibling-edit-link" href={`/crm/classes/${id}/children/${child.id}`}>{child.with_sibling ? 'Editează numele și portretele copiilor' : 'Adaugă frate/soră și portret separat'} →</Link>
            <fieldset className="crm-roster-package-list"><legend className="crm-sr-only">Pachetele copilului</legend>{offers.map(item => <div className={`crm-roster-package${child.package_ids.includes(item.id) ? ' is-selected' : ''}`} key={item.id}><label><span><strong>{item.code}</strong> {item.name}<small>{formatMoney(item.price)} lei / buc.</small></span>
            <input type={item.kind === 'base' ? 'radio' : 'checkbox'} name={item.kind === 'base' ? `base-${child.id}` : undefined} className="crm-order-check" checked={child.package_ids.includes(item.id)} disabled={(!item.available && !child.package_ids.includes(item.id)) || (item.kind === 'extra' && !hasBasePackage(child, offers))} onChange={() => orders.toggle(child, item.id)} aria-label={`${item.code} ${item.name} pentru ${child.last_name} ${child.first_name}`} /></label>
            <PackageQuantity quantity={packageQuantity(child, item.id)} label={`Cantitate ${item.code} pentru ${child.last_name} ${child.first_name}`} max={item.available ? 99 : packageQuantity(child, item.id)} onChange={quantity => orders.setQuantity(child, item.id, quantity)} /></div>)}</fieldset>
            <p className="crm-entry-meta">Adăugare #{child.entry_index} · <time dateTime={child.created_at || undefined}>{addedAtLabel(child.created_at)}</time></p>
          </section>
          {quickChild === child.id && <QuickPhotoUpload classId={id} child={child} pickerRef={photoPicker} onPendingChange={setUploadPending} onClose={() => setQuickChild(null)} onUploaded={() => { void refreshPhoto(child.id); }} />}
        </article>)}<details className="crm-roster-totals"><summary><span>{data.children.length} copii · Total clasă</span><strong>{formatMoney(total)} lei</strong></summary><div>{offers.map(item => <span key={item.id}>{item.code} ×{data.children.reduce((sum, child) => sum + packageQuantity(child, item.id), 0)}</span>)}</div></details></div>}
    </>}
  </>;
}
