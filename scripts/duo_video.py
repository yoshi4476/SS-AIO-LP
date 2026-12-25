# -*- coding: utf-8 -*-
"""記事を、キャラクター2人（ナナ＝解説・聞き手＝その業種の経営者）の掛け合い動画にする。

**なぜこの形か**: 記事の文をそのまま読むスライド動画は、声も構成も機械的に聞こえる。
話し言葉の掛け合いにし、ボードは字幕の繰り返しではなく要点・数字・比較を出し分ける。
（基準は 2026-09 のサンプル v3。これ以降の記事動画はこの形で作る）

**事実は記事の本文だけ**: 台本は claude に書かせるが、通してよいかは機械が決める。
記事に無い数字が1つでもあれば捨てて書き直させる（最大3回）。通らなければ作らない
（呼び出し側がスライド形式に落とす）。読み違いは video_make.say → yomi_guard が聞き直して直す。

    python scripts/duo_video.py --script <slug>          # 台本だけ作る（data/duo_scripts/<slug>.json）
    python scripts/duo_video.py --make <slug> [--out x.mp4]
    python scripts/duo_video.py --selftest
"""
import argparse
import json
import math
import random
import re
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
SCRIPTS = ROOT / "data" / "duo_scripts"
CHARS = ROOT / "assets" / "characters"
# 並べ方は1920x1080の座標で書き、書き出しは2560x1440（1440p）。YouTube は1440p以上で上げると
# 高画質の方式で処理する。1080pで上げると強く圧縮され、文字とキャラクターがぼやけた
W, H, FPS = 1920, 1080, 24
OW, OH = 2560, 1440
KS = OW / W
NAVY, INK, GOLD, OLIVE = (27, 42, 74), (20, 26, 38), (201, 160, 72), (86, 102, 64)
RED, GREEN, MUTED = (196, 64, 60), (46, 125, 90), (100, 110, 130)
VOICE = {"N": ("ja-JP-NanamiNeural", "+5%", "-1Hz"), "K": ("ja-JP-KeitaNeural", "+7%", "+0Hz")}
COLOR = {"N": NAVY, "K": OLIVE}
# サイトごとの名乗り。経理・補助金の記事の動画まで「AI集客ラボ」と名乗り、
# 締めで「AI集客ラボで検索」と別サイトへ送っていた（2026-10-03）
BRANDS = {
    "ai-lab": {"name": "AI集客ラボ", "search": "AI集客ラボ", "url": "ai.7senses.co.jp"},
    "corporate": {"name": "セブンセンシズ", "search": "セブンセンシズ", "url": "corp.7senses.co.jp"},
    "subsidy": {"name": "セブンセンシズ", "search": "セブンセンシズ 補助金", "url": "lp.7senses.co.jp"},
}


# お客様の社の設定の name はサイトの名前（「〇〇の記事」「〇〇のコラム」）。そのまま名乗らせると
# 「〇〇の記事のナナです」になった（2026-12-26）。名乗りと右上の表示は末尾を外した社名にする
SITE_SUFFIX = re.compile(r"[\s　]*(?:の)?[\s　]*(?:記事|コラム|ブログ|メディア|マガジン|コーポレートサイト|公式サイト|オウンドメディア)$")


def spoken(name):
    return SITE_SUFFIX.sub("", name or "").strip() or (name or "")


def brand(art):
    import sites as S
    sid = S.find_category_owner(art.get("category", "")) or "ai-lab"
    if sid in BRANDS:
        return BRANDS[sid]
    # 受託のクライアントは、その社の名前とサイトで名乗る（当社の名前を出さない）
    cfg = S.load(sid)
    site = cfg.get("name") or sid
    name = cfg.get("brand") or spoken(site)
    return {"name": name, "search": name, "url": cfg.get("domain", ""), "site": site}


def brand_ng(sc, art):
    """ほかのサイトの名前で名乗っていないか・サイトの名前（〇〇の記事）のまま名乗っていないか"""
    br = brand(art)
    b = br["name"]
    said = "".join(l.get("text", "") for l in sc.get("lines") or [])
    if art.get("research"):
        # 調査は「セブンセンシズ株式会社（AI集客ラボ）の調査」と出どころを言わせる（言及の元になる社名）
        import research_promo as RP
        said = said.replace(RP.COMPANY, "").replace("セブンセンシズ株式会社", "")
    ng = [f"このサイトの名前は「{b}」。「{o}」と言っている" for o in {x["name"] for x in BRANDS.values()} if o != b and o in said]
    site = br.get("site", b)
    if site != b and site in said:
        ng.append(f"「{site}」のまま名乗っている。「{b}のナナです」のように社名で言う")
    return ng


# 記事に無いことを、そのまま口に出すセリフ（「〜の測定値は記事にありません」）。見る人には意味が無く、
# 材料が足りないことを言い訳しているように聞こえる（2026-12-26 の見本で通っていた）。話題にしないで書き直させる
META_NG = re.compile(r"(?:記事|調査)(?:の中)?(?:に|には|では|で)は?[^。！？!?]{0,6}?"
                     r"(?:ありません|ないです|無いです|ない[。！]|無い[。！]|書かれていません|書いていません|載っていません|"
                     r"触れていません|出ていません|見当たりません|分かりません|わかりません)")


BOARD_TYPES = {"cover", "chapter", "points", "number", "compare", "quote", "vs", "step", "end"}

