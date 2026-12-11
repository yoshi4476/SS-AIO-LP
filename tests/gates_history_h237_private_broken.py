# -*- coding: utf-8 -*-
"""2026-12-11 一時ファイルの消失で private/ の中身が消え、空の private/.git だけが残った。git は空の .git を置き場と見なさず
上へさかのぼるので、非公開の置き場のつもりの git が公開側の置き場で動いていた（push() は add -A と push を行う）。
守ること: private/.git が壊れていたら公開側で動かさない／取得が「ok」と言わない"""
import contextlib
import io
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from test_gates import check, ROOT

sys.path.insert(0, str(ROOT / "scripts"))


def test_broken_private_git_never_reaches_the_public_repo():
    import private_store as P
    print("\n■ private/.git が壊れていても、非公開の置き場の git を公開側で動かさない")
    with tempfile.TemporaryDirectory() as td:
        pub = Path(td) / "pub"
        priv = pub / "private"
        (priv / ".git").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(pub)], check=True)
        (pub / "x.txt").write_text("x", encoding="utf-8")
        buf = io.StringIO()
        with mock.patch.dict("os.environ", {"SS_PRIVATE_DIR": str(priv)}), contextlib.redirect_stdout(buf):
            top = P._git("rev-parse", "--show-toplevel").returncode
            P._git("add", "-A")
            ok = P.fetch()
        staged = subprocess.run(["git", "-C", str(pub), "diff", "--cached", "--name-only"], capture_output=True, text=True).stdout
        check("壊れた private/ の git は、公開側の置き場を見つけずに失敗する", top != 0, True)
        check("公開側に何も足さない", staged.strip(), "")
        check("取得は ok と言わない", (ok, "PRIVATE_DATA=denied" in buf.getvalue()), (False, True))
        subprocess.run(["git", "init", "-q", str(priv)], check=True)
        with mock.patch.dict("os.environ", {"SS_PRIVATE_DIR": str(priv)}):
            check("壊れていなければ今までどおり動く", P._git("rev-parse", "--show-toplevel").returncode, 0)
