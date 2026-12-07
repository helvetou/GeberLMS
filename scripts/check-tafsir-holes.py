#!/usr/bin/env python3
"""Vérifie les « trous » du tafsir (versets sans explication) sur toutes les sourates.

Le tafsir source est « الميسر في التفسير المختصر » (اختصار تفسير النسفي) : c'est un
تفسير مختصر qui n'explique pas chaque verset (il saute ceux qui n'ont pas besoin
d'explication). Ce script compare, pour chaque sourate, la couverture du texte source
(en-têtes de page « سورة X N-M ») au nombre total de versets, et liste les versets
sans tafsir.

Usage :
  python3 scripts/check-tafsir-holes.py
  python3 scripts/check-tafsir-holes.py --surah 4
  python3 scripts/check-tafsir-holes.py --json
"""
import argparse
import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# charger les helpers de generate-tafsir.py (VOLUMES, find_surah_starts, extract_blocks)
def _load_gt():
    spec = importlib.util.spec_from_file_location("gt", ROOT / "scripts" / "generate-tafsir.py")
    gt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gt)
    return gt


DIG = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹', '01234567890123456789')
# « سورة <nom> N[-ـM]? » : plage de versets (ou verset unique) en en-tête de page
HDR = re.compile(r'^سورة\s+(.+?)\s+([٠-٩0-9۰-۹]+)(?:[-ـ]([٠-٩0-9۰-۹]+))?\s*$')


def surah_holes(gt) -> dict[int, list[int]]:
    """Retourne {n° sourate: [versets sans tafsir]} à partir des en-têtes de page."""
    data = json.load(open(ROOT / 'input' / 'forcastedcourses' / 'qurandb'
                          / 'tafseerinput' / 'quran_hafs_alignedwithTafseer.json'))
    total_by_no = {d['id']: d['total_verses'] for d in data}
    basedir = ROOT / 'input' / 'forcastedcourses' / 'qurandb' / 'tafseerinput'

    holes = {}
    for vol, (vstart, vend, vfile) in gt.VOLUMES.items():
        src = (basedir / vfile).read_text(encoding='utf-8')
        try:
            starts = gt.find_surah_starts(src, vstart, vend)
        except SystemExit:
            continue
        blocks = gt.extract_blocks(src, vstart, vend)
        for (_, no) in starts:
            ranges = []
            for ln in blocks[no]:
                m = HDR.match(ln.strip())
                if m:
                    a = int(m.group(2).translate(DIG))
                    b = int(m.group(3).translate(DIG)) if m.group(3) else a
                    ranges.append((a, b))
            covered = set()
            for a, b in ranges:
                covered.update(range(a, b + 1))
            total = total_by_no.get(no)
            if total is None:
                continue
            missing = [n for n in range(1, total + 1) if n not in covered]
            holes[no] = missing
    return holes


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--surah', type=int, help='une seule sourate')
    ap.add_argument('--json', action='store_true', help='sortie JSON')
    args = ap.parse_args()

    gt = _load_gt()
    data = json.load(open(ROOT / 'input' / 'forcastedcourses' / 'qurandb'
                          / 'tafseerinput' / 'quran_hafs_alignedwithTafseer.json'))
    names_by_no = {d['id']: d['name'] for d in data}
    total_by_no = {d['id']: d['total_verses'] for d in data}
    holes = surah_holes(gt)

    if args.json:
        print(json.dumps({str(k): v for k, v in sorted(holes.items())}, ensure_ascii=False))
        return

    if args.surah:
        m = holes.get(args.surah)
        if m is None:
            print(f"sourate {args.surah} introuvable")
            return
        name = names_by_no[args.surah]
        print(f"{args.surah} {name} — {total_by_no[args.surah]} versets, "
              f"{len(m)} sans tafsir : {m or 'aucun'}")
        return

    total_holes = sum(len(v) for v in holes.values())
    total_verses = sum(total_by_no.values())
    print(f"{'n':>3} {'sourate':<14} {'vers':>4} {'trous':>4}  versets sans tafsir")
    print('-' * 72)
    for no in sorted(holes):
        m = holes[no]
        det = str(m) if len(m) <= 10 else f"{len(m)} versets"
        print(f"{no:>3} {names_by_no[no]:<14} {total_by_no[no]:>4} {len(m):>4}  {det}")
    print('-' * 72)
    print(f"Total : {total_holes} versets sans tafsir sur {total_verses} "
          f"({total_holes / total_verses:.1%}) — inhérent au تفسير مختصر.")


if __name__ == '__main__':
    main()