PROMPT = """あなたはYouTubeの解説動画の構成作家です。下の記事だけを材料に、2人の掛け合いの台本をJSONで書いてください。

登場人物:
- N（ナナ）: {brand}の解説役。丁寧語で、要点を短く言い切る。名乗るときは「{brand}のナナです」。
- K（聞き手）: この記事の読者と同じ立場の経営者。自分の会社の事情として素朴に聞き、驚き、納得する。

守ること:
1. 事実・数字・固有名詞は記事に書いてあるものだけ。記事に無い数字は1つも使わない（例え話の数字も不可）。記事に無いことは話題にしない（「記事にはありません」「書かれていません」とも言わない）。
2. 記事の文をそのまま読まない。人が話す言葉に言い換える。見出しを読み上げない。
3. 1セリフは70字以内。Nは1セリフ2文まで。Kの相づちは毎回違う言い方にする。
4. 構成: 導入(4〜6セリフ) → 記事の主な見出しごとに章(5〜8章。各章は Kの問い → Nの説明2〜4 → Kの反応) → 今日できる一歩 → 締め。合計36〜56セリフ。
5. 当社の見立て・意見は「私たちの見立てでは」のように意見と分かる言い方にする。
6. 最後のNのセリフは「詳しくは記事にまとめています。概要欄からどうぞ。」
7. 冒頭のつかみ（最初の3セリフ・約15秒）: 最初のセリフは K の悩みか問いで、題で約束したことをそのまま確かめる。最初の3セリフのうちに、答えを知りたくなる問いを開き、最後まで見ると何が分かるかを N が1文で言う。挨拶（こんにちは・はじめまして・どうも）と前置きは入れない。名乗りは2セリフ目以降に短く。チャンネル登録・高評価のお願いはどこにも入れない（お願いは最後の記事への案内の1つだけ）。

ボード（画面中央の板）: 各セリフに "board" を付けられる。付けたセリフから表示が切り替わる（付けなければ前のまま）。
- {{"type":"cover","kicker":"業種など短く","title":"動画の題（20字以内）"}}  … 最初のセリフに必ず付ける
- {{"type":"chapter","no":1,"head":"章の題（24字以内）"}}               … 各章の最初のセリフに付ける
- {{"type":"points","head":"見出し","items":["18字以内",...最大4],"foot":"任意"}}
- {{"type":"number","head":"見出し","value":"記事にある数字","label":"何の数字か","note":"出典や条件"}}
- {{"type":"compare","head":"見出し","rows":[["ラベル",数値],["ラベル",数値]],"unit":"%","note":"出典"}}
- {{"type":"quote","head":"見出し","text":"大きく見せる一言","sub":"補足"}}
- {{"type":"vs","head":"見出し","ng":["..."],"ok":["..."]}}
- {{"type":"step","head":"今日できる一歩","lines":["1〜3行"]}}  … 締めの前に付ける
- {{"type":"end"}}  … 最後のセリフに付ける
ボードの文字も記事にあることだけ。数字を出すなら number か compare を使う。

出力はJSONだけ（説明文やコードブロックの印を付けない）:
{{"listener_role":"聞き手の肩書き（例: 工務店 経営。8字以内）","lines":[{{"who":"K","text":"...","board":{{...}}}},{{"who":"N","text":"..."}}]}}

--- 記事 ---
{article}
"""

# 調査ページ（research_promo）が元のとき。決まりは記事と同じで、材料の呼び名と章の数だけ変える
RESEARCH_PROMPT = (PROMPT.replace("下の記事だけを材料に", "下の調査だけを材料に")
                   .replace("この記事の読者と同じ立場の経営者", "この業種の経営者")
                   .replace("記事に書いてあるもの", "調査に書いてあるもの")
                   .replace("記事に無い数字", "調査に無い数字")
                   .replace("記事に無いことは話題にしない（「記事にはありません」", "調査に無いことは話題にしない（「調査にはありません」")
                   .replace("記事の文をそのまま", "調査の文をそのまま")
                   .replace("記事の主な見出しごとに章(5〜8章", "調査の要点ごとに章(3〜5章")
                   .replace("合計36〜56セリフ", "合計32〜48セリフ")
                   .replace("詳しくは記事にまとめています", "詳しくは調査ページにまとめています")
                   .replace("記事にある数字", "調査にある数字")
                   .replace("ボードの文字も記事にある", "ボードの文字も調査にある")
                   .replace("--- 記事 ---", "--- 調査 ---")
                   .replace("出力はJSONだけ", "調査について守ること:\n"
                            "- 冒頭で「セブンセンシズ株式会社（AI集客ラボ）の調査」と出どころを言う。調査日・質問数・使ったAIは調査に書いてあるとおりに言う。\n"
                            "- 結果の向きは業種ごとに違う。「業種を問わず」「ポータルが中心」のような一律の言い方をしない。"
                            "この業種の数字から言えることだけを言う（どちらが多いと言えない業種では、多いと言わない）。\n"
                            "- URLは読み上げない。\n\n出力はJSONだけ"))


# ---------- 記事 ----------
def article(slug):
    p = ROOT / "articles" / f"{slug}.md"
    if slug.startswith("research-") and not p.is_file():
        import research_promo as RP
        src = RP.source(slug[len("research-"):])
        if not src:
            raise FileNotFoundError(f"{slug}: 出せる調査がありません（集計が無いか、ChatGPT の回答がそろっていない）")
        return src
    t = p.read_text(encoding="utf-8-sig")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", t, re.S)
    fm, body = m.group(1), m.group(2)

    def g(k):
        x = re.search(rf"^{k}:\s*(.+)$", fm, re.M)
        return x.group(1).strip().strip('"') if x else ""
    faq = re.findall(r"-\s*q:\s*(.+)\n\s*a:\s*(.+)", fm)
    b = re.sub(r"<figure>.*?</figure>", "", body, flags=re.S)
    b = re.sub(r"<[^>]+>", "", b)
    b = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", b)
    b = b.replace("**", "").replace("==", "")
    b = re.sub(r"\n{3,}", "\n\n", b)
    text = f"# {g('title')}\n{g('description')}\n\n{b}\n\n## FAQ\n" + "\n".join(f"Q: {q}\nA: {a}" for q, a in faq)
    return {"slug": slug, "title": g("title"), "category": g("category"), "text": text}


_KD = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_KU = {"十": 10, "百": 100, "千": 1000}
# 漢数字を数として読むのは、数え方の語が続くときだけ（「一緒」「一度」「十分」「一部」を数に読まない）。
# 「一」1字は「一人で」「一つずつ」のような言い回しが多いので、割合・金額・社数の語に限る
_COUNTER = r"(?:割|成|万|億|兆|円|倍|社|件|人|名|店|回|年|か月|ヶ月|カ月|ヵ月|月|日|時間|分|秒|歳|個|つ|点|位|本|枚|種類|項目|週|段階|ステップ|%|パーセント|坪|等級)"
_KANJI_NUM = re.compile(rf"([〇零一二三四五六七八九十百千]+)(?={_COUNTER})")


def _kanji_value(k):
    """漢数字の並びを数にする（四百五十 → 450・二〇二六 → 2026・十五 → 15）"""
    if not any(c in _KU for c in k):
        return int("".join(str(_KD[c]) for c in k))
    total, cur = 0, 0
    for c in k:
        if c in _KD:
            cur = _KD[c]
        else:
            total += (cur or 1) * _KU[c]
            cur = 0
    return total + cur


def _kanji_to_digits(s):
    def rep(m):
        k = m.group(1)
        if k == "一" and not re.match(r"(?:割|成|万|億|兆|円|倍|社|件)", s[m.end():]):
            return k
        if k == "十" and s[m.end():m.end() + 1] == "分":       # 「十分に」は数ではない
            return k
        return str(_kanji_value(k))
    return _KANJI_NUM.sub(rep, s)


