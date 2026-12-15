#!/usr/bin/env python3
"""Place a measured BGM sting so its hit (t_hit) lands exactly on a story reveal.

Backed directly by bgm_catalog.py + catalog/bgm-catalog.json.
Outputs a ready bgm_segments entry:
  {track, start_sec, end_sec, offset_sec, fade_in_sec, fade_out_sec, volume}

Examples:
  python3 place_sting.py --list
  python3 place_sting.py sweep --reveal 30
  python3 place_sting.py sweep --reveal 1.0            # early reveal -> offset trims build
  python3 place_sting.py riser-wildfire --reveal 20 --max-build 3 --tail 2
"""

from __future__ import annotations

import argparse
import json
import sys

import bgm_catalog


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("sting", nargs="?", help="sting filename (see --list) or unique substring")
    ap.add_argument("--reveal", type=float, help="reel time (sec) where the hit must land")
    ap.add_argument("--max-build", type=float, help="max seconds of build before the hit (offset trims the rest)")
    ap.add_argument("--tail", type=float, help="seconds of tail to keep after the hit (default: full audible tail)")
    ap.add_argument("--volume", type=float, help="override suggested volume")
    ap.add_argument("--fade-in", type=float, default=0.0, help="fade-in duration in seconds (default: 0.0)")
    ap.add_argument("--fade-out", type=float, default=0.4, help="fade-out duration in seconds (default: 0.4)")
    ap.add_argument("--list", action="store_true", help="list all measured stings")
    ap.add_argument("--json", action="store_true", help="output raw JSON only (no comment header)")
    args = ap.parse_args()

    if args.list or not args.sting:
        cat = bgm_catalog.public_catalog()
        stings = [t for t in (cat.get("tracks") or []) if t.get("kind") == "sting"]
        if args.json:
            print(json.dumps(stings, ensure_ascii=False, indent=2))
            return
        for s in stings:
            t_hit = float(s.get("t_hit") or 0.0)
            dur = float(s.get("duration_s") or 0.0)
            vol = float(s.get("suggested_volume") or 0.35)
            mood = s.get("mood") or s.get("character") or ""
            print(f"{s['filename']:60s} t_hit={t_hit:5.2f}s  dur={dur:5.1f}s  vol={vol:.2f}  {mood}")
        return

    if args.reveal is None:
        sys.exit("--reveal is required (reel time in seconds where the hit lands)")

    try:
        res = bgm_catalog.place_sting(
            args.sting,
            reveal_sec=args.reveal,
            max_build_sec=args.max_build,
            tail_sec=args.tail,
            volume=args.volume,
            fade_in_sec=args.fade_in,
            fade_out_sec=args.fade_out,
        )
    except ValueError as exc:
        sys.exit(str(exc))

    seg = res["segment"]
    if not args.json:
        print(
            f"# {seg['track']}: hit at {res['hit_at_sec']:.2f}s = start {seg['start_sec']:.2f}s "
            f"+ build {res['build_sec']:.2f}s (t_hit {res['t_hit']:.2f}s, offset {seg['offset_sec']:.2f}s), "
            f"tail {res['tail_sec']:.2f}s"
        )
    print(json.dumps(seg, ensure_ascii=False))


if __name__ == "__main__":
    main()
