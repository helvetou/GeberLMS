#!/usr/bin/env python3
"""
Génère le tafsir d'une sourate (versets Hafs en gras, explication en noir,
notes de bas de page inline en gris) sous deux formats :
  - .docx  (importable dans Google Docs — source de vérité)
  - .html  (14 pt, Noto Naskh Arabic, autonome, consultable navigateur)

Sources :
  - quran_hafs_alignedwithTafseer.json  → versets Hafs (par sourate/ayah)
  - volNMTN.rtf/.txt                    → texte du tafseer (explication + notes)
    vol4 = sourates 36→114, vol3 = 18→35, vol2 = 6→17, vol1 = 1→5

Usage :
  python3 scripts/generate-tafsir.py --volume 3 --list
  python3 scripts/generate-tafsir.py --volume 3 --surah 114 --out output/tafsir
  python3 scripts/generate-tafsir.py --volume 3 --all --upload --remote

Le Google Doc généré depuis le .docx est la source de vérité : corriger le
Google Doc, puis relancer ce script (ou ré-exporter) pour régénérer l'HTML.
"""
import argparse
import bisect
import difflib
import json
import re
from pathlib import Path

# ─── Chemins par défaut ────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_JSON = ROOT / "input" / "forcastedcourses" / "qurandb" / "tafseerinput" / "quran_hafs_alignedwithTafseer.json"
DEFAULT_RTF = ROOT / "input" / "forcastedcourses" / "qurandb" / "tafseerinput" / "vol4MTN.rtf"
DEFAULT_OUT = ROOT / "output" / "tafsir"
R2_BUCKET = 'geberlms-files'

# ─── Normalisation des chiffres (arabes / persans → latins) ─────────────────
DIGIT_TRANS = str.maketrans({
    '٠': '0', '١': '1', '٢': '2', '٣': '3', '٤': '4',
    '٥': '5', '٦': '6', '٧': '7', '٨': '8', '٩': '9',
    '۰': '0', '۱': '1', '۲': '2', '۳': '3', '۴': '4',
    '۵': '5', '۶': '6', '۷': '7', '۸': '8', '۹': '9',
})

def norm_digits(s: str) -> str:
    return s.translate(DIGIT_TRANS)


def normalize_verse(s: str) -> str:
    """Normalisation agressive pour faire correspondre le texte de verset du RTF
    (orthographe courante, alef explicite) au texte Hafs du JSON (orthographe du
    moushaf de Médine : alef suscrit ٰ, petit waw/ya ۥ/ۦ).

    Supprime tous les alefs et hamza, unifie ya/waw : les seules lettres restantes
    sont les consonnes « réelles », ce qui absorbe les écarts orthographiques
    (ex. منٰفقون vs منافقون).
    """
    import unicodedata
    out = []
    for c in s:
        if unicodedata.category(c) in ('Mn', 'Me') or c == '\u0640':
            continue  # diacritiques, tatweel, alef suscrit (ٰ)
        if c in 'أإآٱا':
            continue  # toutes les formes d'alef
        if c in 'ىي':
            out.append('ي')
        elif c == 'و':
            out.append('و')
        elif c in 'ءئؤ':
            continue  # hamza (isolée ou sur siège ya/waw)
        elif c in 'ۥۦ':
            continue  # petit waw/ya
        elif c in '،؛':
            continue  # ponctuation arabe mid-verset (OCR) — absente du JSON Hafs
        else:
            out.append(c)
    return ''.join(out).replace(' ', '')

# Motifs de bruit à retirer
PAGE_NUMBER = re.compile(r'^\s*\d+\s*$')                 # numéro de page isolé
BASMALA = re.compile(r'^[\s\S]*?بِ?sْمِ?\s*اللهِ?\s*الرَّحْمَ?نِ?\s*الرَّحِيمِ?\s*$')
FOOTNOTE_START = re.compile(r'^[.\s)]*\(?(\d+)\)\s*(.*)$')
INLINE_NOTE = re.compile(r'\((\d+)\)')

def is_page_number(line: str) -> bool:
    t = norm_digits(line).strip()
    if not t:
        return False
    # "1014", "۱۰۱۳", "01.1٥" (garbage OCR)
    return bool(re.fullmatch(r'\d+', t)) or bool(re.fullmatch(r'\d+[.]\d+[٠-٩۰-۹]?', t))

def is_basmala(line: str) -> bool:
    """True si la ligne est la basmala seule (« بسم الله الرحمن الرحيم »,
    éventuellement diacritée ou suivie d'un marqueur). Évite de confondre une
    mention « باسم الله » dans le texte d'explication avec la basmala."""
    import unicodedata
    t = ''.join(c for c in line.strip() if unicodedata.category(c) != 'Mn').replace(' ', '')
    return t.startswith('بسماللهالرحمنالرحيم') and len(t) <= 22


def header_probe(line: str) -> str:
    """Normalise une ligne pour détecter les en-têtes de sourate : retire
    l'honorifique ﷺ (U+FDFA) et le marqueur OCR « (n) » final."""
    t = line.replace('\ufdfa', '').strip()
    t = re.sub(r'\([^)]*\)$', '', t).strip()
    return t


