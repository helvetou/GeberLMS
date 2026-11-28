# Pipeline de génération du tafsir (Google Doc source de vérité)

**Statut** : ✅ livré — 114 sourates (1→114) · **Date** : 2026-11-27

## Objectif
Produire le tafsir des sourates de `vol4MTN.rtf` en deux formats, à partir de deux
sources :

- **Sources** :
  - `quran_hafs_alignedwithTafseer.json` → **versets Hafs** (par sourate/ayah).
  - `vol1MTN.txt` (sourates **1→5**), `vol2MTN.rtf` (**6→17**), `vol3MTN.rtf` (**18→35**),
    `vol4MTN.rtf` (**36→114**) → **explication** + **notes de bas de page** (texte brut arabe).
- **Formats générés** :
  - **`.docx`** — importable dans Google Docs (source de vérité pour correction).
  - **`.html`** — autonome, **Noto Naskh Arabic 14 pt**, accessible navigateur, qui
    **remplace** le tafseer markdown dans le cours Quran Warsh.

## Règles de mise en forme
- **Verset** → **gras** (Hafs, depuis le JSON).
- **Explication** → noir (normal).
- **Notes de bas de page** → **inline, entre parenthèses, en gris**, à la place des
  renvois `(١)`/`(1)` (chiffres arabes/persans normalisés).

## Script CLI

```bash
python3 scripts/generate-tafsir.py --volume 3 --list          # liste les sourates du volume
python3 scripts/generate-tafsir.py --volume 3 --surah 114     # une sourate (.docx + .html)
python3 scripts/generate-tafsir.py --volume 3 --all            # toutes les sourates du volume
python3 scripts/generate-tafsir.py --volume 3 --all --upload --remote  # + upload R2
```

- `--volume N` : 1→`vol1MTN.txt` (1-5) · 2→`vol2MTN.rtf` (6-17) · 3→`vol3MTN.rtf` (18-35) ·
  4→`vol4MTN.rtf` (36-114). `--start`/`--end-surah`/`--rtf` surchargent un volume.

```bash
python3 scripts/check-tafsir.py --all-volumes   # contrôle de complétude (114 sourates)
python3 scripts/check-tafsir.py --volume 3 --surah 32
```

- `check-tafsir.py` signale par sourate : **verse_leak** (verset Hafs qui fuit),
  **header_leak** (en-tête de volume/page qui fuit), **noise** (ligne sans lettre
  arabe), **unresolved** (renvoi de note non résolu) et **dropped_mark** (numéro de
  verset perdu).

- `getQuranTafseerHtml` (serveur) lit `quran/tafseer/<n>.html` dans R2 ; la route
  `/quran/tafseer/[surah]` sert cette version en `<iframe>` (sinon repli markdown).
- Le lien « Tafsir » du viewer Mushaf s'affiche pour les sourates **1 → 114**
  (`static/quran/viewer.js`).

## Édition admin (bouton « Edit »)
- `/quran/tafseer/[surah]` : bouton **Edit** (admin seulement) → `<textarea>` éditant
  le **markdown** (source de vérité de l'édition) → **Save** écrit le markdown dans R2
  (`quran/tafseer/<n>.md` via `updateQuranTafseer`) **et régénère l'HTML**
  (`quran/tafseer/<n>.html`, en conservant l'en-tête + la section des versets et en
  re-rendant la section tafseer avec les notes `(…)` en gris). L'HTML reste la seule
  version affichée.

## Paragraphes compacts
- L'explication est jointe en **un paragraphe par verset** (nouvelle ligne seulement
  au début d'un nouveau verset), au lieu d'une ligne par fragment OCR.

## Normalisation du texte (matching versets RTF ↔ Hafs JSON)
Le texte de verset du RTF (orthographe courante) diffère du JSON (orthographe du
moushaf de Médine). Pour reconnaître le bloc de verset (et l'ignorer, car les versets
proviennent du JSON), `normalize_verse` réduit les deux à leurs consonnes :

- retire les diacritiques, le tatweel et l'alef suscrit `ٰ` (catégorie Mn) ;
- **supprime toutes les formes d'alef** (`أ إ آ ٱ ا`) — absorbe `منٰفقون` vs `منافقون` ;
- **supprime les hamza** (`ء` isolée, `ئ` sur ya, `ؤ` sur waw) et les petits `ۥ ۦ` ;
- **supprime la ponctuation arabe `، ؛`** (mid-verset, absente du JSON Hafs) ;
- unifie `ى/ي → ي`, `و → و`.

## Détection des sourates (`find_surah_starts`)
Le repère fiable de début de sourate est la ligne `سورة <nom>` (nom seul, sans plage
de versets), éventuellement suivie d'un qualificatif (`مكية`, `مدنية`,
`عليه السلام`, `عليها السلام`). Les en-têtes `سورة <nom> X-Y` sont des en-têtes de
page. Le mapping est positionnel (`start + rang`), validé par le nom normalisé. La fin
du volume est le premier marqueur `تم الجزء` ou `الفهرس العام`. Cas particulier : la
sourate 1 (Al-Fâtiha) démarre sur `سورة الفاتحة <chiffre>` dans le vol1.

