<script lang="ts">
  import { useI18n } from '$lib/i18n.svelte';
  const { t, tError } = useI18n();
  import LangSwitch from '$lib/components/layout/lang-switch.svelte';
  import { Button } from '$lib/components/ui/button/index.js';
  import { Input } from '$lib/components/ui/input/index.js';
  import { Badge } from '$lib/components/ui/badge/index.js';
  import type { PageProps } from './$types';
  let { data }: PageProps = $props();
</script>

<svelte:head>
  <title>{t('quran.search')} — {t('quran.tafseer')} — GeberLMS</title>
</svelte:head>

<div class="min-h-svh bg-muted/40">
  <header class="flex h-14 items-center justify-between border-b bg-background px-4">
    <a href="/quran/tafseer" class="font-display text-lg font-semibold">{t('quran.tafseer')}</a>
    <div class="flex items-center gap-2">
      <LangSwitch />
      <Button variant="ghost" href="/login">{t('login.title')}</Button>
    </div>
  </header>

  <main class="mx-auto w-full max-w-3xl px-4 py-8">
    <a href="/quran/tafseer" class="text-sm text-muted-foreground hover:text-foreground">← {t('quran.back')}</a>
    <h1 class="mt-2 font-display text-3xl font-semibold tracking-tight">{t('quran.search')}</h1>

    <form method="GET" action="/quran/tafseer/search" class="mt-6 flex flex-wrap items-center gap-2">
      <Input
        type="search"
        name="q"
        value={data.q ?? ''}
        dir="rtl"
        placeholder={t('quran.searchPlaceholder')}
        class="min-w-0 flex-1 font-arabic"
      />
      <select
        name="surah"
        class="h-10 rounded-md border bg-background px-3 text-sm"
      >
        <option value="0" selected={data.surahNo == null}>{t('quran.searchAll')}</option>
        {#each data.surahs as s (s.surahNo)}
          <option value={s.surahNo} selected={data.surahNo === s.surahNo}>
            {s.surahNo} — {s.nameAr}
          </option>
        {/each}
      </select>
      <Button type="submit">{t('quran.search')}</Button>
    </form>

    {#if data.error}
      <p role="alert" class="mt-4">{tError(data.error)}</p>
    {:else if data.q}
      <p class="mt-4 text-sm text-muted-foreground">
        {t('quran.searchCount', { n: data.results.length })}
      </p>
      <div class="mt-3 grid gap-3">
        {#each data.results as r (r.surahNo + r.snippet)}
          <a
            href={`/quran/tafseer/${r.surahNo}`}
            class="rounded-lg border bg-background p-4 transition-shadow hover:shadow-sm"
          >
            <div class="flex items-center gap-2">
              <Badge variant="secondary">{r.surahNo}</Badge>
              <span class="font-arabic font-medium" dir="rtl">{r.nameAr}</span>
              <span class="text-xs text-muted-foreground">{r.nameEn}</span>
            </div>
            <p class="mt-2 font-arabic" dir="rtl">{r.snippet}</p>
          </a>
        {/each}
      </div>
    {/if}
  </main>
</div>