# Fragments de décor de page (OCR) — jamais du contenu de tafseer.
PAGE_NOISE_FRAGMENTS = frozenset({
    'ج', 'ج.', 'رج', 'روج', 'رود', 'رور', 'اردو', 'وستم', 'مدورة',
    'و', 'ه', 'وو', 'ور', 'وج', 'ود', 'وس',
})


def is_page_noise(line: str) -> bool:
    """Décor de page : fragments de « صلى الله عليه وسلم » (lettres persanes/
    ourdoues non arabes ے/ی), débris isolés, ou lignes sans aucune lettre arabe
    (symboles, chiffres latins, fragments de note comme « (142 »)."""
    t = line.strip()
    if not t:
        return True
    if any(c in t for c in 'ےی'):  # U+06D2 / U+06CC — OCR de « صلى »
        return True
    if t in PAGE_NOISE_FRAGMENTS:
        return True
    if not re.search(r'[\u0621-\u064A]', t):
        return True  # aucune lettre arabe → bruit (symbole, chiffre, fragment)
    return False


def normalize_surah_name(s: str) -> str:
    """Normalisation pour valider le nom d'une sourate : comme normalize_verse,
    mais en unifiant aussi و/ي (tolère les écarts de casse grammaticale du type
    المنافقون / المنافقين dans l'OCR)."""
    return normalize_verse(s).replace('و', 'ي')


# ─── Extraction des sourates depuis le RTF/TXT ────────────────────────────
# Qualificatifs pouvant suivre le nom d'une sourate dans un en-tête de début.
SURAH_QUALIFIERS = (
    'عليه الصلاة والسلام',
    'عليه السلام',
    'عليها السلام',
    'مكية',
    'مدنية',
)


def strip_honorific(s: str) -> str:
    """Retire l'honorifique ﷺ (U+FDFA) et le marqueur OCR « (n) » final."""
    t = s.replace('\ufdfa', '').strip()
    t = re.sub(r'\([^)]*\)$', '', t).strip()
    return t


def surah_name_part(rest: str) -> str | None:
    """Retourne le nom nu de la sourate si la ligne (après « سورة ») ressemble à
    un en-tête de début de sourate : nom + qualificatif optionnel, sans chiffre.
    Retourne None sinon (en-tête de page, citation de verset, bruit)."""
    t = strip_honorific(rest)
    if not t:
        return None
    # retire un qualificatif final (« مكية », « عليه السلام »…)
    for q in sorted(SURAH_QUALIFIERS, key=len, reverse=True):
        if t.endswith(q):
            t = t[: -len(q)].strip()
            break
    if not t:
        return None
    if re.search(r'[0-9٠-٩۰-۹]', t):
        return None  # en-tête de page « سورة X ١-٥ »
    if any(c in t for c in '،]'):
        return None  # citation de verset dans le texte
    if 'فقال' in t:
        return None  # faux positif
    if re.search(r'[-–—]', t):
        return None  # en-tête de page tronqué « سورة هود - »
    if 1 <= len(t.split()) <= 2:
        return t
    return None


def is_page_header_line(t: str) -> bool:
    """En-tête de page de sourate : « سورة X ١-٥ », « سورة الفاتحة 1 », « سورة هود - »."""
    if not t.startswith('سورة '):
        return False
    rest = strip_honorific(t[len('سورة '):])  # retire ﷺ (ex. « سورة محمد ﷺ 9-13 »)
    return bool(re.match(r'^\S+\s*[0-9٠-٩۰-۹]', rest) or re.fullmatch(r'\S+\s*[-–—]\s*', rest))


def is_volume_header(t: str) -> bool:
    """En-tête de volume/juz : « المجلد الثاني », « الجلد الثاني », « الجزء الثاني ».
    Insensible aux diacritiques (« الجَلد »)."""
    import unicodedata
    t_norm = ''.join(c for c in t if unicodedata.category(c) != 'Mn')
    return bool(re.match(r'^(ال?م?جلد|الجزء)\s+\S+\s*$', t_norm))


def find_end_index(lines: list[str]) -> int:
    """Première ligne marquant la fin du contenu : « تم الجزء » ou l'index."""
    for i, l in enumerate(lines):
        if 'تم الجزء' in l or 'الفهرس العام' in l:
            return i
    return len(lines)


def find_surah_starts(rtf_text: str, start_surah: int, end_surah: int,
                      names_by_no: dict[int, str] | None = None) -> list[tuple[int, int]]:
    """Retourne [(index_ligne, numéro_sourate)] pour les sourates start_surah..end_surah.

    Les en-têtes de page « سورة <nom> X-Y » (plage de versets) et les citations
    de verset sont écartés. Cas particulier : la sourate 1 (Al-Fâtiha) démarre
    sur une ligne « سورة الفاتحة <chiffre> » dans le vol1.
    """
    lines = rtf_text.splitlines()
    end_idx = find_end_index(lines)
    expected = end_surah - start_surah + 1
    candidates: list[tuple[int, str]] = []

    if start_surah == 1:
        # Al-Fâtiha : le premier « سورة الفاتحة … » (même avec chiffre de page).
        i = next((k for k in range(end_idx)
                  if lines[k].strip().startswith('سورة الفاتحة')), None)
        if i is None:
            raise SystemExit("Sourate 1 (الفاتحة) introuvable dans le volume.")
        candidates.append((i, 'الفاتحة'))
        scan_from = i + 1
    else:
        scan_from = 0

    for k in range(scan_from, end_idx):
        l = lines[k].strip()
        if not l.startswith('سورة '):
            continue
        name = surah_name_part(l[len('سورة '):])
        if name is None:
            continue
        candidates.append((k, name))

    # Dédupliquer les doublons OCR consécutifs (ex. « سورة الممتحنة » x2).
    dedup: list[tuple[int, str]] = []
    for i, name in candidates:
        if dedup and dedup[-1][1] == name:
            continue
        dedup.append((i, name))

    if len(dedup) != expected:
        raise SystemExit(
            f"Attendu {expected} sourates ({start_surah}..{end_surah}), "
            f"trouvé {len(dedup)}. Vérifier les en-têtes du volume."
        )

    if names_by_no:
        for (i, name), no in zip(dedup, range(start_surah, end_surah + 1)):
            if normalize_surah_name(name) != normalize_surah_name(names_by_no[no]):
                raise SystemExit(
                    f"Sourate {no}: nom détecté « {name} » ≠ attendu "
                    f"« {names_by_no[no]} » (ligne {i + 1})."
                )
    return [(i, start_surah + idx) for idx, (i, _) in enumerate(dedup)]


