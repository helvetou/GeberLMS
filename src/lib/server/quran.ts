import { asc, eq } from 'drizzle-orm';
import type { R2Bucket } from '@cloudflare/workers-types';
import type { DB } from './db';
import { quranSurahs } from './db/schema';
import { ErrorCodes, type ErrorCode } from '$lib/domain/errors';

export class QuranServiceError extends Error {
  code: ErrorCode;
  constructor(code: ErrorCode, message: string) {
    super(message);
    this.name = 'QuranServiceError';
    this.code = code;
  }
}

export interface SurahRow {
  surahNo: number;
  nameAr: string;
  nameEn: string;
  startPage: number;
  endPage: number;
  tafseerR2Key: string | null;
  hasTafseer: boolean;
}

export interface SurahImport {
  surahNo: number;
  nameAr: string;
  nameEn: string;
  startPage: number;
  endPage: number;
  tafseerR2Key?: string | null;
}

function toRow(r: typeof quranSurahs.$inferSelect): SurahRow {
  return { ...r, hasTafseer: !!r.tafseerR2Key };
}

/** Toutes les sourates, ordonnées, avec un indicateur « tafseer présent ». */
export async function listQuranSurahs(db: DB): Promise<SurahRow[]> {
  const rows = await db.select().from(quranSurahs).orderBy(asc(quranSurahs.surahNo)).all();
  return rows.map(toRow);
}

export async function getQuranSurah(db: DB, surahNo: number): Promise<SurahRow | null> {
  const r = await db.select().from(quranSurahs).where(eq(quranSurahs.surahNo, surahNo)).get();
  return r ? toRow(r) : null;
}

/** Lit le tafseer (markdown) depuis R2. */
export async function getQuranTafseer(
  r2: R2Bucket | undefined,
  surah: SurahRow,
): Promise<string | null> {
  if (!r2 || !surah.tafseerR2Key) return null;
  const obj = await r2.get(surah.tafseerR2Key);
  return obj ? await obj.text() : null;
}

/** Lit la version HTML (générée par generate-tafsir.py) depuis R2, si présente. */
export async function getQuranTafseerHtml(
  r2: R2Bucket | undefined,
  surahNo: number,
): Promise<string | null> {
  if (!r2) return null;
  const obj = await r2.get(`quran/tafseer/${surahNo}.html`);
  return obj ? await obj.text() : null;
}