Anomalies OCR gérées :
- `سورة غافر (۱)` — marqueur de note OCR `(۱)` collé au nom ;
- `سورة الممتحنة` en doublon (lignes consécutives) — dédupliqué ;
- `سورة محمد ﷺ` — honorifique `ﷺ` (U+FDFA) retiré ;
- faux positifs « citation de verset » (`سورة طه وَاضْمُمْ…`, `سورة الشورى أي ليس…`) —
  filtrés par le compte de jetons du nom (≤ 2 après le qualificatif) ;
- en-tête de page tronqué `سورة هود -` (plage perdue) — ignoré ;
- notes en format `۲) texte` (parenthèse ouvrante perdue) — `FOOTNOTE_START` accepte
  `n) texte` et le préfixe `. `.

## Workflow « Google Doc = source de vérité »
1. Corriger le **Google Doc** (importé depuis le `.docx`).
2. Relancer `generate-tafsir.py --all --upload --remote` pour **régénérer les HTML** à
   partir du contenu à jour (l'export Google Doc peut remplacer la source texte).

## Fichiers versionnés
- `scripts/generate-tafsir.py` + `scripts/check-tafsir.py` + `output/tafsir/<n>.html`
  (1→114) sont versionnés.
- `output/tafsir/<n>.docx` **hors dépôt** (`.gitignore` `output/tafsir/*.docx`) : ce
  sont les sources Google Doc locales.

## Vérifications
- `npm test` 259/259 · `npm run check` 0 erreur · `npm run build` OK.
- `scripts/check-tafsir.py --all-volumes` : 0 fuite de verset, 0 fuite d'en-tête, 0 bruit.
- `/quran/tafseer/<n>` (1→114) sert l'HTML généré (Noto Naskh 14 pt, versets gras,
  notes grises inline, un paragraphe par verset).

## Corrections notables de cette passe
- **Fuite de texte (basmala)** : `is_basmala` ne correspondait qu'à « بسم الله » en
  sous-chaîne, donc une mention « باسم الله » au milieu de l'explication déclenchait
  le saut « méta avant basmala » et **supprimait tout ce qui précédait** sur la page.
  Corrigé : `is_basmala` ne retient que la basmala seule. 21 sourates concernées
  (ex. Fâtiha page 14 — le débat des écoles + le hadith d'Abû Hurayra).

## Limites connues (OCR des volumes)
- Marqueurs d'ayah et numéros de notes mélangent chiffres arabes/persans/latins.
- Le tafseer suit l'orthographe du livre (pas de synchro verset-à-verset).
- **Renvois de note non résolus** : ~15 sur 114 sourates (définition perdue ou fusionnée
  par l'OCR). Le texte d'explication reste complet ; corriger via le bouton **Edit**.
- **Numéros de verset perdus** : quelques marqueurs « - texte » sans numéro (OCR), et
  les tirets de citation « - » dans le texte — corriger via le bouton **Edit**.
