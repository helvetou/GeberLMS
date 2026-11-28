import type { PageServerLoad } from './$types';
import { redirect } from '@sveltejs/kit';
import { createDb } from '$lib/server/db';
import { listQuranSurahs, searchQuranTafseer } from '$lib/server/quran';
import { ErrorCodes } from '$lib/domain/errors';

/** Recherche flexible dans le tafseer (une sourate ou toutes les sourates). */
export const load: PageServerLoad = async ({ locals, url, platform }) => {
  if (!locals.user) throw redirect(303, '/login');
  const db = platform?.env?.DB ? createDb(platform.env.DB) : null;
  const r2 = platform?.env?.FILES;
  const q = (url.searchParams.get('q') ?? '').trim();
  const surahParam = url.searchParams.get('surah');
  const surahNo = surahParam && Number(surahParam) > 0 ? Number(surahParam) : null;

  if (!db || !r2) {
    return { q, surahNo, surahs: [], results: [], error: ErrorCodes.DB_UNAVAILABLE };
  }

  const rows = await listQuranSurahs(db);
  const surahs = rows.map((s) => ({ surahNo: s.surahNo, nameAr: s.nameAr, nameEn: s.nameEn }));
  const names: Record<number, { nameAr: string; nameEn: string }> = {};
  for (const s of surahs) names[s.surahNo] = { nameAr: s.nameAr, nameEn: s.nameEn };

  const results = q
    ? await searchQuranTafseer(r2, q, names, surahNo ? { surahNo } : {})
    : [];

  return { q, surahNo, surahs, results };
};
