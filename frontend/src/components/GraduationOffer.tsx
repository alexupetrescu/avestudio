'use client';

import Image from 'next/image';
import { useState } from 'react';
import Lightbox from 'yet-another-react-lightbox';
import Zoom from 'yet-another-react-lightbox/plugins/zoom';
import 'yet-another-react-lightbox/styles.css';
import { ALBUM_COVERS, ALBUM_PRICES, ALBUM_SIZES, MIN_ALBUM_PAGES, albumQuote, type AlbumCover, type AlbumSize } from '@/lib/graduation-albums';
import './graduation-offer.css';

const money = (value: number) => new Intl.NumberFormat('ro-RO').format(value);
const photographs = [
  { src: '/absolvire/album-deschis.webp', alt: 'Album de absolvire deschis, cu portrete de liceeni și fotografii de clasă' },
  ...ALBUM_COVERS.map(cover => ({ src: cover.image, alt: `Album de absolvire cu ${cover.name.toLowerCase()}` })),
  { src: '/absolvire/album-in-maini.webp', alt: 'Absolventă ținând un album cu fotografie și text în limba română pe copertă' },
];

function Photo({ index, className = '', priority = false }: { index: number; className?: string; priority?: boolean }) {
  const photograph = photographs[index];
  return <Image src={photograph.src} alt={photograph.alt} fill priority={priority} sizes={index === 0 ? '(max-width: 900px) 100vw, 60vw' : '(max-width: 700px) 100vw, 33vw'} className={className} />;
}