def extract_blocks(rtf_text: str, start_surah: int, end_surah: int) -> dict[int, list[str]]:
    """Retourne {numéro_sourate: lignes_du_bloc} pour les sourates start_surah..end_surah."""
    lines = rtf_text.splitlines()
    end_idx = find_end_index(lines)
    starts = find_surah_starts(rtf_text, start_surah, end_surah)
    blocks = {}
    for k, (line_idx, surah_no) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else end_idx
        blocks[surah_no] = lines[line_idx:end]
    return blocks


# ─── Parsing du bloc en (explication, notes) ───────────────────────────────
# Similarité minimale (fraction de caractères en commun, dans l'ordre) pour
# reconnaître une ligne comme du texte de verset Hafs malgré les erreurs d'OCR.
VERSE_MATCH_THRESHOLD = 0.85
# Porte de tri-grammes (rapide) : en dessous, la ligne n'est sûrement pas du verset.
VERSE_TRIGRAM_GATE = 0.25


def _trigrams(s: str) -> set[str]:
    if len(s) < 3:
        return {s} if s else set()
    return {s[i:i + 3] for i in range(len(s) - 2)}


def _verse_matcher(verse_concat: str) -> tuple[str, set[str]]:
    """État de matching de verset : (concaténation Hafs normalisée, tri-grammes)."""
    return (verse_concat, _trigrams(verse_concat))


def _verse_contains(candidate: str, matcher: tuple[str, set[str]],
                    threshold: float = VERSE_MATCH_THRESHOLD) -> bool:
    """True si `candidate` (normalisé) est « presque » une sous-séquence du texte
    Hafs concaténé — tolère les substitutions/insertions/suppressions d'OCR qui
    casseraient l'égalité stricte (ex. افترنه vs افتراه, ضحتها vs ضحاها)."""
    if not candidate:
        return False
    verse_concat, verse_tri = matcher
    if candidate in verse_concat:
        return True  # chemin rapide exact
    ct = _trigrams(candidate)
    if ct and (len(ct & verse_tri) / len(ct)) < VERSE_TRIGRAM_GATE:
        return False  # porte rapide : trop peu de tri-grammes communs
    sm = difflib.SequenceMatcher(None, candidate, verse_concat, autojunk=False)
    matched = sum(b.size for b in sm.get_matching_blocks())
    return (matched / len(candidate)) >= threshold


def _strip_verse_block(body: list[str], matcher: tuple[str, set[str]]) -> list[str]:
    """Retire le bloc de verset en tête du corps (concaténation des ayat de la
    page, éventuellement coupée sur plusieurs lignes). Contexte garanti (début de
    page), donc matching tolérant aux erreurs d'OCR (seuil bas)."""
    matched = 0
    for line in body:
        n = normalize_verse(line)
        if not n:
            break  # ligne sans lettres arabes → pas un verset
        if _verse_contains(n, matcher, threshold=0.95):
            matched += 1
        else:
            break
    return body[matched:]


def _split_on_middle_verse(body: list[str], matcher: tuple[str, set[str]]) -> list[list[str]]:
    """Découpe le corps (déjà privé de son bloc de verset de tête) en pages sur
    les blocs de verset de ≥ 2 lignes consécutives — ils signalent une page
    fusionnée dont l'en-tête a été perdu par l'OCR. Les lignes de verset sont
    écartées ; une ligne isolée qui ressemble à un verset est conservée (citation)."""
    pages: list[list[str]] = []
    current: list[str] = []
    verse_buf: list[str] = []
    for line in body:
        n = normalize_verse(line)
        if not n:
            # ligne sans lettres arabes (ponctuation/bruit) : pas un verset
            if len(verse_buf) >= 2:
                if current:
                    pages.append(current)
                    current = []
            else:
                current.extend(verse_buf)
            verse_buf = []
            current.append(line)
            continue
        if n in matcher[0]:
            verse_buf.append(line)
        else:
            if len(verse_buf) >= 2:
                if current:
                    pages.append(current)
                    current = []
            else:
                current.extend(verse_buf)
            verse_buf = []
            current.append(line)
    if len(verse_buf) >= 2:
        if current:
            pages.append(current)
            current = []
    else:
        current.extend(verse_buf)
    if current:
        pages.append(current)
    return pages


