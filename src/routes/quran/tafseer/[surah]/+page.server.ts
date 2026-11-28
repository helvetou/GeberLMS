import type { Actions, PageServerLoad } from './$types';
import { fail, redirect } from '@sveltejs/kit';
import { createDb } from '$lib/server/db';
import {
  getQuranSurah,
  getQuranTafseer,
  getQuranTafseerHtml,
  getQuranTafseerMarkdown,
  renderTafseerHtmlFromMarkdown,
  putQuranTafseerHtml,
  updateQuranTafseer,
} from '$lib/server/quran';
import { renderMarkdown } from '$lib/server/reader';
import { pageNumbers } from '$lib/domain/quran';
import { ErrorCodes } from '$lib/domain/errors';

/** Tafseer d'une sourate + pages du Mushaf (Warsh) qui la contiennent. */
export const load: PageServerLoad = async ({ locals, params, platform }) => {
  if (!locals.user) throw redirect(303, '/login');
  const db = platform?.env?.DB ? createDb(platform.env.DB) : null;
  if (!db) return { surah: null, pages: [], tafseerHtml: null, error: ErrorCodes.DB_UNAVAILABLE };

  const n = Number(params.surah);
  const surah = Number.isInteger(n) && n >= 1 && n <= 114 ? await getQuranSurah(db, n) : null;
  if (!surah) return { surah: null, pages: [], tafseerHtml: null };

  const pages = pageNumbers(surah.startPage, surah.endPage);
  const htmlVersion = await getQuranTafseerHtml(platform?.env?.FILES, n);
  const md = htmlVersion ? null : await getQuranTafseer(platform?.env?.FILES, surah);
  const tafseerHtml = md ? renderMarkdown(md) : null;
  const markdown = await getQuranTafseerMarkdown(platform?.env?.FILES, surah, n);
  const isAdmin = locals.user?.role === 'admin';
  const prevSurah = n > 1 ? await getQuranSurah(db, n - 1) : null;
  const nextSurah = n < 114 ? await getQuranSurah(db, n + 1) : null;
  return { surah, pages, tafseerHtml, tafseerHtmlRaw: htmlVersion, markdown, isAdmin, prevSurah, nextSurah };
};

export const actions: Actions = {
  edit: async ({ request, locals, params, platform }) => {
    if (locals.user?.role !== 'admin') {
      return fail(403, { error: ErrorCodes.ACCESS_DENIED });
    }
    const db = platform?.env?.DB ? createDb(platform.env.DB) : null;
    const r2 = platform?.env?.FILES;
    if (!db || !r2) return fail(400, { error: ErrorCodes.DB_UNAVAILABLE });

    const n = Number(params.surah);
    const surah = Number.isInteger(n) && n >= 1 && n <= 114 ? await getQuranSurah(db, n) : null;
    if (!surah) return fail(404, { error: ErrorCodes.SURAH_NOT_FOUND });

    const data = await request.formData();
    const markdown = String(data.get('markdown') ?? '');

    // 1. Sauvegarde le markdown (source de vérité de l'édition).
    await updateQuranTafseer(db, r2, n, markdown);

    // 2. Régénère l'HTML depuis le markdown (l'HTML reste la version affichée).
    const existingHtml = await getQuranTafseerHtml(r2, n);
    if (existingHtml) {
      await putQuranTafseerHtml(r2, n, renderTafseerHtmlFromMarkdown(existingHtml, markdown));
    }

    return { ok: true };
  },
};
