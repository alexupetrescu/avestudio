export const MIN_ALBUM_PAGES = 20;

export const ALBUM_SIZES = [
  { id: '20x20', label: '20 × 20 cm', description: 'Pătrat, ușor de păstrat aproape.' },
  { id: '30x20', label: '30 × 20 cm', description: 'Format peisaj, loc pentru întreaga clasă.' },
  { id: '30x30', label: '30 × 30 cm', description: 'Pătrat generos, pentru amintiri mari.' },
] as const;

export const ALBUM_COVERS = [
  { id: 'printed', name: 'Copertă foto rigidă', shortName: 'Foto rigidă', image: '/absolvire/coperta-foto.webp', description: 'Fotografia și textul vostru, pe o copertă groasă, personalizată.' },
  { id: 'textile', name: 'Copertă textilă', shortName: 'Textilă', image: '/absolvire/coperta-textila.webp', description: 'Textură fină și un aspect discret, cu povestea voastră în interior.' },
  { id: 'leather', name: 'Piele ecologică', shortName: 'Piele ecologică', image: '/absolvire/coperta-piele-ecologica.webp', description: 'O copertă cu textură elegantă, pentru un album de păstrat în timp.' },
] as const;

export type AlbumSize = typeof ALBUM_SIZES[number]['id'];
export type AlbumCover = typeof ALBUM_COVERS[number]['id'];

export const ALBUM_PRICES = {
  '20x20': { printed: { base: 180, extraPair: 15 }, textile: { base: 200, extraPair: 15 }, leather: { base: 250, extraPair: 18 } },
  '30x20': { printed: { base: 230, extraPair: 18 }, textile: { base: 240, extraPair: 18 }, leather: { base: 290, extraPair: 18 } },
  '30x30': { printed: { base: 290, extraPair: 25 }, textile: { base: 320, extraPair: 25 }, leather: { base: 350, extraPair: 25 } },
} as const satisfies Record<AlbumSize, Record<AlbumCover, { base: number; extraPair: number }>>;

export function albumQuote(size: AlbumSize, cover: AlbumCover, pages: number) {
  if (!Number.isSafeInteger(pages) || pages < MIN_ALBUM_PAGES || pages % 2 !== 0) return null;
  const price = ALBUM_PRICES[size][cover];
  const extraPairs = (pages - MIN_ALBUM_PAGES) / 2;
  const extra = extraPairs * price.extraPair;
  const total = price.base + extra;
  if (!Number.isSafeInteger(total)) return null;
  return { pages, sheets: pages / 2, base: price.base, extraPair: price.extraPair, extraPairs, extra, total };
}