# Marqueur de numéro d'ayah en tête de ligne (explication) : « ۱۳ - », « 16 - », « -١- »
VERSE_MARKER = re.compile(r'^-?\s*[0-9٠-٩۰-۹]{1,3}\s*[-–—]')

# Marqueur fusionné « N-M- » : deux numéros de versets collés par l'OCR
# (ex. « 83-82- » pour les versets 82-83 dont le tafsir est sur la même ligne).
TWO_NUM_MARKER = re.compile(r'^-?\s*([0-9٠-٩۰-۹]{1,3})\s*[-–—]\s*([0-9٠-٩۰-۹]{1,3})\s*[-–—]')

# Lettres uniques qui sont en réalité des chiffres mal lus par l'OCR (numéro de verset).
GARBLED_DIGIT_MAP = {'ه': '5', 'V': '5', 'v': '5'}


def _is_isolated_marker(t: str) -> bool:
    """Ligne = numéro de verset isolé (chiffre seul, ou lettre unique issue d'un
    chiffre mal lu par l'OCR : ه=٥, V=٥, ج/و)."""
    t = t.strip()
    if not t:
        return False
    if re.fullmatch(r'-?\s*[0-9٠-٩۰-۹]{1,3}', norm_digits(t)):
        return True
    if re.fullmatch(r'[هوججVv]', t):
        return True
    return False


def _parse_notes(notes_block: list[str]) -> dict[str, str]:
    """Parse un bloc de notes « (n) texte » (multi-lignes) en dict {n: texte}."""
    notes: dict[str, str] = {}
    cur_key = None
    for t in notes_block:
        m = FOOTNOTE_START.match(norm_digits(t))
        if m:
            cur_key = m.group(1)
            notes[cur_key] = m.group(2).strip()
        elif cur_key is not None:
            notes[cur_key] = (notes[cur_key] + ' ' + t.strip()).strip()
    for k in notes:
        notes[k] = re.sub(r'\s+\.', '.', notes[k])
        notes[k] = notes[k].rstrip('(').strip()
    return notes


# ─── Récupération du numéro de verset (marqueur perdu par l'OCR) ───────────
# Quand le marqueur « N - » d'un verset est perdu ou dégradé par l'OCR, le tafsir
# commence quand même par citer le début du texte Hafs du verset. On retrouve le
# numéro en comparant les premiers mots de la ligne aux premiers mots de chaque
# verset (sous-séquence ordonnée, tolérante aux écarts d'OCR).
ARABIC_WORD = re.compile(r'[\u0621-\u064A]+')
# Mot arabe avec signes (diacritiques, alef suscrit, tatweel) — pour repérer les
# frontières de mots dans le texte brut tout en conservant les positions d'origine.
ARABIC_WORD_SYMS = re.compile(r'[\u0621-\u064A\u064B-\u065F\u0670\u0640]+')


def _norm_chars(s: str) -> tuple[str, list[int]]:
    """Normalisation « par mots » (conserve les espaces) avec positions d'origine."""
    import unicodedata
    out: list[str] = []
    pos: list[int] = []
    for i, c in enumerate(s):
        if unicodedata.category(c) in ('Mn', 'Me') or c == '\u0640':
            continue
        if c in 'أإآٱا':
            out.append('ا')
        elif c in 'ىي':
            out.append('ي')
        elif c in 'ءئؤ':
            continue
        elif c in 'ۥۦ':
            continue
        elif c in '،؛':
            out.append(' ')
        else:
            out.append(c)
        pos.append(i)
    return ''.join(out), pos


def _word_norm(s: str) -> str:
    """Normalisation « par mots » (conserve les espaces) : diacritiques/tatweel
    retirés, alef unifié, ya/waw unifiés, hamza et petit waw/ya supprimés."""
    return _norm_chars(s)[0]


def _split_at_verse_start(text: str, verse_words: list[str],
                          min_words: int = 3) -> tuple[str, str] | None:
    """Si `text` contient en son sein le début du texte Hafs (`min_words` mots,
    tolérance d'OCR), retourne (avant, après) coupés à cet endroit — sinon None.
    Utilisé pour séparer deux versets fusionnés sous un même marqueur « N-M- »."""
    if len(verse_words) < min_words:
        return None
    matches = list(ARABIC_WORD_SYMS.finditer(text))
    if len(matches) < min_words:
        return None
    words = [_word_norm(m.group()) for m in matches]
    positions = [m.start() for m in matches]
    for i in range(len(words) - min_words + 1):
        if all(_word_sim(words[i + j], verse_words[j]) >= 0.82 for j in range(min_words)):
            before = text[:positions[i]].rstrip()
            after = text[positions[i]:].lstrip()
            if before and after:
                return before, after
    return None


def _line_words(s: str) -> list[str]:
    return ARABIC_WORD.findall(_word_norm(s))


