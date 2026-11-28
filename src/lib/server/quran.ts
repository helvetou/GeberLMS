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

/** Markdown d'édition : lit le markdown R2, sinon le dérive de l'HTML courant. */
export async function getQuranTafseerMarkdown(
  r2: R2Bucket | undefined,
  surah: SurahRow,
  surahNo: number,
): Promise<string> {
  const md = await getQuranTafseer(r2, surah);
  if (md != null) return md;
  const html = await getQuranTafseerHtml(r2, surahNo);
  if (!html) return '';
  const m = html.match(/<section class="tafseer">([\s\S]*?)<\/section>/);
  const content = m?.[1];
  if (!content) return '';
  return unescapeHtml(
    content
      .replaceAll('<p class="t">', '')
      .replaceAll('</p>', '\n\n')
      .replaceAll('<span class="note">', '')
      .replaceAll('</span>', '')
      .trim(),
  );
}

/** Écrit la version HTML dans R2 (`quran/tafseer/<n>.html`). */
export async function putQuranTafseerHtml(
  r2: R2Bucket,
  surahNo: number,
  html: string,
): Promise<void> {
  await r2.put(`quran/tafseer/${surahNo}.html`, html);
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
