import type { PageServerLoad } from './$types';
import { redirect } from '@sveltejs/kit';

/** Viewer du Mushaf (Warsh) — accès réservé aux utilisateurs connectés. */
export const load: PageServerLoad = async ({ locals }) => {
  if (!locals.user) throw redirect(303, '/login');
  return {};
};
