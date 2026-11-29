import type { Metadata } from 'next';
import GraduationOffer from '@/components/GraduationOffer';
import { generateMetadata as generateSEOMetadata, SITE_URL } from '@/lib/seo';

export const metadata: Metadata = generateSEOMetadata({
  title: 'Ofertă absolvire · Albume foto de la 180 lei',
  description: 'Albume de absolvire 20×20, 30×20 și 30×30 cm, cu copertă foto rigidă, textilă sau din piele ecologică. Minimum 20 de pagini. Vezi prețurile și configurează albumul clasei tale.',
  url: `${SITE_URL}/oferta-absolvire`,
  type: 'website',
  images: [{ url: `${SITE_URL}/absolvire/album-deschis.webp`, width: 1536, height: 1024, alt: 'Album de absolvire cu portrete și amintiri de liceu' }],
});

export default function OfertaAbsolvirePage() {
  return <GraduationOffer />;
}
