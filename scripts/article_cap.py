# -*- coding: utf-8 -*-
"""1回の枠で書く記事は1本まで。超えた分は下書き（articles/_held/）へ移し、次の回の1本にする。

指示（automation/multi_site_prompt.txt）は「新規記事を1本」だが、記事を書く工程は「増えたか」しか見ておらず、
2026-12-13 のお客様の社の回で AI が2本書き、2本とも公開された（その日は1日1本の設定で3本）。
運用者の決定（2026-12-14）: 2本目は下書きに戻し、上限を入れる。消すと書いた分が無駄になるので、
次の回は新しく書かずに、取っておいた下書きをその回の1本にする。

取っておいた印は原稿のフロントマター（held: over_cap）に付ける。お客様の社の品質の台帳は CI のキャッシュ（7日で消える）
にあり、台帳だけを印にすると、キャッシュが消えた後は下書きが戻らなくなる。原稿は非公開の置き場の git に残る。

  python scripts/article_cap.py --cap --site <社>       # 記事を書いた後: 1本を超えた分を下書きへ（ARTICLE_CAP=<移した数>）
  python scripts/article_cap.py --restore --site <社>   # 記事を書く前: 取っておいた下書きがあれば戻す（CAP_RESTORED=yes|no）

お客様の社の記事の slug はログに出さない（件数だけ）。
"""
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

ARTICLES = ROOT / "articles"
PER_RUN = 1
MARK = "held: over_cap"


def extras(slugs, written_at, keep=PER_RUN):
    """この回に書いた記事のうち、上限を超えた分（先に書いた keep 本を残す）"""
    return sorted(slugs, key=lambda s: (written_at(s), s))[keep:]


def marked(text):
    """上限を超えた印を付けた原稿（フロントマターの2行目に入れる）"""
    return re.sub(r"\A(﻿?---\s*\n)", lambda m: m.group(1) + MARK + "\n", text, count=1)


def unmarked(text, day):
    """印を外し、公開日を戻した日（その回の1本として数える日）にする"""
    t = re.sub(r"^" + re.escape(MARK) + r"\s*\n", "", text, count=1, flags=re.M)
    return re.sub(r"^(date:\s*[\"']?)\d{4}-\d{2}-\d{2}", lambda m: m.group(1) + day, t, count=1, flags=re.M)


def _head(text):
    m = re.match(r"\A﻿?---\s*\n(.*?)\n---", text, re.S)
    return m.group(1) if m else ""


def _site_of(text):
    import sites as S
    m = re.search(r"^category:\s*[\"']?([^\"'\n]+?)[\"']?\s*$", _head(text), re.M)
    return S.find_category_owner(m.group(1).strip()) if m else None


def _record(row):
    try:
        import quality_loop as QL
        QL.record(row)
    except Exception:  # noqa: BLE001  記録は控え。印は原稿にあるので、記録に失敗しても止めない
        pass


def cap(sid, root=None):
    import agent_guard as G
    arts = Path(root or ROOT) / "articles"
    new, _ = G.changes(root)
    mine = [s for s in new if (arts / f"{s}.md").is_file()
            and _site_of((arts / f"{s}.md").read_text(encoding="utf-8-sig")) == sid]
    moved = extras(mine, lambda s: (arts / f"{s}.md").stat().st_mtime)
    for s in moved:
        src = arts / f"{s}.md"
        (arts / "_held").mkdir(parents=True, exist_ok=True)
        (arts / "_held" / f"{s}.md").write_text(marked(src.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
        src.unlink()
        _record({"site": sid, "slug": s, "action": "over_cap", "state": "over_cap"})
    if moved:
        print(f"1回1本の上限を超えた {len(moved)}本を下書きへ移しました（次の回の1本にします）")
    print(f"ARTICLE_CAP={len(moved)}")
    return moved


def waiting(sid, root=None):
    """上限で取っておいたその社の下書き（古い順）"""
    held = Path(root or ROOT) / "articles" / "_held"
    out = []
    for p in sorted(held.glob("*.md"), key=lambda p: (p.stat().st_mtime, p.name)):
        t = p.read_text(encoding="utf-8-sig")
        if re.search(r"^" + re.escape(MARK) + r"\s*$", _head(t), re.M) and _site_of(t) == sid:
            out.append(p.stem)
    return out


def restore(sid, today=None, root=None):
    arts = Path(root or ROOT) / "articles"
    day = today or date.today().isoformat()
    for s in waiting(sid, root):
        dst = arts / f"{s}.md"
        if dst.exists():
            continue
        src = arts / "_held" / f"{s}.md"
        dst.write_text(unmarked(src.read_text(encoding="utf-8-sig"), day), encoding="utf-8", newline="\n")
        src.unlink()
        _record({"site": sid, "slug": s, "action": "restore_cap", "state": "restored"})
        print("前の回で上限を超えて取っておいた下書きを、この回の1本にします（新しくは書きません）")
        print("CAP_RESTORED=yes")
        return s
    print("CAP_RESTORED=no")
    return None


def main():
    a = sys.argv
    if "--site" not in a:
        raise SystemExit("--site <社> を付けてください")
    sid = a[a.index("--site") + 1]          # 社の id（記事を書く工程の SITE_ID）
    if "--cap" in a:
        cap(sid)
    elif "--restore" in a:
        restore(sid)
    else:
        raise SystemExit("--cap か --restore を付けてください")


if __name__ == "__main__":
    main()
