# -*- coding: utf-8 -*-
"""2026-12-13 お客様の社の1回の枠で AI が記事を2本書き、2本とも公開された（1日1本の設定でその日は3本）。
記事を書く工程は「増えたか」しか見ていなかった。運用者の決定（2026-12-14）: 2本目は下書きに戻し、上限を入れる。
守ること: 1回1本を超えた分は消さずに下書きへ移す／次の回は新しく書かずに、その下書きを1本にする／
取っておいた印は原稿に付ける（お客様の社の品質の台帳は CI のキャッシュで7日で消える）"""
import os
import sys
import tempfile
import time
from pathlib import Path

import yaml

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))

DOC = '---\ntitle: "t"\ndate: "2026-12-13"\ncategory: "{cat}"\n---\n本文\n'


def _workspace(cat, other):
    tmp = Path(tempfile.mkdtemp())
    (tmp / "articles").mkdir()
    for i, (s, c) in enumerate([("zz-a", cat), ("zz-b", cat), ("zz-o", other)]):
        p = tmp / "articles" / f"{s}.md"
        p.write_text(DOC.format(cat=c), encoding="utf-8")
        os.utime(p, (time.time() + i, time.time() + i))
    return tmp


def test_one_article_per_run_and_extras_become_next_runs_article():
    import agent_guard as G
    import article_cap as C
    import sites as S
    print("\n■ 1回の枠は1本まで: 超えた分は下書きへ・次の回の1本にする（2026-12-14）")
    at = {"b": 2, "a": 1, "c": 3}
    check("先に書いた1本を残し、後の分を下書きへ", C.extras(["c", "a", "b"], at.get), ["b", "c"])
    check("1本なら何も移さない", C.extras(["a"], at.get), [])
    check("印を外して戻した日を公開日にする（その日の1本に数える）",
          C.unmarked(C.marked(DOC.format(cat="x")), "2026-12-15"), DOC.format(cat="x").replace("2026-12-13", "2026-12-15"))

    sid = "corporate"
    cat = next(iter(S.load(sid)["categories"]))
    other = next(c for k in S.load_all() if k != sid for c in S.load(k).get("categories", {})
                 if S.find_category_owner(c) == k)
    tmp = _workspace(cat, other)
    saved = G.changes, C._record
    try:
        G.changes = lambda root=None: (["zz-a", "zz-b", "zz-o"], [])
        C._record = lambda row: None           # 本物の品質の台帳に書かない
        moved = C.cap(sid, tmp)
        check("その社の2本目だけを下書きへ（ほかの社の記事は数えない）",
              (moved, sorted(p.stem for p in (tmp / "articles").glob("*.md"))), (["zz-b"], ["zz-a", "zz-o"]))
        check("下書きに印が付く", C.MARK in (tmp / "articles" / "_held" / "zz-b.md").read_text(encoding="utf-8"), True)
        (tmp / "articles" / "_held" / "zz-s.md").write_text(DOC.format(cat=cat), encoding="utf-8")
        check("印の無い下書き（採点で届かずしまった分）は戻さない", C.waiting(sid, tmp), ["zz-b"])
        got = C.restore(sid, "2026-12-15", tmp)
        text = (tmp / "articles" / "zz-b.md").read_text(encoding="utf-8")
        check("次の回に戻す（印を外し、戻した日を公開日に）",
              (got, 'date: "2026-12-15"' in text, C.MARK in text), ("zz-b", True, False))
        check("戻すのは1回1本", C.restore(sid, "2026-12-16", tmp), None)
    finally:
        G.changes, C._record = saved

    steps = yaml.safe_load((ROOT / ".github/workflows/pipeline-multi.yml").read_text(encoding="utf-8"))["jobs"]
    run = next(s["run"] for j in steps.values() for s in j.get("steps", []) if s.get("name") == "記事生成（Phase 1〜7）")
    i_restore, i_loop = run.find("article_cap.py --restore"), run.find("for try in 1 2 3")
    i_cap, i_end = run.find("article_cap.py --cap"), run.rfind("done")
    check("書く前に取っておいた下書きを戻し、戻せたら書かない",
          (0 <= i_restore < i_loop, 'if [ "$restored" = "yes" ]' in run), (True, True))
    check("書いた後に1本を超えた分を下書きへ移す", i_end < i_cap, True)
