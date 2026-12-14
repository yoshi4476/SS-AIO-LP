# -*- coding: utf-8 -*-
"""2026-12-14 手元の作業場所で、お客様の社の原稿93本が非公開の置き場の古い版のままだった（重ねて置くとき、手元に
同じファイルがあれば書きかけとみなして残すため）。手元の配り直しが古い写しを配って本番の5本を前の版へ戻し、
12/07 に統合した記事が原稿に戻っていた（置き場へ写し戻された）。
守ること: 手元の写しが置き場の過去の版なら今の版に置き換える／置き場に無い版（本当の書きかけ）は残す"""
import subprocess
import sys
import tempfile
from pathlib import Path

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def _git(d, *a):
    subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                   capture_output=True, check=True)


def test_overlay_replaces_stale_copies_but_keeps_local_edits():
    import private_store as PS
    print("\n■ 重ねて置くとき、手元の古い写しは置き場の今の版にする・書きかけは残す（2026-12-14）")
    with tempfile.TemporaryDirectory() as td:
        b, w = Path(td) / "priv", Path(td) / "work"
        (b / "articles").mkdir(parents=True)
        (w / "articles").mkdir(parents=True)
        _git(b, "init", "-q")
        f = b / "articles" / "zz-a.md"
        f.write_bytes(b"v1\n")
        _git(b, "add", "-A")
        _git(b, "commit", "-qm", "v1")
        f.write_bytes(b"v2\n")
        _git(b, "commit", "-qam", "v2")
        g = b / "articles" / "zz-b.md"
        g.write_bytes(b"x1\n")
        _git(b, "add", "-A")
        _git(b, "commit", "-qm", "x1")
        (w / "articles" / "zz-a.md").write_bytes(b"v1\n")        # 置き場の過去の版（古い写し）
        (w / "articles" / "zz-b.md").write_bytes(b"x1 local\n")  # 置き場に無い版（書きかけ）
        pairs = [(f, w / "articles" / "zz-a.md"), (g, w / "articles" / "zz-b.md")]
        got = PS._stale_copies(b, pairs)
        check("過去の版と同じ写しだけを古い写しとみなす", [dst.name for _, dst in got], ["zz-a.md"])
        check("git の blob の id と同じ計算", PS._blob_id(b"v2\n"),
              subprocess.run(["git", "hash-object", str(f)], capture_output=True, text=True).stdout.strip())
    src = (ROOT / "scripts" / "private_store.py").read_text(encoding="utf-8")
    check("重ねて置く手順（overlay_in）が古い写しを置き換える", "for p, dst in _stale_copies(b, differ):" in src, True)