def _word_sim(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if abs(len(a) - len(b)) > 2:
        return 0.0  # trop différents en longueur : pas un simple écart d'OCR
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _subseq_matches(w: list[str], v: list[str]) -> int:
    """Nombre de mots de `w` retrouvés dans `v`, en ordre (sous-séquence)."""
    vi = 0
    matched = 0
    for wi in w:
        for j in range(vi, len(v)):
            if _word_sim(wi, v[j]) >= 0.82:
                matched += 1
                vi = j + 1
                break
    return matched


def _make_verse_index(verses) -> list[tuple[int, list[str]]]:
    """Liste (numéro, mots normalisés) de chaque verset, pour le scan du préfixe."""
    return [(i + 1, _line_words(v)) for i, v in enumerate(verses)]


def _prefix_len(w: list[str], vw: list[str]) -> int:
    """Longueur du préfixe contigu où w[i] ≈ vw[i] (1er mot plus tolérant pour
    absorber un début dégradé par l'OCR : « يتأيها » pour « يأيها »)."""
    n = 0
    for i in range(min(len(w), len(vw))):
        thr = 0.70 if i == 0 else 0.85
        if _word_sim(w[i], vw[i]) >= thr:
            n += 1
        else:
            break
    return n


def _leading_verse_number(line: str, verse_index: list[tuple[int, list[str]]],
                         min_no: int | None = None, min_prefix: int = 2,
                         max_no: int | None = None) -> int | None:
    """Si `line` commence par le début du texte Hafs du verset N, retourne N.

    Le 1er mot ancre le verset (tolérance d'OCR 0.70, donc « والذين »≈« الذين »
    reste possible mais départagé par l'égalité exacte) ; les mots suivants doivent
    coller fortement. L'insertion de mots d'explication au milieu de la citation
    est tolérée via la sous-séquence ordonnée. `min_no`/`max_no` bornent le verset
    au « trou » courant (entre le dernier marqueur émis et le prochain marqueur
    explicite). `min_prefix` relève le seuil de préfixe contigu exigé (2 pour
    « - texte », 3 sinon)."""
    w = _line_words(line)
    if len(w) < 2:
        return None
    candidates = [w]
    if len(w[0]) == 1 and w[0] in 'هوج':
        candidates.append(w[1:])
    best = None
    best_key = None
    for cand in candidates:
        if len(cand) < 2:
            continue
        for idx, vw in verse_index:
            if not vw:
                continue
            if min_no is not None and idx < min_no:
                continue
            if max_no is not None and idx >= max_no:
                continue
            # porte rapide : le 1er mot doit ressembler au 1er mot du verset
            if _word_sim(cand[0], vw[0]) < 0.70:
                continue
            p = _prefix_len(cand, vw)
            if p < min_prefix:
                continue
            score = p * 2.0 + _subseq_matches(cand[p:], vw[p:])
            # départage : égalité exacte du 1er mot, puis score, puis numéro croissant
            key = (cand[0] == vw[0], round(score, 2), -idx)
            if best_key is None or key > best_key:
                best_key = key
                best = idx
    return best


def _strip_leading_junk(s: str) -> str:
    """Retire le marqueur dégradé en tête d'une ligne de tafsir récupérée :
    chiffre isolé (« ه »=٥), numéro (« 55 », « 1044 »), tirets et rubʿ « ۞ »."""
    s = norm_digits(s).strip()
    s = re.sub(r'^[هوجج]\s+', '', s)          # chiffre arabe mal lu en tête
    s = re.sub(r'^[\s\-–—0-9]+\s*', '', s)   # numéro + tirets résiduels
    s = re.sub(r'^۞\s*', '', s)               # marqueur de rubʿ résiduel
    return s.strip()


def _emit(explanation: list[str], notes: dict[str, str], output_lines: list[str],
          verse_index: list[tuple[int, list[str]]] | None = None, state: list[int] | None = None,
          explicit_sorted: list[int] | None = None) -> None:
    """Émet les paragraphes d'explication : notes résolues inline, et lignes
    jointes en paragraphes compacts (une nouvelle ligne seulement au début d'un
    nouveau verset). `state[0]` suit le dernier numéro de verset émis pour ne
    récupérer que les versets du « trou » courant (borné par le prochain marqueur
    explicite via `explicit_sorted`)."""
    cur: str | None = None
    pending_split: int | None = None  # verset à séparer d'un marqueur fusionné « N-M- »
    for para in explanation:
        out = norm_digits(para)
        def repl(m):
            k = m.group(1)
            return f'({notes[k]})' if k in notes else m.group(0)
        out = INLINE_NOTE.sub(repl, out).strip()
        if not out:
            continue
        # marqueur fusionné « N-M- » : deux versets adjacents collés par l'OCR
        m2 = TWO_NUM_MARKER.match(out)
        if m2:
            a = int(m2.group(1))
            b = int(m2.group(2))
            lo, hi = min(a, b), max(a, b)
            if hi == lo + 1:  # fusion réelle de deux versets adjacents
                text = _strip_leading_junk(out[m2.end():])
                vw = verse_index[hi - 1][1] if verse_index and hi - 1 < len(verse_index) else []
                # le début du verset hi peut être sur la même ligne que le marqueur
                parts = _split_at_verse_start(text, vw, 3) if vw else None
                if parts is not None:
                    before, after = parts
                    if cur:
                        output_lines.append(cur)
                    cur = f'{lo} - {before}' if before else f'{lo} -'
                    output_lines.append(cur)
                    cur = f'{hi} - {after}'
                    if state is not None:
                        state[0] = hi
                    pending_split = None
                else:
                    if cur:
                        output_lines.append(cur)
                    cur = f'{lo} - {text}' if text else f'{lo} -'
                    if state is not None:
                        state[0] = lo
                    pending_split = hi
                continue
            # sinon (plage « 124-126 », bruit…) : traiter comme un marqueur simple
        # début de verset : « N - », « N- », « -N »
        m = VERSE_MARKER.match(out)
        if m:
            digs = re.findall(r'\d+', m.group(0))
            num = int(digs[0]) if digs else 0
            if cur:
                output_lines.append(cur)
            cur = out
            if state is not None:
                state[0] = num
            pending_split = None
            continue
        min_no = (state[0] + 1) if state is not None else None
        max_no = None
        if explicit_sorted is not None and min_no is not None:
            i = bisect.bisect_right(explicit_sorted, state[0])
            if i < len(explicit_sorted):
                max_no = explicit_sorted[i]  # prochain marqueur explicite (borne haute exclue)
        # « - texte » (numéro perdu) : début de verset certain — seuil plus bas
        if re.match(r'^[-–—]\s', out):
            if cur:
                output_lines.append(cur)
            vn = _leading_verse_number(out, verse_index, min_no, 2, max_no) if verse_index else None
            cur = f'{vn} - {_strip_leading_junk(out)}' if vn else out
            if vn and state is not None:
                state[0] = vn
            pending_split = None
            continue
        # séparer un verset fusionné : le début du texte Hafs du verset `hi`
        # apparaît au sein d'une ligne de continuation
        if pending_split is not None and verse_index is not None:
            vw = verse_index[pending_split - 1][1] if pending_split - 1 < len(verse_index) else []
            if vw:
                parts = _split_at_verse_start(out, vw, 3)
                if parts is not None:
                    before, after = parts
                    if cur:
                        cur = cur + ' ' + before
                    else:
                        cur = before
                    output_lines.append(cur)
                    cur = f'{pending_split} - {after}'
                    if state is not None:
                        state[0] = pending_split
                    pending_split = None
                    continue
        # sans marqueur : peut-être un début de verset dont le numéro est perdu
        # (le bornage au « trou » courant évite de mal étiqueter une citation interne)
        vn = _leading_verse_number(out, verse_index, min_no, 2, max_no) if verse_index else None
        if vn is not None:
            if cur:
                output_lines.append(cur)
            cur = f'{vn} - {_strip_leading_junk(out)}'
            if state is not None:
                state[0] = vn
            pending_split = None
            continue
        cur = out if cur is None else cur + ' ' + out
    if cur:
        output_lines.append(cur)


def _resolve_page(page: list[str], output_lines: list[str],
                  verse_index: list[tuple[int, list[str]]] | None = None,
                  state: list[int] | None = None,
                  explicit_sorted: list[int] | None = None) -> None:
    """Résout les notes de bas de page d'une « page » : l'explication précède le
    bloc de notes (première ligne commençant par (n)). Si un marqueur d'ayah
    « N - » apparaît dans le bloc de notes, c'est le signe d'une page fusionnée
    (en-tête perdu) : on traite d'abord les notes déjà lues, puis on récure sur
    l'explication qui suit."""
    note_start = None
    for i, t in enumerate(page):
        if FOOTNOTE_START.match(norm_digits(t)):
            note_start = i
            break

    explanation = page if note_start is None else page[:note_start]
    notes_block = [] if note_start is None else page[note_start:]

    # Premier marqueur d'ayah dans le bloc de notes → frontière de page fusionnée.
    first_marker = None
    for i, t in enumerate(notes_block):
        if VERSE_MARKER.match(norm_digits(t)):
            first_marker = i
            break

    if first_marker is None:
        notes = _parse_notes(notes_block)
        _emit(explanation, notes, output_lines, verse_index, state, explicit_sorted)
    else:
        notes = _parse_notes(notes_block[:first_marker])
        _emit(explanation, notes, output_lines, verse_index, state, explicit_sorted)
        # Le reste (marqueur + explication + notes) est une page à part entière.
        _resolve_page(notes_block[first_marker:], output_lines, verse_index, state, explicit_sorted)


def _filter_page_body(page: list[str]) -> list[str]:
    """Filtre une page (liste de lignes brutes) en corps d'explication : écarte
    lignes vides, en-têtes, basmala, numéros de page, marqueurs isolés et bruit OCR.
    Re-attache aussi un numéro de verset isolé (« ه »=٥, « ١٤ ») à la ligne
    « - texte » qui le suit."""
    first_basmala = next((i for i, l in enumerate(page) if is_basmala(l.strip())), None)
    body: list[str] = []
    i = 0
    n = len(page)
    while i < n:
        t = page[i].strip()
        if not t:
            i += 1
            continue
        # numéro de verset isolé suivi de « - texte » → re-attacher « N - texte »
        if _is_isolated_marker(t):
            j = i + 1
            while j < n and not page[j].strip():
                j += 1
            if j < n and page[j].strip().startswith('- '):
                marker = GARBLED_DIGIT_MAP.get(t, norm_digits(t))
                rest = page[j].strip()[2:].strip()
                if rest:
                    body.append(f'{marker} - {rest}')
                i = j + 1
                continue
            i += 1
            continue  # numéro de page / marqueur isolé sans suite → ignorer
        if is_page_number(t) or is_volume_header(t) or is_basmala(t):
            i += 1
            continue
        if is_page_header_line(t):
            i += 1
            continue  # en-tête de page « سورة X ١-٥ » / « سورة هود - »
        if t.startswith('سورة ') and surah_name_part(t[len('سورة '):]) is not None:
            i += 1
            continue  # en-tête de début de sourate (« سورة X مكية », …)
        if re.fullmatch(r'-?\s*[0-9٠-٩۰-۹]+', norm_digits(t)):
            i += 1
            continue  # numéro d'ayah isolé « -٣ » / « ٤ »
        if re.fullmatch(r'\([0-9٠-٩۰-۹]+\)', norm_digits(t)):
            i += 1
            continue  # renvoi de note isolé « (۱) » (OCR) — pas une définition
        if is_page_noise(t):
            i += 1
            continue  # décor de page (fragments « صلى », juz, bas de page)
        # méta de la sourate (nom alternatif, type, nombre d'ayat) : avant la basmala
        if first_basmala is not None and i < first_basmala:
            i += 1
            continue
        body.append(t)
        i += 1
    return body


def parse_block(block: list[str], verses: list[str]) -> list[str]:
    """
    Découpe le bloc en pages (en-têtes de page, blocs de verset).
    Retourne les paragraphes d'explication (notes de bas de page résolues
    inline) ; le texte de verset du RTF (doublon des versets Hafs) est ignoré.
    """
    verse_concat = ''.join(normalize_verse(v) for v in verses)
    matcher = _verse_matcher(verse_concat)
    verse_index = _make_verse_index(verses)
    # Marqueurs explicites du bloc (bornes hautes des « trous » à compléter).
    explicit_sorted = sorted({
        int(re.findall(r'\d+', m.group(0))[0])
        for line in block
        if (m := VERSE_MARKER.match(norm_digits(line.strip())))
        and re.findall(r'\d+', m.group(0))
    })

    # Découpe en sections sur les en-têtes de page « سورة <nom> X-Y »
    sections: list[list[str]] = []
    current: list[str] = []
    for line in block:
        if is_page_header_line(header_probe(line)) and len(current) > 0:
            sections.append(current)
            current = []
        current.append(line)
    if current:
        sections.append(current)

    output_lines: list[str] = []
    state: list[int] = [0]  # dernier numéro de verset émis (contrainte d'ordre)

    for section in sections:
        body = _filter_page_body(section)
        # Retire le bloc de verset en tête (doublon du texte Hafs), puis découpe
        # sur les blocs de verset restants (pages fusionnées, en-tête perdu).
        body = _strip_verse_block(body, matcher)
        for page in _split_on_middle_verse(body, matcher):
            _resolve_page(page, output_lines, verse_index, state, explicit_sorted)

    return output_lines


# ─── Génération HTML ───────────────────────────────────────────────────────
def render_html(surah, paragraphs: list[str]) -> str:
    name_ar = surah['name']
    name_en = surah['transliteration']
    verses = surah['verses']
    verses_html = '\n'.join(
        f'<p class="verse"><span class="num">{i + 1}.</span> {v["text"]}</p>'
        for i, v in enumerate(verses)
    )
    paras_html = '\n'.join(_wrap_notes_html(p) for p in paragraphs)

    return f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{name_ar} — {name_en} — Tafsir</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Noto+Naskh+Arabic:wght@400;700&display=swap" rel="stylesheet" />
<style>
  :root {{
    --ink: #1a1a1a;
    --gray: #6b7280;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: #fbfaf7;
    color: var(--ink);
    font-family: 'Noto Naskh Arabic', serif;
    font-size: 14pt;
    line-height: 2;
  }}
  main {{ max-width: 46rem; margin: 0 auto; padding: 2rem 1.5rem 4rem; }}
  h1 {{ font-size: 1.9rem; text-align: center; margin: 0 0 .25rem; }}
  .sub {{ text-align: center; color: var(--gray); margin: 0 0 2rem; }}
  .verses {{
    border: 1px solid #e5e0d4;
    background: #fff;
    border-radius: 12px;
    padding: 1rem 1.25rem;
    margin-bottom: 2rem;
  }}
  .verse {{ font-weight: 700; font-size: 1.25rem; margin: .4rem 0; line-height: 1.9; }}
  .verse .num {{ color: var(--gray); font-size: .8rem; margin-left: .5rem; }}
  .t {{ margin: .6rem 0; text-align: justify; }}
  .note {{ color: var(--gray); }}
</style>
</head>
<body>
<main>
  <h1>سورة {name_ar}</h1>
  <p class="sub">{name_en} — {surah['total_verses']} آيات</p>
  <section class="verses">
{verses_html}
  </section>
  <section class="tafseer">
{paras_html}
  </section>
</main>
</body>
</html>
"""


def _wrap_notes_html(para: str) -> str:
    """Entoure les notes (…) d'un <span class=\"note\"> (gris)."""
    parts = re.split(r'(\([^()]*\))', para)
    out = []
    for part in parts:
        if not part:
            continue
        if part.startswith('(') and part.endswith(')'):
            out.append(f'<span class="note">{part}</span>')
        else:
            out.append(part)
    body = ''.join(out)
    return f'<p class="t">{body}</p>'


# ─── Génération DOCX ───────────────────────────────────────────────────────
def render_docx(surah, paragraphs: list[str], out_path: Path) -> None:
    from docx import Document
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()
    # style de base 14pt
    style = doc.styles['Normal']
    style.font.name = 'Noto Naskh Arabic'
    style.font.size = Pt(14)
    style.element.rPr.rFonts.set('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}cs', 'Noto Naskh Arabic')

    name_ar = surah['name']
    name_en = surah['transliteration']
    verses = surah['verses']

    h = doc.add_heading(f'سورة {name_ar}', level=1)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub = doc.add_paragraph(f'{name_en} — {surah["total_verses"]} آيات')
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER

    for i, v in enumerate(verses):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        run = p.add_run(f'{i + 1}. {v["text"]}')
        run.bold = True
        _set_arabic(run)

    for para in paragraphs:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        _add_para_with_notes(p, para)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path)