def _nums(s):
    """数字の一覧。漢数字（三割・四百五十万円・五十社）も数字にそろえてから拾う。
    算用数字だけを拾っていたため、記事に無い「三割」「五十社」を台本に書かせても通っていた（2026-10-20）"""
    return re.findall(r"\d+(?:\.\d+)?", _kanji_to_digits(s).replace(",", ""))


# 見る人は最初の15秒で離れる。2026-11-14 の時点の台本22本のうち、最初の3セリフに挨拶が2本・N から始まるものが3本
# （重なりを除いて4本）。「今日は〜を話します」は本題の宣言なので止めない
# （考え方の元: Jakeschincariol/youtube-agent-skill の yt-script・MIT。冒頭は約束の確認・問い・見返りの3つだけ）
GREETING = re.compile(r"こんにちは|こんばんは|おはようございます|はじめまして|どうも[、。！!\s]")
ASK_FOR_SUB = re.compile(r"チャンネル登録|高評価")


def hook_ng(lines):
    """冒頭のつかみの検査。最初の3セリフに挨拶を入れない・K の悩みか問いで始める・登録のお願いを入れない"""
    ng = []
    if lines and lines[0].get("who") != "K":
        ng.append("冒頭の最初のセリフは K の悩みか問いにする")
    if any(GREETING.search(ln.get("text", "")) for ln in lines[:3]):
        ng.append("冒頭の3セリフに挨拶を入れない（すぐ本題の問いと、何が分かるかを言う）")
    if any(ASK_FOR_SUB.search(ln.get("text", "")) for ln in lines):
        ng.append("チャンネル登録・高評価のお願いを入れない（お願いは最後の記事への案内だけ）")
    return ng


def validate(sc, art):
    """通してよい台本か。問題の一覧を返す（空なら合格）"""
    ng = []
    have = set(_nums(art["text"]))
    lines = sc.get("lines") or []
    if not 30 <= len(lines) <= 64:
        ng.append(f"セリフ数が {len(lines)}（36〜56にする）")
    role = sc.get("listener_role", "")
    if not role or len(role) > 10:
        ng.append("listener_role が無いか長すぎる")
    for i, ln in enumerate(lines):
        who, text, bd = ln.get("who"), ln.get("text", ""), ln.get("board")
        if who not in ("N", "K"):
            ng.append(f"{i}: who が N/K でない")
        if not text or len(text) > 90:
            ng.append(f"{i}: セリフが空か長すぎる（{len(text)}字）")
        if META_NG.search(text):
            ng.append(f"{i}: 記事に無いことを口に出している（「記事にありません」と言わず、書いてあることだけを話す）")
        shown = {k: v for k, v in (bd or {}).items() if k not in ("no", "show")}
        for n in _nums(text + json.dumps(shown, ensure_ascii=False)):
            if n not in have:
                ng.append(f"{i}: 記事に無い数字「{n}」")
        if bd and not bd.keys() <= {"show"}:   # show だけの指定は、前の表示の続き（棒を1本ずつ出す）
            if bd.get("type") not in BOARD_TYPES:
                ng.append(f"{i}: board.type が不正（{bd.get('type')}）")
            if bd.get("type") == "compare":
                try:
                    [float(v) for _, v in bd["rows"]]
                except Exception:
                    ng.append(f"{i}: compare.rows の形が不正")
    if lines and (lines[0].get("board") or {}).get("type") != "cover":
        ng.append("最初のセリフに cover が無い")
    ng += hook_ng(lines)
    if lines and (lines[-1].get("board") or {}).get("type") != "end":
        ng.append("最後のセリフに end が無い")
    if art.get("research"):
        import research_promo as RP
        said = "\n".join(ln.get("text", "") + json.dumps(ln.get("board") or {}, ensure_ascii=False) for ln in lines)
        ng += RP.uniform_ng(said, art["hl"])
    return ng + brand_ng(sc, art)


def write_script(slug, tries=3):
    """claude に台本を書かせ、検査に通ったものだけ保存する。通らなければ None"""
    import auto_rewrite as AR
    art = article(slug)
    fb = ""
    for k in range(tries):
        prompt = (RESEARCH_PROMPT if art.get("research") else PROMPT).format(
            article=art["text"][:14000], brand=brand(art)["name"]) + fb
        r = AR.sh([AR.claude_bin(), "-p", "--max-turns", "1", *AR.model_args()], timeout=900, stdin_text=prompt)
        raw = (r.stdout or "").strip()
        m = re.search(r"\{.*\}", raw, re.S)
        try:
            sc = json.loads(m.group(0)) if m else None
        except ValueError:
            sc = None
        if not sc:
            fb = "\n\n前回はJSONとして読めませんでした。JSONだけを出してください。"
            continue
        ng = validate(sc, art)
        if not ng:
            SCRIPTS.mkdir(parents=True, exist_ok=True)
            sc["slug"], sc["title"] = slug, art["title"]
            if art.get("research"):
                sc["kind"] = "research"
            (SCRIPTS / f"{slug}.json").write_text(json.dumps(sc, ensure_ascii=False, indent=1), encoding="utf-8")
            sc["brand"] = brand(art)
            return sc
        print(f"   台本 {k + 1}回目 不合格: {' / '.join(ng[:4])}")
        fb = "\n\n前回の台本は次の理由で不合格でした。直して全体を出し直してください:\n- " + "\n- ".join(ng[:12])
    return None


# ---------- 絵 ----------
def _sprites():
    from PIL import Image, ImageEnhance
    sp, dim = {}, {}
    for k, name in (("N", "nana"), ("K", "kenta")):
        sp[k] = {}
        for e in ("open", "half", "closed"):
            for m in ("m0", "m1", "m2", "m3"):
                im = Image.open(CHARS / f"{name}_{e}_{m}.png").convert("RGBA")
                sp[k][(e, m)] = im
                d = ImageEnhance.Brightness(im).enhance(0.9)
                d.putalpha(im.getchannel("A"))
                dim[(k, e, m)] = d
    return sp, dim


def _backdrop():
    import numpy as np
    from PIL import Image, ImageDraw
    yy, xx = np.mgrid[0:H, 0:W]
    r = np.sqrt(((xx - W / 2) / W) ** 2 + ((yy - H * 0.35) / H) ** 2)
    t = np.clip(r * 1.4, 0, 1)[..., None]
    a = np.array([240, 243, 249], np.float32) * (1 - t) + np.array([214, 222, 236], np.float32) * t
    im = Image.fromarray(a.astype("uint8"))
    d = ImageDraw.Draw(im)
    for x in range(-H, W, 64):
        d.line([(x, 0), (x + H, H)], fill=(228, 233, 242), width=2)
    return im