function escapeHtml(s: string): string {
  return s
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function unescapeHtml(s: string): string {
  return s
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&quot;', '"')
    .replaceAll('&#39;', "'")
    .replaceAll('&amp;', '&');
}

/** Rendu markdown (paragraphes + notes « (…) » grises) en section tafseer HTML. */
export function renderTafseerSection(markdown: string): string {
  const paras = markdown.split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
  return paras
    .map((p) => {
      const escaped = escapeHtml(p);
      const withNotes = escaped.replace(/\([^()]*\)/g, (m) => `<span class="note">${m}</span>`);
      return `<p class="t">${withNotes}</p>`;
    })
    .join('\n');
}

/** Régénère l'HTML complet : conserve l'en-tête + la section des versets, remplace
  * la section tafseer par le markdown édité. */
export function renderTafseerHtmlFromMarkdown(existingHtml: string, markdown: string): string {
  const section = renderTafseerSection(markdown);
  return existingHtml.replace(
    /<section class="tafseer">[\s\S]*?<\/section>/,
    `<section class="tafseer">\n${section}\n  </section>`,
  );
}

/** Markdown d'édition : dérivé du HTML courant (la version affichée est la
  * source de vérité), sinon du markdown R2, sinon vide. Évite qu'un ancien
  * markdown admin périmé n'écrase le HTML généré. */
export async function getQuranTafseerMarkdown(
  r2: R2Bucket | undefined,
  surah: SurahRow,
  surahNo: number,
): Promise<string> {
  const html = await getQuranTafseerHtml(r2, surahNo);
  if (html) {
    const m = html.match(/<section class="tafseer">([\s\S]*?)<\/section>/);
    const content = m?.[1];
    if (content) {
      return unescapeHtml(
        content
          .replaceAll('<p class="t">', '')
          .replaceAll('</p>', '\n\n')
          .replaceAll('<span class="note">', '')
          .replaceAll('</span>', '')
          .trim(),
      );
    }
  }
  return (await getQuranTafseer(r2, surah)) ?? '';
}

/** Écrit la version HTML dans R2 (`quran/tafseer/<n>.html`). */
export async function putQuranTafseerHtml(
  r2: R2Bucket,
  surahNo: number,
  html: string,
): Promise<void> {
  await r2.put(`quran/tafseer/${surahNo}.html`, html);
}

/** Normalisation arabe pour la recherche flexible : retire les diacritiques et
  * unifie les variantes d'alef/hamza/ya/ta-marbuta. */
export function normalizeArabic(s: string): string {
  return s
    .replace(/[\u064B-\u0652\u0670\u0640]/g, '') // tashkeel + alef suscrit + tatweel
    .replace(/[أإآٱ]/g, 'ا')
    .replace(/[ىئ]/g, 'ي')
    .replace(/ؤ/g, 'و')
    .replace(/ء/g, '')
    .replace(/ة/g, 'ه')
    .replace(/\s+/g, ' ')
    .trim();
}

export interface TafseerSearchHit {
  surahNo: number;
  nameAr: string;
  nameEn: string;
  snippet: string;
}

function stripTafseerParagraphs(html: string): string[] {
  const m = html.match(/<section class="tafseer">([\s\S]*?)<\/section>/);
  const section = m?.[1] ?? html;
  return section
    .split(/<\/p>/)
    .map((p) => p.replace(/<[^>]+>/g, ''))
    .map((p) =>
      p
        .replaceAll('&lt;', '<')
        .replaceAll('&gt;', '>')
        .replaceAll('&quot;', '"')
        .replaceAll('&#39;', "'")
        .replaceAll('&amp;', '&'),
    )
    .map((p) => p.trim())
    .filter(Boolean);
}

function snippetAround(original: string, normalized: string, matchIdx: number): string {
  if (original.length <= 240) return original;
  const ratio = normalized.length ? matchIdx / normalized.length : 0;
  const origIdx = Math.floor(ratio * original.length);
  const start = Math.max(0, origIdx - 70);
  const end = Math.min(original.length, origIdx + 170);
  return (start > 0 ? '…' : '') + original.slice(start, end) + (end < original.length ? '…' : '');
}

/** Recherche flexible dans le tafseer : une sourate ou toutes (1..114). */
export async function searchQuranTafseer(
  r2: R2Bucket,
  query: string,
  names: Record<number, { nameAr: string; nameEn: string }>,
  opts: { surahNo?: number; limit?: number } = {},
): Promise<TafseerSearchHit[]> {
  const nq = normalizeArabic(query);
  if (nq.length < 2) return [];

  const range = opts.surahNo ? [opts.surahNo] : Array.from({ length: 114 }, (_, i) => i + 1);
  const limit = opts.limit ?? 60;
  const hits: TafseerSearchHit[] = [];

  for (const no of range) {
    const html = await getQuranTafseerHtml(r2, no);
    if (!html) continue;
    for (const p of stripTafseerParagraphs(html)) {
      const np = normalizeArabic(p);
      const idx = np.indexOf(nq);
      if (idx === -1) continue;
      const name = names[no] ?? { nameAr: String(no), nameEn: String(no) };
      hits.push({ surahNo: no, nameAr: name.nameAr, nameEn: name.nameEn, snippet: snippetAround(p, np, idx) });
      if (hits.length >= limit) return hits;
    }
  }
  return hits;
}

/** Écrit le tafseer (markdown) dans R2 — édition admin. */
export async function updateQuranTafseer(
  db: DB,
  r2: R2Bucket,
  surahNo: number,
  md: string,
): Promise<void> {
  const r = await db.select().from(quranSurahs).where(eq(quranSurahs.surahNo, surahNo)).get();
  if (!r) throw new QuranServiceError(ErrorCodes.SURAH_NOT_FOUND, 'Sourate introuvable');

  const key = r.tafseerR2Key ?? `quran/tafseer/${surahNo}.md`;
  await r2.put(key, md);
  if (!r.tafseerR2Key) {
    await db
      .update(quranSurahs)
      .set({ tafseerR2Key: key })
      .where(eq(quranSurahs.surahNo, surahNo))
      .run();
  }
}

/** Upsert en masse des métadonnées (script d'import). */
export async function upsertQuranSurahs(db: DB, surahs: SurahImport[]): Promise<void> {
  for (const s of surahs) {
    await db
      .insert(quranSurahs)
      .values({
        surahNo: s.surahNo,
        nameAr: s.nameAr,
        nameEn: s.nameEn,
        startPage: s.startPage,
        endPage: s.endPage,
        tafseerR2Key: s.tafseerR2Key ?? null,
      })
      .onConflictDoUpdate({
        target: quranSurahs.surahNo,
        set: {
          nameAr: s.nameAr,
          nameEn: s.nameEn,
          startPage: s.startPage,
          endPage: s.endPage,
          tafseerR2Key: s.tafseerR2Key ?? null,
        },
      })
      .run();
  }
}