def _set_arabic(run):
    run.font.name = 'Noto Naskh Arabic'
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rFonts')
    if rFonts is None:
        rFonts = rPr.makeelement('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rFonts', {})
        rPr.append(rFonts)
    rFonts.set('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}cs', 'Noto Naskh Arabic')


def _add_para_with_notes(p, text: str):
    """Découpe un paragraphe en runs : texte noir + notes (…) en gris."""
    from docx.shared import Pt, RGBColor
    GRAY = RGBColor(0x6b, 0x72, 0x80)
    parts = re.split(r'(\([^()]*\))', text)
    for part in parts:
        if not part:
            continue
        run = p.add_run(part)
        _set_arabic(run)
        if part.startswith('(') and part.endswith(')'):
            run.font.color.rgb = GRAY


# ─── Main ───────────────────────────────────────────────────────────
# Volumes prédéfinis : numéro → (première sourate, dernière sourate, fichier).
VOLUMES = {
    4: (36, 114, 'vol4MTN.rtf'),
    3: (18, 35, 'vol3MTN.rtf'),
    2: (6, 17, 'vol2MTN.rtf'),
    1: (1, 5, 'vol1MTN.txt'),
}


def _upload_html(out_html: Path, surah_no: int, remote: bool) -> None:
    import subprocess
    key = f'quran/tafseer/{surah_no}.html'
    cmd = ['npx', 'wrangler', 'r2', 'object', 'put', f'{R2_BUCKET}/{key}', '--file', str(out_html)]
    cmd.append('--remote' if remote else '--local')
    subprocess.run(cmd, check=True)
    print(f'  HTML uploadé vers R2 : {key}')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--volume', type=int, choices=sorted(VOLUMES), default=None,
                    help='volume prédéfini (1..4) : règle --start/--end-surah/--rtf')
    ap.add_argument('--start', type=int, default=None,
                    help='première sourate du volume')
    ap.add_argument('--end-surah', type=int, default=None,
                    help='dernière sourate du volume')
    ap.add_argument('--surah', type=int, default=None,
                    help='numéro de sourate unique')
    ap.add_argument('--all', action='store_true',
                    help='traiter toutes les sourates du volume')
    ap.add_argument('--list', action='store_true',
                    help='lister les sourates détectées et quitter')
    ap.add_argument('--json', type=Path, default=DEFAULT_JSON)
    ap.add_argument('--rtf', type=Path, default=None,
                    help='source RTF/TXT (défaut : selon --volume)')
    ap.add_argument('--out', type=Path, default=DEFAULT_OUT)
    ap.add_argument('--upload', action='store_true', help='uploader le HTML vers R2 (bucket geberlms-files)')
    ap.add_argument('--remote', action='store_true', help='uploader vers R2 distant (sinon local)')
    args = ap.parse_args()

    vol = args.volume if args.volume is not None else 4
    vstart, vend, vfile = VOLUMES[vol]
    start = args.start if args.start is not None else vstart
    end_surah = args.end_surah if args.end_surah is not None else vend
    src = args.rtf if args.rtf is not None else DEFAULT_RTF.parent / vfile

    data = json.loads(args.json.read_text(encoding='utf-8'))
    by_no = {s['id']: s for s in data}
    names_by_no = {s['id']: s['name'] for s in data}
    rtf_text = src.read_text(encoding='utf-8')

    if args.list:
        for line_idx, no in find_surah_starts(rtf_text, start, end_surah, names_by_no):
            print(f'{no}\t{by_no[no]["name"]}\t(ligne {line_idx + 1})')
        return

    blocks = extract_blocks(rtf_text, start, end_surah)
    available = sorted(blocks)

    if args.all:
        targets = available
    elif args.surah is not None:
        targets = [args.surah]
    else:
        ap.error('fournir --surah N ou --all')

    for no in targets:
        if no not in blocks:
            raise SystemExit(f"Sourate {no} absente du volume (disponibles : {available[0]}..{available[-1]}).")
        surah = by_no[no]
        verses = [v['text'] for v in surah['verses']]
        paragraphs = parse_block(blocks[no], verses)

        html = render_html(surah, paragraphs)
        out_html = args.out / f'{no}.html'
        out_html.parent.mkdir(parents=True, exist_ok=True)
        out_html.write_text(html, encoding='utf-8')

        out_docx = args.out / f'{no}.docx'
        render_docx(surah, paragraphs, out_docx)

        print(f"Sourate {no} ({surah['name']}) : {len(paragraphs)} paragraphes")
        print(f'  HTML : {out_html}')
        print(f'  DOCX : {out_docx}')

        if args.upload:
            _upload_html(out_html, no, args.remote)


if __name__ == '__main__':
    main()