class Board:
    def __init__(self, title, br=None, kind=""):
        import video_make as VM
        self.VM, self.title, self.br = VM, title, br or BRANDS["ai-lab"]
        self.src = "調査" if kind == "research" else "記事"
        self.base = _backdrop()
        self.cache = {}

    def get(self, st):
        k = json.dumps(st, ensure_ascii=False, sort_keys=True)
        if k not in self.cache:
            # ボードは1080で描き、状態ごとに1回だけ高画質で1440へ拡大してためる（毎コマは拡大しない）
            from PIL import Image
            self.cache[k] = self.draw(st).resize((OW, OH), Image.LANCZOS)
        return self.cache[k], k

    def _card(self, im, box):
        from PIL import Image, ImageDraw, ImageFilter
        x0, y0, x1, y1 = box
        sh = Image.new("L", (W, H), 0)
        ImageDraw.Draw(sh).rounded_rectangle([x0 + 6, y0 + 14, x1 + 6, y1 + 14], 28, fill=70)
        im.paste((20, 30, 60), (0, 0), sh.filter(ImageFilter.GaussianBlur(16)))
        ImageDraw.Draw(im).rounded_rectangle(box, 28, fill=(255, 255, 255))

    def draw(self, st):
        from PIL import ImageDraw
        VM, FB, FR = self.VM, self.VM.font, self.VM.font_regular
        im = self.base.copy()
        d = ImageDraw.Draw(im)
        d.text((W - 40, 36), self.br["name"], font=FB(26), fill=NAVY, anchor="rm")
        t = st.get("type", "cover")
        X0, X1, Y0, Y1 = 470, 1450, 60, 700

        def center_lines(txt, y, base, mn, color, width=860, gap=84, maxl=3):
            # 1行に収まるならそのまま。2行にするときは真ん中に近い助詞・読点の後で切る
            # （幅で機械的に切ると「5つの準／備」のように語の途中で割れる）
            one = VM.fit(d, txt, width, base, max(mn, int(base * 0.75)))
            if d.textlength(txt, font=one) <= width or maxl == 1:
                ls, f = [txt], (one if maxl > 1 else VM.fit(d, txt, width, base, mn))
            else:
                cands = [i + 1 for i, c in enumerate(txt[:-1]) if c in "のにてがをはと、・："]
                ls = None
                for size in range(base, mn - 1, -2):   # 助詞の後で切れる大きさまで下げる
                    f = VM.font(size)
                    cut = [i for i in cands if d.textlength(txt[:i], font=f) <= width
                           and d.textlength(txt[i:], font=f) <= width]
                    if cut:
                        i = min(cut, key=lambda i: abs(i - len(txt) / 2))
                        ls = [txt[:i], txt[i:]]
                        break
                if not ls:
                    f = VM.fit(d, txt, width * 2, base, mn)
                    ls = VM.wrap(d, txt, f, width)[:maxl]
            for i, ln in enumerate(ls):
                d.text((960, y + i * gap - (len(ls) - 1) * gap / 2), ln, font=f, fill=color, anchor="mm")

        if t in ("cover", "end", "step"):
            self._card(im, (X0, Y0 + 40, X1, Y1 - 60))
            d = ImageDraw.Draw(im)
            if t == "cover":
                d.text((960, 190), st.get("kicker", "")[:20], font=FB(42), fill=GOLD, anchor="mm")
                center_lines(st.get("title") or self.title.split("｜")[0], 350, 76, 44, NAVY, gap=100, maxl=2)
                d.line([(760, 480), (1160, 480)], fill=GOLD, width=4)
                d.text((960, 540), f"{self.src}をもとに、2人で要点を話します", font=FR(30), fill=MUTED, anchor="mm")
            elif t == "step":
                d.text((960, 200), st.get("head", "今日できる一歩"), font=FB(40), fill=GOLD, anchor="mm")
                for i, ln in enumerate((st.get("lines") or [])[:3]):
                    d.text((960, 300 + i * 84), ln, font=VM.fit(d, ln, 860, 52, 30), fill=NAVY, anchor="mm")
            else:
                d.text((960, 230), "続きは調査ページで" if self.src == "調査" else "続きは記事で", font=FB(72), fill=NAVY, anchor="mm")
                center_lines(self.title.split("｜")[0], 330, 40, 28, INK, maxl=1)
                d.rounded_rectangle([700, 420, 1220, 500], 40, fill=GOLD)
                d.text((960, 460), "概要欄のリンクから", font=FB(34), fill=(255, 255, 255), anchor="mm")
            return im
        if t == "chapter":
            self._card(im, (X0, 200, X1, 560))
            d = ImageDraw.Draw(im)
            d.text((960, 280), f"CHAPTER {st.get('no', '')}", font=FB(34), fill=GOLD, anchor="mm")
            center_lines(st.get("head", ""), 400, 60, 36, NAVY, gap=76, maxl=2)
            return im
        self._card(im, (X0, Y0, X1, Y1))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([X0, Y0, X1, Y0 + 110], 28, fill=NAVY)
        d.rectangle([X0, Y0 + 70, X1, Y0 + 110], fill=NAVY)
        head = st.get("head", "")
        d.text((X0 + 44, Y0 + 55), head, font=VM.fit(d, head, 900, 44, 26), fill=(255, 255, 255), anchor="lm")
        if t == "points":
            items = (st.get("items") or [])[:4]
            gap = min(118, 420 // max(1, len(items)))
            for i, it in enumerate(items):
                y = Y0 + 170 + i * gap
                d.ellipse([X0 + 50, y - 22, X0 + 94, y + 22], fill=GOLD)
                d.text((X0 + 72, y), str(i + 1), font=FB(26), fill=(255, 255, 255), anchor="mm")
                d.text((X0 + 120, y), it, font=VM.fit(d, it, 800, 44, 26), fill=INK, anchor="lm")
            if st.get("foot"):
                d.text((960, Y1 - 50), st["foot"], font=VM.fit(d, st["foot"], 880, 30, 22), fill=MUTED, anchor="mm")
        elif t == "number":
            v = str(st.get("value", ""))
            d.text((960, 330), v, font=VM.fit(d, v, 880, 150, 60), fill=NAVY, anchor="mm")
            d.line([(760, 440), (1160, 440)], fill=GOLD, width=4)
            lab = st.get("label", "")
            d.text((960, 500), lab, font=VM.fit(d, lab, 880, 38, 24), fill=INK, anchor="mm")
            d.text((960, Y1 - 44), st.get("note", ""), font=VM.fit(d, st.get("note", ""), 900, 24, 18), fill=MUTED, anchor="mm")
        elif t == "compare":
            rows = [(str(a), float(b)) for a, b in (st.get("rows") or [])[:3]]
            mx = max([v for _, v in rows] + [1e-9])
            unit = st.get("unit", "")
            for i, (lab, v) in enumerate(rows[:st.get("show", len(rows))]):
                y = Y0 + 220 + i * (170 if len(rows) <= 2 else 130)
                d.text((X0 + 50, y - 50), lab, font=VM.fit(d, lab, 700, 34, 24), fill=INK, anchor="lm")
                w = 620 * v / mx
                d.rounded_rectangle([X0 + 50, y - 20, X0 + 50 + max(w, 12), y + 40], 12,
                                    fill=GOLD if i == len(rows) - 1 else (150, 165, 190))
                d.text((X0 + 70 + max(w, 12), y + 10), f"{v:g}{unit}", font=FB(58), fill=NAVY, anchor="lm")
            d.text((960, Y1 - 44), st.get("note", ""), font=VM.fit(d, st.get("note", ""), 900, 24, 18), fill=MUTED, anchor="mm")
        elif t == "quote":
            tx = st.get("text", "")
            d.text((960, 340), "「" + tx + "」", font=VM.fit(d, "「" + tx + "」", 880, 64, 32), fill=NAVY, anchor="mm")
            d.text((960, 470), st.get("sub", ""), font=VM.fit(d, st.get("sub", ""), 880, 34, 22), fill=MUTED, anchor="mm")
        elif t == "vs":
            for j, (lab, items, c) in enumerate((("NG", st.get("ng") or [], RED), ("OK", st.get("ok") or [], GREEN))):
                x = X0 + 40 + j * 470
                d.rounded_rectangle([x, Y0 + 140, x + 430, Y1 - 40], 20, outline=c, width=4)
                d.rounded_rectangle([x + 150, Y0 + 120, x + 280, Y0 + 170], 25, fill=c)
                d.text((x + 215, Y0 + 145), lab, font=FB(32), fill=(255, 255, 255), anchor="mm")
                for i, it in enumerate(items[:3]):
                    d.text((x + 30, Y0 + 230 + i * 110), it, font=VM.fit(d, it, 380, 36, 20), fill=INK, anchor="lm")
        return im


def _subtitle(VM, who, name, role, text, pop):
    """字幕は書き出しの大きさ（1440p）で直接描く。いちばん読まれる文字なので拡大でぼかさない"""
    from PIL import Image, ImageDraw
    k = lambda v: round(v * KS)
    lay = Image.new("RGBA", (OW, OH), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    c = COLOR[who]
    d.rounded_rectangle([k(330), k(830), k(1590), k(1040)], k(24), fill=(255, 255, 255, 242), outline=c + (255,), width=k(5))
    fn, fr = VM.font(k(32)), VM.font(k(22))
    tw = d.textlength(name, font=fn) + d.textlength(role, font=fr) + k(70)
    tx = k(360) if who == "N" else k(1560) - tw
    ty = k(798) + int(k(12) * (1 - pop))
    d.rounded_rectangle([tx, ty, tx + tw, ty + k(56)], k(16), fill=c + (255,))
    d.text((tx + k(22), ty + k(28)), name, font=fn, fill=(255, 255, 255), anchor="lm")
    d.text((tx + k(34) + d.textlength(name, font=fn), ty + k(30)), role, font=fr, fill=(230, 222, 190), anchor="lm")
    f = VM.font(k(48))
    ls = balanced_lines(d, text, f, k(1180))
    y0 = k(935) - (len(ls) - 1) * k(34)
    for i, ln in enumerate(ls):
        d.text((k(960), y0 + i * k(68)), ln, font=f, fill=INK, anchor="mm")
    return lay


_TAGGER = None


def _breaks(text):
    """切ってよい位置と、その切れ目の悪さ。語の切れ目は形態素で取る
    （文字の種類で推すと「整えや／すい」のように語の途中で切れた）"""
    global _TAGGER
    try:
        if _TAGGER is None:
            import fugashi
            _TAGGER = fugashi.Tagger()
        toks = [(w.surface, w.feature.pos1) for w in _TAGGER(text)]
    except Exception:
        return [(i + 1, 0) for i, c in enumerate(text[:-1]) if c in "、。！？"]
    out, pos = [], 0
    for (s, p), (_, q) in zip(toks, toks[1:]):
        pos += len(s)
        # 後ろに付く語（助詞・助動詞・接尾辞・記号）の前では切らない
        if q in ("助詞", "助動詞", "接尾辞", "補助記号") or p == "接頭辞":
            continue
        out.append((pos, 0 if p == "補助記号" else 0.1 if p == "助詞" else 0.35))
    return out


def balanced_lines(d, text, f, width, maxl=2):
    """字幕を2行に分けるとき、2行の幅がなるべく等しくなる語の切れ目で切る。
    入るところまで詰めて折ると「計算は手作業で／す。」のように1〜2文字だけ落ちた（2026-10-03）"""
    if d.textlength(text, font=f) <= width:
        return [text]
    best = None
    for i, pen in _breaks(text):
        a, b = text[:i], text[i:]
        if b[0] in "」』）、。！？ー" or a[-1] in "「『（":
            continue
        wa, wb = d.textlength(a, font=f), d.textlength(b, font=f)
        if max(wa, wb) > width:
            continue
        score = abs(wa - wb) / width + pen
        if best is None or score < best[0]:
            best = (score, [a, b])
    if best:
        return best[1]
    import video_make as VM
    return VM.wrap(d, text, f, width)[:maxl]


def chunks(text, limit=44):
    """字幕は短く区切る。かぎ括弧の中では区切らない"""
    sents, buf = [], ""
    for piece in re.split(r"(?<=[。！？])", text):
        buf += piece
        if buf.count("「") > buf.count("」"):
            continue
        sents.append(buf)
        buf = ""
    if buf:
        sents.append(buf)
    out = []
    for s in (x.strip() for x in sents):
        if not s:
            continue
        if len(s) <= limit:
            out.append(s)
            continue
        cur = ""
        for p in re.split(r"(?<=、)", s):
            if cur and len(cur) + len(p) > limit and cur.count("「") == cur.count("」"):
                out.append(cur)
                cur = p
            else:
                cur += p
        if cur:
            out.append(cur)
    return out or [text]


# ---------- 音 ----------
def _read_wav(p):
    import numpy as np
    with wave.open(str(p)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768


def _write_wav(p, a, sr):
    import numpy as np
    with wave.open(str(p), "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())


def _bgm(total, chapter_times, path):
    """自作の和音とアルペジオ（権利の問題が無い）＋章替えのチャイム"""
    import numpy as np
    MSR = 44100
    n = int(total * MSR) + MSR
    tt = np.arange(n) / MSR
    bgm = np.zeros(n, np.float32)
    note = lambda m: 440 * 2 ** ((m - 69) / 12)
    prog = [[48, 55, 64, 67], [45, 52, 60, 64], [41, 48, 57, 60], [43, 50, 59, 62]]
    bar = 3.2
    for k in range(int(total / bar) + 2):
        ch, s0 = prog[k % 4], int(k * bar * MSR)
        if s0 >= n:
            break
        L = int(bar * 1.15 * MSR)
        seg = np.arange(L) / MSR
        env = np.minimum(1, seg / 0.8) * np.minimum(1, (bar * 1.15 - seg) / 0.8)
        pad = sum(np.sin(2 * np.pi * note(m) * seg) + 0.5 * np.sin(2 * np.pi * note(m) * 1.003 * seg) for m in ch)
        e = min(n, s0 + L)
        bgm[s0:e] += (0.05 * env * pad)[:e - s0]
        for j in range(8):
            s1 = s0 + int(j * bar / 8 * MSR)
            if s1 >= n:
                break
            m = ch[[0, 2, 3, 2, 1, 2, 3, 2][j]] + 12
            L2 = int(1.2 * MSR)
            seg2 = np.arange(L2) / MSR
            tone = (np.sin(2 * np.pi * note(m) * seg2) + 0.3 * np.sin(4 * np.pi * note(m) * seg2)) * np.exp(-seg2 * 3.2)
            e2 = min(n, s1 + L2)
            bgm[s1:e2] += (0.045 * tone)[:e2 - s1]
    for _ in range(2):
        bgm = np.convolve(bgm, np.ones(6) / 6, mode="same")
    for t0 in chapter_times:
        s0 = int((t0 - 0.55) * MSR)
        for m, dt in ((79, 0), (84, 0.12)):
            a0 = s0 + int(dt * MSR)
            if a0 < 0 or a0 >= n:
                continue
            L = min(int(1.6 * MSR), n - a0)
            seg = np.arange(L) / MSR
            tone = (np.sin(2 * np.pi * note(m) * seg) + 0.4 * np.sin(2 * np.pi * note(m) * 2.76 * seg) * np.exp(-seg * 6)) * np.exp(-seg * 2.5)
            bgm[a0:a0 + L] += 0.16 * tone
    fade = np.minimum(1, tt / 2) * np.minimum(1, np.maximum(0, (total + 0.5 - tt)) / 2.5)
    _write_wav(path, (bgm * fade).astype(np.float32), MSR)


def voices(VM, lines, td, sr, tag):
    """全セリフの声（読み違いは yomi_guard が聞き直して直す）。声は同時に作り、聞き直しは台本の順に行う（VM.say_many）"""
    import numpy as np
    t0 = time.perf_counter()
    VM.SPENT.clear()
    mp3s = [td / f"v{i:03d}.mp3" for i in range(len(lines))]
    VM.say_many([(ln["text"], mp3, *VOICE[ln["who"]]) for ln, mp3 in zip(lines, mp3s)])
    waves = []
    for mp3 in mp3s:
        wav = mp3.with_suffix(".wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-ar", str(sr), "-ac", "1", str(wav)], check=True)
        a = _read_wav(wav)
        nz = np.where(np.abs(a) > 0.01)[0]
        waves.append(a[max(0, nz[0] - 600):nz[-1] + 1200] if len(nz) else a)
    VM.note_time(f"{tag}.voice", time.perf_counter() - t0, f"lines={len(lines)}")
    for k in ("tts_wall", "tts", "hear_wall", "hear", "yomi"):
        VM.note_time(f"{tag}.voice.{k}", VM.SPENT.get(k, 0.0), f"n={VM.SPENT[k + '_n']}" if k + "_n" in VM.SPENT else "")
    return waves


def crop_layer(im):
    """透明な余白を落とした絵と、その左上の位置。貼る面積を減らす（貼った結果は同じ。余白は透明なので何も変えない）"""
    bb = im.getbbox()
    if not bb:
        return im, 0, 0
    return im.crop(bb), bb[0], bb[1]


def make(sc, out_mp4):
    """台本から動画を作る。返り値は秒数"""
    import numpy as np
    from PIL import Image
    import video_make as VM
    lines = sc["lines"]
    names = {"N": "ナナ", "K": "ケンタ"}
    roles = {"N": (sc.get("brand") or BRANDS["ai-lab"])["name"] + " 解説", "K": sc.get("listener_role") or "経営者"}
    SR = 24000
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        td = Path(td)
        waves = voices(VM, lines, td, SR, "duo")
        t_audio = time.perf_counter()
        # 間: 問いの後は短く、同じ人が続くと少し長く、章が変わる前は長く
        gaps = []
        for i, ln in enumerate(lines):
            nx = lines[i + 1] if i + 1 < len(lines) else None
            if nx is None:
                gaps.append(1.2)
            elif (nx.get("board") or {}).get("type") == "chapter":
                gaps.append(0.8)
            elif ln["who"] == "K" and ln["text"].endswith(("？", "?")):
                gaps.append(0.18)
            else:
                gaps.append(0.3 if nx["who"] == ln["who"] else 0.22)
        LEAD = 0.8
        parts, starts, t = [np.zeros(int(LEAD * SR), np.float32)], [], LEAD
        for a, g in zip(waves, gaps):
            starts.append(t)
            parts += [a, np.zeros(int(g * SR), np.float32)]
            t += len(a) / SR + g
        voice = np.concatenate(parts)
        total = len(voice) / SR
        _write_wav(td / "voice.wav", voice, SR)
        chap_t = [starts[i] for i, ln in enumerate(lines) if (ln.get("board") or {}).get("type") == "chapter"]
        _bgm(total, chap_t, td / "bgm.wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(td / "voice.wav"), "-i", str(td / "bgm.wav"),
                        "-filter_complex",
                        "[0:a]aresample=44100,highpass=f=75,equalizer=f=250:t=q:w=1:g=-2,equalizer=f=3500:t=q:w=1.2:g=2.5,"
                        "acompressor=threshold=0.08:ratio=2.5:attack=8:release=120:makeup=1.5,"
                        "aecho=0.9:0.6:22|37:0.07|0.04,asplit=2[v][sc];[1:a]volume=0.55[b];"
                        "[b][sc]sidechaincompress=threshold=0.015:ratio=5:attack=30:release=500[bd];"
                        "[v][bd]amix=inputs=2:duration=longest:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=9,alimiter=limit=0.95[a]",
                        "-map", "[a]", "-ar", "44100", str(td / "mix.wav")], check=True)
        VM.note_time("duo.audio", time.perf_counter() - t_audio)
        t_render, t_draw, t_write = time.perf_counter(), 0.0, 0.0

        # 口の開きは声の大きさで決める（1コマごと）
        def env_of(a):
            hop = SR / FPS
            nf = int(len(a) / hop) + 1
            e = np.array([np.sqrt(np.mean(a[int(i * hop):int((i + 1) * hop)] ** 2)) if int(i * hop) < len(a) else 0
                          for i in range(nf)])
            ref = np.percentile(e[e > 0], 90) if (e > 0).any() else 1
            return np.convolve(np.clip(e / (ref + 1e-6), 0, 1.2), [0.25, 0.5, 0.25], mode="same")
        envs = [env_of(a) for a in waves]
        mouth = lambda v: "m0" if v < 0.12 else "m1" if v < 0.38 else "m2" if v < 0.72 else "m3"
        states, cur = [], {}
        for ln in lines:
            bd = ln.get("board")
            if bd:
                cur = dict(cur, **bd) if bd.keys() <= {"show"} else dict(bd)
            states.append(dict(cur))
        board = Board(sc.get("title", ""), sc.get("brand") or BRANDS["ai-lab"], sc.get("kind", ""))
        sp, dim = _sprites()
        # キャラクターは高さ1200px（=900×4/3）の素材を1440pにそのまま置く（拡大しない）
        pos = {"N": round(-60 * KS), "K": OW - sp["K"][("open", "m0")].width + round(90 * KS)}
        # 毎コマ貼るものは透明な余白を落としておく（字幕は画面全体の大きさの透明な板だった。貼った結果は同じ）
        sp_c = {k: {kk: crop_layer(im) for kk, im in d.items()} for k, d in sp.items()}
        dim_c = {kk: crop_layer(im) for kk, im in dim.items()}
        # 字幕の区切りと読みの重みはセリフごとに1回だけ求める（毎コマ読み替えの正規表現を通していた）
        line_cs = {}
        # 書き出しのログは閉じてから読む（開いたままだと Windows で消せず、ハンドルも残る）
        with open(td / "enc.log", "w", encoding="utf-8", errors="ignore") as elog:
            enc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                    "-s", f"{OW}x{OH}", "-r", str(FPS), "-i", "-", "-i", str(td / "mix.wav"),
                                    # animation は平らな塗りと線の多い絵に向く設定
                                    "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "medium", "-tune", "animation", "-crf", "17",
                                    "-c:a", "aac", "-b:a", "192k", "-shortest", str(out_mp4)], stdin=subprocess.PIPE, stderr=elog)
            rng = random.Random(len(lines))
            blink = {"N": 1.2, "K": 2.0}
            li, prev_key, fade_from, fade_t0, sub_cache = -1, None, None, 0.0, {}
            for f in range(int(total * FPS)):
                t0f = time.perf_counter()
                t = f / FPS
                while li + 1 < len(lines) and t >= starts[li + 1] - 0.05:
                    li += 1
                i = max(li, 0)
                who, text, a = lines[i]["who"], lines[i]["text"], waves[i]
                local = t - starts[i]
                speaking = 0 <= local < len(a) / SR
                v = envs[i][int(local * FPS)] if speaking and int(local * FPS) < len(envs[i]) else 0
                bimg, key = board.get(states[i])
                if key != prev_key:
                    fade_from, fade_t0, prev_key = board.cache.get(prev_key) if prev_key else None, t, key
                p = (t - fade_t0) / 0.35
                frame = Image.blend(fade_from, bimg, min(1, p)) if (fade_from is not None and p < 1) else bimg.copy()
                eye = {}
                for k in ("N", "K"):
                    dt = t - blink[k]
                    if dt < 0 or dt >= 0.15:
                        eye[k] = "open"
                        if dt >= 0.15:
                            blink[k] = t + rng.uniform(2.0, 5.5)
                    else:
                        eye[k] = "closed" if 0.05 <= dt < 0.10 else "half"
                for k in ("N", "K"):
                    br = math.sin(t * 2 * math.pi / (3.6 if k == "N" else 4.2)) * 3
                    if k == who and t >= LEAD:
                        im, dy = sp[k][(eye[k], mouth(v))], br - 5
                        cim, cx, cy = sp_c[k][(eye[k], mouth(v))]
                    else:
                        end = starts[i] + len(a) / SR
                        nod = max(0, 1 - abs(t - (end - 0.25)) / 0.25) if who != k else 0
                        im, dy = dim[(k, eye[k], "m0")], br + 6 + 10 * math.sin(nod * math.pi / 2)
                        cim, cx, cy = dim_c[(k, eye[k], "m0")]
                    frame.paste(cim, (pos[k] + cx, int(OH - im.height + (40 + dy) * KS) + cy), cim)
                # 話し手へ寄るカメラは入れない。毎コマ全体を拡大し直すと、文字もキャラクターもぼやけた
                if t >= LEAD - 0.1:
                    if i not in line_cs:
                        cs0 = chunks(text)
                        line_cs[i] = (cs0, [len(VM.read_text(c)) for c in cs0])
                    cs, wts = line_cs[i]
                    pos_ = max(0, local) / max(0.1, len(a) / SR) * sum(wts)
                    ci, acc = 0, 0
                    for ci, wv in enumerate(wts):
                        acc += wv
                        if pos_ < acc:
                            break
                    pop = round(min(1, max(0, local + 0.05) / 0.2), 1)
                    sk = (who, cs[ci], pop)
                    if sk not in sub_cache:
                        if len(sub_cache) > 60:
                            sub_cache.clear()
                        sub_cache[sk] = crop_layer(_subtitle(VM, who, names[who], roles[who], cs[ci], pop))
                    sim, sx, sy = sub_cache[sk]
                    frame.paste(sim, (sx, sy), sim)
                t1f = time.perf_counter()
                t_draw += t1f - t0f
                try:
                    enc.stdin.write(frame.tobytes())
                except BrokenPipeError:
                    # ffmpeg が先に落ちると「Broken pipe」しか残らず、原因が分からなかった（2026-10-03）
                    enc.wait()
                    raise RuntimeError("ffmpeg が止まりました: " + (td / "enc.log").read_text(encoding="utf-8", errors="ignore")[-400:])
                t_write += time.perf_counter() - t1f
            t1f = time.perf_counter()
            enc.stdin.close()
            enc.wait()
            t_write += time.perf_counter() - t1f
        VM.note_time("duo.render", time.perf_counter() - t_render, f"frames={int(total * FPS)} {OW}x{OH}")
        VM.note_time("duo.render.draw", t_draw)
        VM.note_time("duo.render.encode_wait", t_write)
        # YouTube の字幕とチャプター（youtube_upload が読む）
        srt, chaps = [], []
        for i, ln in enumerate(lines):
            s, e = starts[i], starts[i] + len(waves[i]) / SR
            srt.append(f"{i + 1}\n{VM._fmt_srt(s)} --> {VM._fmt_srt(e)}\n{ln['text']}\n")
            bd = ln.get("board") or {}
            if bd.get("type") == "chapter":
                m_, s_ = divmod(int(s), 60)
                chaps.append(f"{m_}:{s_:02d} {bd.get('head', '')[:40]}")
        Path(out_mp4).with_suffix(".srt").write_text("\n".join(srt), encoding="utf-8")
        Path(out_mp4).with_suffix(".chapters.txt").write_text("\n".join(["0:00 はじめに"] + chaps) + "\n", encoding="utf-8")
    return total


