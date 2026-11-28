#!/usr/bin/env python3
"""
Contrôle de complétude de l'extraction du tafseer.

Pour chaque sourate d'un volume, compare la sortie extraite (`parse_block`) au
bloc source (`extract_blocks`) et signale :

  - coverage     : ratio de caractères arabes normalisés (sortie / contenu source),
                   ≃ 1.0 quand rien n'est perdu ni injecté ;
  - leaked_verse : paragraphes de sortie qui sont en réalité du texte de verset
                   Hafs (auraient dû être retirés) ;
  - leaked_header: paragraphes qui sont des en-têtes de volume/page/juz ;
  - noise        : paragraphes sans aucune lettre arabe (décor OCR) ;
  - unresolved   : renvois de note « (n) » non résolus ;
  - dropped_mark : paragraphes commençant par « - » sans numéro (marqueur de
                   verset perdu, ex. « ه » lu pour « ٥ »).

Usage :
  python3 scripts/check-tafsir.py --volume 3
  python3 scripts/check-tafsir.py --volume 3 --surah 32
  python3 scripts/check-tafsir.py --volume 1 --all-volumes
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_gt():
    import importlib.util
    spec = importlib.util.spec_from_file_location("gt", ROOT / "scripts" / "generate-tafsir.py")
    gt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gt)
    return gt


HEADER_RE = re.compile(r'^(ال?م?جلد|الجزء|سورة\s|تم\s|بسم\s)')


def arabic_len(s: str) -> int:
    return sum(1 for c in s if '\u0621' <= c <= '\u064A')


def _is_source_content_line(t: str, gt) -> bool:
    """Une ligne du bloc source est-elle du « contenu » (explication/note) ?"""
    if not t:
        return False
    if gt.is_page_number(t) or gt.is_volume_header(t) or gt.is_basmala(t):
        return False
    if gt.is_page_header_line(t):
        return False
    if t.startswith('سورة ') and gt.surah_name_part(t[len('سورة '):]) is not None:
        return False
    if re.fullmatch(r'-?\s*[0-9٠-٩۰-۹]+', gt.norm_digits(t)):
        return False
    if re.fullmatch(r'\([0-9٠-٩۰-۹]+\)', gt.norm_digits(t)):
        return False
    if gt.is_page_noise(t):
        return False
    return True


def check_surah(gt, block: list[str], verses: list[str]):
    verse_concat = ''.join(gt.normalize_verse(v) for v in verses)
    matcher = gt._verse_matcher(verse_concat)
    paras = gt.parse_block(block, verses)

    # ── détecteurs ────────────────────────────────────────────────
    leaked_verse = 0
    leaked_header = 0
    noise = 0
    unresolved = 0
    dropped_mark = 0

    for p in paras:
        norm = gt.normalize_verse(p)
        n_ar = arabic_len(norm)
        # verset Hafs qui fuit (le texte normalisé est un morceau du texte Hafs)
        if n_ar >= 12 and norm in matcher[0]:
            leaked_verse += 1
        # en-tête qui fuit
        if HEADER_RE.match(p.strip()):
            leaked_header += 1
        # bruit : pas de lettre arabe
        if n_ar == 0:
            noise += 1
        # renvoi de note non résolu
        unresolved += len(re.findall(r'\([0-9٠-٩۰-۹]+\)', p))
        # marqueur de verset perdu : « - texte » sans numéro devant
        if re.match(r'^-\s+[^0-9٠-٩۰-۹\s]', p.strip()):
            dropped_mark += 1

    # ── couverture (checksum grossier) ────────────────────────────
    source_ar = 0
    for line in block:
        t = line.strip()
        if not _is_source_content_line(t, gt):
            continue
        # retirer le texte de verset Hafs (match exact) du décompte source
        n = gt.normalize_verse(t)
        if n and n in matcher[0]:
            continue
        source_ar += arabic_len(n)

    output_ar = sum(arabic_len(gt.normalize_verse(p)) for p in paras)
    coverage = (output_ar / source_ar) if source_ar else 0.0

    return {
        'coverage': coverage,
        'leaked_verse': leaked_verse,
        'leaked_header': leaked_header,
        'noise': noise,
        'unresolved': unresolved,
        'dropped_mark': dropped_mark,
        'paragraphs': len(paras),
        'chars': output_ar,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--volume', type=int, default=4)
    ap.add_argument('--surah', type=int, default=None)
    ap.add_argument('--all-volumes', action='store_true')
    args = ap.parse_args()

    gt = _load_gt()
    data = json.loads((ROOT / 'input' / 'forcastedcourses' / 'qurandb' / 'tafseerinput' /
                       'quran_hafs_alignedwithTafseer.json').read_text(encoding='utf-8'))
    by_no = {s['id']: s for s in data}

    volumes = [1, 2, 3, 4] if args.all_volumes else [args.volume]
    n_surahs = n_flagged = 0
    for vol in volumes:
        vstart, vend, vfile = gt.VOLUMES[vol]
        src = gt.DEFAULT_RTF.parent / vfile
        rtf_text = src.read_text(encoding='utf-8')
        blocks = gt.extract_blocks(rtf_text, vstart, vend)
        targets = [args.surah] if args.surah is not None else sorted(blocks)
        for no in targets:
            if no not in blocks:
                continue
            verses = [v['text'] for v in by_no[no]['verses']]
            r = check_surah(gt, blocks[no], verses)
            flags = []
            if r['leaked_verse']:
                flags.append(f"verse_leak={r['leaked_verse']}")
            if r['leaked_header']:
                flags.append(f"header_leak={r['leaked_header']}")
            if r['noise']:
                flags.append(f"noise={r['noise']}")
            if r['unresolved']:
                flags.append(f"unresolved={r['unresolved']}")
            if r['dropped_mark']:
                flags.append(f"dropped_mark={r['dropped_mark']}")
            status = '⚠ ' + ' '.join(flags) if flags else 'OK'
            if flags:
                n_flagged += 1
            n_surahs += 1
            print(f"{no:>3} {by_no[no]['name']:<12} chars={r['chars']:<5} "
                  f"paras={r['paragraphs']:<4} {status}")
    print(f"\n{n_flagged}/{n_surahs} sourates signalées.")


if __name__ == '__main__':
    main()