export default function GraduationOffer() {
  const [size, setSize] = useState<AlbumSize>('20x20');
  const [cover, setCover] = useState<AlbumCover>('printed');
  const [pageInput, setPageInput] = useState(String(MIN_ALBUM_PAGES));
  const [lightboxIndex, setLightboxIndex] = useState(-1);
  const pages = pageInput.trim() ? Number(pageInput) : NaN;
  const quote = albumQuote(size, cover, pages);
  const selectedSize = ALBUM_SIZES.find(item => item.id === size)!;
  const selectedCover = ALBUM_COVERS.find(item => item.id === cover)!;
  const adinaPhone = process.env.NEXT_PUBLIC_CONTACT_ADINA_PHONE || '0746986415';
  const alexPhone = process.env.NEXT_PUBLIC_CONTACT_ALEX_PHONE || '0756538455';
  const digits = adinaPhone.replace(/\D/g, '');
  const whatsappPhone = digits.startsWith('0') ? `40${digits.slice(1)}` : digits;
  const inquiry = quote ? `Bună! Mă interesează un album de absolvire: ${selectedSize.label}, ${selectedCover.name.toLowerCase()}, ${quote.pages} pagini (${quote.sheets} file). Preț album: ${quote.total} lei. Aș dori mai multe detalii pentru clasa noastră.` : '';
  const whatsappUrl = `https://wa.me/${whatsappPhone}?text=${encodeURIComponent(inquiry)}`;

  function changePages(delta: number) {
    setPageInput(String(Math.max(MIN_ALBUM_PAGES, (quote?.pages ?? MIN_ALBUM_PAGES) + delta)));
  }

  return <div className="graduation-offer">
    <section className="grad-hero grad-wrap" aria-labelledby="graduation-title">
      <div className="grad-hero-copy">
        <p className="grad-eyebrow">AVE STUDIO · OFERTĂ ABSOLVIRE</p>
        <h1 id="graduation-title">Anii trec.<br />Povestea voastră<br /><em>rămâne.</em></h1>
        <p className="grad-intro">Portrete, prietenii și momente pe care le veți recunoaște mereu. Adunați-le într-un album de absolvire făcut pentru promoția voastră.</p>
        <div className="grad-hero-actions"><a className="grad-button grad-button-dark" href="#albume">Descoperă albumele</a><a className="grad-text-link" href="#preturi">Vezi toate prețurile</a></div>
        <p className="grad-starting-price">De la <strong>180 lei</strong> <span>· 20 de pagini incluse</span></p>
      </div>
      <div className="grad-hero-visual">
        <button className="grad-photo grad-hero-photo" type="button" onClick={() => setLightboxIndex(0)} aria-label="Mărește albumul de absolvire deschis"><Photo index={0} priority /><span className="grad-photo-zoom" aria-hidden="true">Mărește fotografia +</span></button>
        <div className="grad-photo-caption"><span>O clasă. Atâtea povești.</span><span>ALBUME DE ABSOLVIRE</span></div>
      </div>
    </section>

    <div className="grad-facts grad-wrap"><p><strong>3 formate</strong><span>20×20 · 30×20 · 30×30 cm</span></p><p><strong>3 tipuri de copertă</strong><span>Foto rigidă · Textilă · Piele ecologică</span></p><p><strong>20 de pagini de la început</strong><span>Adaugi câte 2 pagini, după povestea voastră</span></p></div>

    <section id="albume" className="grad-covers-section">
      <div className="grad-wrap">
        <div className="grad-section-heading"><div><p className="grad-eyebrow">CUM ÎNCEPE POVESTEA</p><h2>O copertă pe<br /><em>gustul vostru.</em></h2></div><p>Fotografia preferată, o textură fină sau un finisaj elegant. Trei feluri de a începe același album plin de amintiri.</p></div>
        <div className="grad-cover-grid">{ALBUM_COVERS.map((item, index) => <article className="grad-cover-card" key={item.id}>
          <button type="button" className="grad-photo grad-cover-photo" onClick={() => setLightboxIndex(index + 1)} aria-label={`Mărește: ${item.name}`}><Photo index={index + 1} /><span className="grad-photo-zoom" aria-hidden="true">Vezi detaliile +</span></button>
          <div className="grad-cover-body"><h3>{item.name}</h3><p>{item.description}</p><div className="grad-cover-bottom"><span>de la <strong>{ALBUM_PRICES['20x20'][item.id].base} lei</strong></span><a href="#calculator" onClick={() => setCover(item.id)}>Alege coperta</a></div></div>
        </article>)}</div>
        <p className="grad-image-note">Imagini cu rol de prezentare. Designul albumului se personalizează pentru clasa voastră.</p>
      </div>
    </section>

    <section id="preturi" className="grad-prices-section grad-wrap" aria-labelledby="grad-prices-title">
      <div className="grad-section-heading"><div><p className="grad-eyebrow">FORMATE ȘI PREȚURI</p><h2 id="grad-prices-title">Alegeți formatul.<br /><em>Păstrați fiecare moment.</em></h2></div><p>Toate prețurile pornesc de la <strong>20 de pagini (10 file)</strong>. Pentru mai multe fotografii, albumul se extinde cu câte 2 pagini, adică o filă.</p></div>
      <p className="grad-scroll-hint">Glisează tabelul pentru a vedea toate coperțile.</p>
      <div className="grad-price-table-wrap" tabIndex={0} role="region" aria-label="Prețuri pentru toate formatele și coperțile"><table className="grad-price-table"><caption>Preț pe album cu 20 de pagini și costul fiecăror 2 pagini suplimentare</caption><thead><tr><th scope="col">Format album</th>{ALBUM_COVERS.map(item => <th key={item.id} scope="col">{item.name}</th>)}</tr></thead><tbody>{ALBUM_SIZES.map(item => <tr key={item.id}><th scope="row"><strong>{item.label}</strong><span>{item.description}</span></th>{ALBUM_COVERS.map(material => <td key={material.id}><strong>{ALBUM_PRICES[item.id][material.id].base} <span>lei</span></strong><small>+{ALBUM_PRICES[item.id][material.id].extraPair} lei / 2 pagini</small></td>)}</tr>)}</tbody></table></div>
      <p className="grad-table-note">Prețurile sunt pe album. Cele 20 de pagini reprezintă numărul minim; paginile suplimentare se adaugă numai în perechi.</p>
    </section>

    <section id="calculator" className="grad-calculator-section grad-wrap" aria-labelledby="grad-calculator-title">
      <div className="grad-calculator">
        <div className="grad-config"><p className="grad-eyebrow">ALBUMUL VOSTRU, PAS CU PAS</p><h2 id="grad-calculator-title">Cât costă<br /><em>povestea voastră?</em></h2>
          <fieldset className="grad-options"><legend>Formatul albumului</legend><div>{ALBUM_SIZES.map(item => <label key={item.id} className={size === item.id ? 'grad-option is-selected' : 'grad-option'}><input type="radio" name="album-size" value={item.id} checked={size === item.id} onChange={() => setSize(item.id)} /><span>{item.label}</span></label>)}</div></fieldset>
          <fieldset className="grad-options"><legend>Coperta</legend><div>{ALBUM_COVERS.map(item => <label key={item.id} className={cover === item.id ? 'grad-option is-selected' : 'grad-option'}><input type="radio" name="album-cover" value={item.id} checked={cover === item.id} onChange={() => setCover(item.id)} /><span>{item.shortName}</span></label>)}</div></fieldset>
          <div className="grad-pages"><label htmlFor="grad-pages">Număr de pagini</label><div className="grad-page-controls"><button type="button" onClick={() => changePages(-2)} disabled={!!quote && quote.pages === MIN_ALBUM_PAGES} aria-label="Elimină 2 pagini">−</button><input id="grad-pages" type="number" min={MIN_ALBUM_PAGES} step={2} value={pageInput} onChange={event => setPageInput(event.target.value)} aria-describedby={`grad-page-help${quote ? '' : ' grad-page-error'}`} aria-invalid={!quote} /><button type="button" onClick={() => changePages(2)} aria-label="Adaugă 2 pagini">+</button></div><p id="grad-page-help">Minimum 20 de pagini. 2 pagini = 1 filă.</p>{!quote && <p id="grad-page-error" className="grad-page-error" role="alert">Alege un număr par de pagini, de cel puțin 20.</p>}</div>
        </div>
        <div className="grad-quote" aria-live="polite" aria-atomic="true"><p className="grad-eyebrow">CONFIGURAȚIA TA</p><h3>{selectedSize.label}</h3><p className="grad-quote-cover">{selectedCover.name}</p>
          {quote ? <><p className="grad-quote-pages">{quote.pages} pagini <span>/ {quote.sheets} file</span></p><dl className="grad-breakdown"><div><dt>Album cu 20 de pagini</dt><dd>{money(quote.base)} lei</dd></div><div><dt>{quote.extraPairs ? `${quote.extraPairs} × 2 pagini suplimentare` : 'Pagini suplimentare'}<small>{quote.extraPairs ? `${quote.extraPair} lei / 2 pagini` : 'Poți adăuga câte 2 pagini'}</small></dt><dd>{money(quote.extra)} lei</dd></div></dl><div className="grad-total"><span>Total pe album</span><strong>{money(quote.total)} <small>lei</small></strong></div><a className="grad-button grad-button-gold" href={whatsappUrl} target="_blank" rel="noopener noreferrer">Discută oferta pe WhatsApp</a></> : <p className="grad-quote-invalid">Completează un număr valid de pagini pentru a vedea prețul albumului.</p>}
          <p className="grad-quote-note">Calculul se referă la albumul ales. Detaliile ședinței foto și ale personalizării le stabilim împreună.</p>
        </div>
      </div>
    </section>

    <section className="grad-story grad-wrap"><button className="grad-photo grad-story-photo" type="button" onClick={() => setLightboxIndex(4)} aria-label="Mărește albumul de absolvire ținut în mâini"><Photo index={4} /><span className="grad-photo-zoom" aria-hidden="true">Mărește fotografia +</span></button><div className="grad-story-copy"><p className="grad-eyebrow">PENTRU ZIUA ÎN CARE VEȚI SPUNE</p><h2>„Mai ții minte<br /><em>cum eram?”</em></h2><p>Unele fotografii merită mai mult decât un folder uitat. Merită răsfoite, arătate prietenilor și regăsite peste ani.</p><p>Un portret al fiecăruia. O fotografie cu toată clasa. Momentele mici care au făcut anii aceștia atât de ai voștri.</p><a className="grad-text-link" href="#calculator">Găsește albumul potrivit</a></div></section>

    <section className="grad-faq grad-wrap" aria-labelledby="grad-faq-title"><div><p className="grad-eyebrow">BINE DE ȘTIUT</p><h2 id="grad-faq-title">Câteva răspunsuri,<br /><em>înainte de prima pagină.</em></h2></div><div className="grad-faq-items">
      <details><summary>Ce înseamnă 20 de pagini?</summary><p>20 de pagini înseamnă 10 file, fiecare filă având două fețe. Acesta este minimul pentru fiecare format și tip de copertă. Albumul poate fi extins cu câte 2 pagini (o filă).</p></details>
      <details><summary>Cum se calculează paginile în plus?</summary><p>La 20×20 cm, fiecare pereche de pagini costă 15 lei pentru coperta foto rigidă sau textilă și 18 lei pentru piele ecologică. La 30×20 cm se adaugă 18 lei, iar la 30×30 cm, 25 lei, indiferent de copertă.</p></details>
      <details><summary>Putem avea un design pentru clasa noastră?</summary><p>Discutăm împreună textul în limba română, fotografiile și aspectul dorit pentru albumul promoției voastre. Imaginile de pe această pagină sunt exemple de prezentare.</p></details>
      <details><summary>Cum cerem o ofertă pentru întreaga clasă?</summary><p>Alegeți formatul, coperta și numărul de pagini în calculator, apoi trimiteți-ne configurația pe WhatsApp. Spuneți-ne și câte albume vă doriți și când are loc absolvirea, pentru a discuta toate detaliile.</p></details>
    </div></section>

    <section className="grad-contact" id="contact"><div className="grad-wrap"><p className="grad-eyebrow">FIECARE PROMOȚIE ARE POVESTEA EI</p><h2>Hai să o păstrăm<br /><em>pe a voastră.</em></h2><p>Ne spuneți cum vă imaginați albumul, iar noi discutăm împreună detaliile.</p><div className="grad-contact-links"><a href={`tel:${adinaPhone}`}><span>Adina</span><strong>{adinaPhone.replace(/(\d{4})(\d{3})(\d{3})/, '$1 $2 $3')}</strong></a><a href={`tel:${alexPhone}`}><span>Alex</span><strong>{alexPhone.replace(/(\d{4})(\d{3})(\d{3})/, '$1 $2 $3')}</strong></a></div><a className="grad-button grad-button-dark" href="#calculator">Configurează albumul</a></div></section>
    <Lightbox open={lightboxIndex >= 0} index={Math.max(lightboxIndex, 0)} close={() => setLightboxIndex(-1)} slides={photographs} plugins={[Zoom]} labels={{ Close: 'Închide', Next: 'Următoarea', Previous: 'Precedenta', 'Zoom in': 'Mărește', 'Zoom out': 'Micșorează' }} />
  </div>;
}