def load_script(slug):
    p = SCRIPTS / f"{slug}.json"
    if not p.is_file():
        return None
    sc = json.loads(p.read_text(encoding="utf-8"))
    art = article(slug)
    sc["brand"] = brand(art)
    return sc if not validate(sc, art) else None


def ready():
    """この形式で作れる環境か（素材がそろっているか）"""
    return all((CHARS / f"{n}_{e}_{m}.png").is_file() for n in ("nana", "kenta")
               for e in ("open", "half", "closed") for m in ("m0", "m1", "m2", "m3"))


def selftest():
    art = {"text": "延床32坪で断熱等級6。10件すべてが3か月以内。"}
    good = {"listener_role": "工務店 経営", "lines": [{"who": "K", "text": "断熱等級はいくつあれば足りますか？", "board": {"type": "cover"}}]
            + [{"who": "N", "text": "延床32坪、断熱等級6です。"}] * 34
            + [{"who": "N", "text": "詳しくは記事にまとめています。", "board": {"type": "end"}}]}
    bad = json.loads(json.dumps(good))
    bad["lines"][3]["text"] = "導入企業の85%で成果が出ました。"
    ok = not validate(good, art) and any("85" in x for x in validate(bad, art))
    # 冒頭のつかみ（YouTube の見る人は最初の15秒で離れる）: 挨拶・前置きで始めない、登録のお願いを入れない
    hello = json.loads(json.dumps(good))
    hello["lines"][1]["text"] = "こんにちは。工務店ラボのナナです。"
    first_n = json.loads(json.dumps(good))
    first_n["lines"][0]["who"] = "N"
    sub = json.loads(json.dumps(good))
    sub["lines"][20]["text"] = "役に立ったらチャンネル登録をお願いします。"
    named = json.loads(json.dumps(good))
    named["lines"][1]["text"] = "工務店ラボのナナです。答えは等級6です。"
    ok = ok and all(any("冒頭" in x or "登録" in x for x in validate(s, art)) for s in (hello, first_n, sub)) \
        and not validate(named, art)
    ok = ok and chunks("「断熱等級はいくつ必要？」みたいに、施主さんは聞きますよね。")[0].startswith("「断熱")
    # 記事に無いことを口に出すセリフは止める。記事への案内（まとめています）は止めない
    meta = json.loads(json.dumps(good))
    meta["lines"][5]["text"] = "ただ、工務店自身の測定値は記事にありません。"
    ok = ok and any("口に出している" in x for x in validate(meta, art)) \
        and not any(META_NG.search(t) for t in ("詳しくは記事にまとめています。", "記事では三つに分けています。",
                                                "記事ではなく、現場の声です。"))
    # サイトの名前（〇〇の記事・〇〇のコラム）は末尾を外した社名で名乗る
    ok = ok and spoken("ZZ PARTNERS の記事") == "ZZ PARTNERS" and spoken("株式会社ZZのコラム") == "株式会社ZZ" \
        and spoken("ZZ工務店 コーポレートサイト") == "ZZ工務店" and spoken("AI集客ラボ") == "AI集客ラボ"
    # 調査が元のときも同じ強さで捨てる（調査に無い数字・一律の言い方）
    import research_promo as RP
    inds = RP.industries()
    if inds:
        ra = article(RP.PREFIX + inds[0])
        n0 = sorted(_nums(ra["text"]))[0]
        rgood = json.loads(json.dumps(good))
        rgood["lines"][1:35] = [{"who": "N", "text": f"{RP.COMPANY}の調査です。"}] + [{"who": "N", "text": f"調査では{n0}が出ています。"}] * 33
        rbad = json.loads(json.dumps(rgood))
        nb = next(str(k) for k in range(901, 9999) if str(k) not in set(_nums(ra["text"])))
        rbad["lines"][3]["text"] = f"導入企業の{nb}社で成果が出ました。"
        rtone = json.loads(json.dumps(rgood))
        rtone["lines"][4]["text"] = "業種を問わず、ポータルが中心です。"
        ok = ok and not validate(rgood, ra) and any(nb in x for x in validate(rbad, ra)) \
            and any("一律" in x for x in validate(rtone, ra))
    print("DUO_SELFTEST=" + ("ok" if ok else "ng"))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(description="記事を2人の掛け合い動画にする")
    ap.add_argument("--script", metavar="SLUG")
    ap.add_argument("--make", metavar="SLUG")
    ap.add_argument("--out")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.script:
        sc = write_script(a.script)
        print("DUO_SCRIPT=" + ("ok" if sc else "ng"))
        return 0 if sc else 1
    if a.make:
        sc = load_script(a.make) or write_script(a.make)
        if not sc:
            print("DUO_SCRIPT=ng")
            return 1
        import video_make as VM
        out = Path(a.out) if a.out else VM.OUT / f"{a.make}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        print(f"{make(sc, out):.0f}秒 → {out}")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
