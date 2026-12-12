#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_texts_dnbz.py v0.10（2026-12-12）— 『大日本仏教全書』用の組立スクリプト
restore_reading_order_dnbz.py の出力（work/<pid>.json）と IIIF Manifest（manifests/<pid>.json）から、
texts/（文献単位、頁マーカー付き）・catalog 行・notes を生成する。

使い方：
  python3 build_texts_dnbz.py <pid表.csv> <work/> <manifests/> <出力ディレクトリ> [pid ...]
  pid を省略すると work/ にある全冊を処理する。
  頁↔コマ変換の定数 c を冊の途中で切り替える必要がある冊（底本の通し頁が重複・欠落する冊）は、
  pid表と同じフォルダの page_offset_overrides.tsv（列：pid, from_koma, c。from_koma 以降に c を適用）で指定する。
  巻範囲チャットは notes/c_switch_candidates.tsv（柱頁の投票が変わるコマ）を見て判断し、この表に記入する。
  スキャンの重複コマ（同じ見開きが2コマに入っているもの）は、同じフォルダの duplicate_koma.tsv
  （列：pid, koma, same_as）で指定すると texts/ からその koma の本文を省略する（raw層は無加工のまま。
  頁マーカーは残し「重複コマにつき本文省略」と記す）。候補は notes/duplicate_koma_candidates.tsv
  （隣接コマの本文類似度 0.9 以上）に自動で出す。
  Manifest の頁範囲に入らない頁は、柱が一致する隣接文献（一致しなければ直後の文献）に付け、gigi に記す。
  巻範囲チャットが人手で加える要確認注記は、同じフォルダの manual_notes.tsv（列：pid, koma_side, issue）に
  書くと gigi に取り込まれる（rebuild.sh で再現するため、gigi_list.tsv を直接編集しない）。
  第1・2巻（表組）の「表組み・行順乱れ」の注記は自動で gigi に出す。
  Manifest の目次データの欠落・誤りは、同じフォルダの manifest_overrides.tsv（列：pid, action, title, p1, p2, canvas, note）
  で補正する。action は ignore_all（その冊の structures を無視して 2.4b の冊全体1文献扱いにする）／add（文献を追加。
  title・p1・p2・canvas を与える）／set_range（title が最も似た既存文献の p1・p2 を上書き。空欄は変えない）。
  補正した文献は catalog の note に「Manifest 補正：…」と記し、gigi にも出す。出力ディレクトリに texts/・notes/・catalog.csv を書く
  （既存の catalog.csv があれば同じ pid の行を置き換えて追記する）。
  catalog の author_as_printed は、同じフォルダの author_as_printed.tsv（底本の画像で確かめた撰者の表。列：id, source, value,
  catalog_value, ndl_pid, koma, position, checked_on, ocr, ocr_text, note）の catalog_value の欄の値を、id の一致する行に入れる
  （欄が空の行と、表に無い id は空欄のまま。表が無ければ全行が空欄）。v0.9 で加えた処理で、texts/・notes/ とほかの列は v0.8 と変わらない。
  同一頁に複数文献がある頁の切れ目は、同じフォルダの same_page_cuts.tsv（列：pid, koma_side, title, first_line, nth, note）で
  指定できる（その頁で、文献 title の最初の行を、行の文字列 first_line の nth 回目の出現とする）。指定のある文献は見出し行の
  検出を行わず、頁マーカーに「同頁別文献あり(指定の行で分割)」と記す。表に行の無い頁は、これまでどおり見出し行で切る。
  同じフォルダの id_changes.tsv（版の間で id の指す範囲が変わった文献の、新旧の対応表）は、あれば、そのまま
  notes/id_changes.tsv に書き出す。どちらも v0.10 で加えた処理で、表に行の無い冊の出力は v0.9 と変わらない。

方式（統括文書 sagyo_tokatsu_dnbz v1 第2・5章）
  - 文献の一次典拠＝Manifest の structures（label「文献名/開始p〜終了p」、canvases[0]＝開始コマ）
  - 頁↔コマ：通し頁 = 2×コマ + c + (左頁なら1)。c は柱の頁番号（文献内頁）と文献開始頁から多数決で推定し、
    Manifest の開始canvas との一致率で検算する
  - 同一頁に複数文献：頁内の見出し行（Manifest 文献名との類似）で切る。見つからなければ両文献に重複収録し
    notes/same_page_works.tsv に「頁内境界未確定」を記す
  - text_type：第1・2巻=表組、第151〜160巻=図像、他は仮名率（仮名字数／漢字字数）0.2以上を和文〔機械判定〕、未満を漢文
  - 幻覚行の検出：算用数字・%・英字を含む行（全文献）、6字以上の片仮名連続を含む行（漢文文献のみ）を
    notes/hallucination_lines.tsv に出す
  - Manifest に structures（目次）のない冊：冊全体を1文献（v<冊>_001）として収録し、題名は NDL 巻次表記
    （「第N巻 」を除いたもの。無ければ柱の最頻値）、頁マーカーの通し頁は「—」。柱の文献名の変化を
    notes/hashira_runs.tsv に出し、異なる柱が複数あれば gigi に「複数文献の可能性」を記す（機械で分割はしない）
標準ライブラリのみ。
"""
import csv
import difflib
import json
import os
import re
import statistics
import sys
import unicodedata
from collections import Counter, defaultdict

CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ffff]')
KANA = re.compile(r'[\u3041-\u3096\u30a1-\u30f6\u30fc]')
HALLU_NUM = re.compile(r'[0-9A-Za-z%]{2,}')
HALLU_KATA = re.compile(r'[ァ-ヶー]{6,}')
HALLU = re.compile(r'[0-9A-Za-z%]{2,}|[ァ-ヶー]{6,}')
KANSUJI_ONLY = re.compile(r'^[〇○一二三四五六七八九十百千0-9０-９\s]+$')
FETCH_DATE = os.environ.get('DNBZ_FETCH_DATE', '2026-09-12')

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from restore_reading_order_dnbz import kansuji_to_int  # noqa: E402


SHINKYU = str.maketrans('竜縁仏国会経沢弁円実伝覚権塩恵広斎斉桜寿従禅双総体対単当灯読並宝万満弥訳予与誉乱霊暦歴労録拝発辺変弐併黙薬抜蔵釈応観帰気楽礼声数戦転学拠挙検験厳献顕旧亀勧参廃収属続随独図尽悪圧医為壱隠栄営衛駅奥仮価画壊歓関偽戯郷暁区駆径継鶏芸撃県険効号済剤冊雑蚕惨賛残糸歯児辞湿写渋獣縦粛処叙将焼証奨条状乗浄剰畳縄壌嬢譲醸触嘱真粋酔穂髄枢瀬静窃摂専浅繊践銭潜争荘捜挿巣装臓堕帯滞台滝択担胆団断弾遅昼鋳庁聴鎮逓鉄点党盗闘届悩脳覇売麦髪晩蛮秘浜払舗豊没翻毎余揺様謡来頼覧両猟緑涙塁励齢恋錬炉楼湾即説徳既絶横渉内恒茲函惣器児聖',
                        '龍緣佛國會經澤辨圓實傳覺權鹽惠廣齋齊櫻壽從禪雙總體對單當燈讀竝寶萬滿彌譯豫與譽亂靈曆歷勞錄拜發邊變貳倂默藥拔藏釋應觀歸氣樂禮聲數戰轉學據擧檢驗嚴獻顯舊龜勸參廢收屬續隨獨圖盡惡壓醫爲壹隱榮營衞驛奧假價畫壞歡關僞戲鄕曉區驅徑繼鷄藝擊縣險效號濟劑册雜蠶慘贊殘絲齒兒辭濕寫澀獸縱肅處敍將燒證奬條狀乘淨剩疊繩壤孃讓釀觸囑眞粹醉穗髓樞瀨靜竊攝專淺纖踐錢潛爭莊搜插巢裝臟墮帶滯臺瀧擇擔膽團斷彈遲晝鑄廳聽鎭遞鐵點黨盜鬪屆惱腦霸賣麥髮晚蠻祕濱拂舖豐沒飜每餘搖樣謠來賴覽兩獵綠淚壘勵齡戀鍊爐樓灣卽說德旣絕橫涉內恆玆凾總器兒聖')


def norm_kanji(s):
    s = unicodedata.normalize('NFKC', s).translate(SHINKYU)
    return ''.join(ch for ch in s if CJK.match(ch))


def load_pid_table(path):
    tbl = {}
    with open(path, encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            tbl[r['pid'].strip()] = r
    return tbl


def parse_manifest(path):
    m = json.load(open(path, encoding='utf-8'))
    n_canvas = len(m['sequences'][0]['canvases']) if m.get('sequences') else 0
    works, others = [], []
    for s in m.get('structures', []):
        lab = s.get('label', '')
        cv = s.get('canvases', [])
        k = int(cv[0].rsplit('/', 1)[1]) if cv else None
        mm = re.match(r'(.*?)/(\d+)p?(?:[〜～](\d+)p?)?$', lab)  # label 書式は「/1p〜68p」「/1〜68p」「/1〜248」「/1p～194p」の4型
        if mm:
            works.append({'title': re.sub(r'^[一（\(]\s*[）\)]?\s*', '', mm.group(1).strip()) or mm.group(1).strip(), 'p1': int(mm.group(2)),
                          'p2': int(mm.group(3) or mm.group(2)), 'canvas': k, 'label': lab})
        else:
            others.append({'title': lab, 'canvas': k})
    works.sort(key=lambda w: (w['p1'], w['p2']))
    return m.get('label', ''), n_canvas, works, others


def load_overrides(pidtable_path):
    path = os.path.join(os.path.dirname(os.path.abspath(pidtable_path)), 'page_offset_overrides.tsv')
    ov = defaultdict(list)
    if os.path.exists(path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            rd = csv.DictReader(f, delimiter='\t')
            for r in rd:
                ov[r['pid'].strip()].append((int(r['from_koma']), int(r['c'])))
    for k in ov:
        ov[k].sort()
    return ov


def load_manifest_overrides(pidtable_path):
    path = os.path.join(os.path.dirname(os.path.abspath(pidtable_path)), 'manifest_overrides.tsv')
    ov = defaultdict(list)
    if os.path.exists(path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f, delimiter='\t'):
                ov[r['pid'].strip()].append({k: (v or '').strip() for k, v in r.items()})
    return ov


def apply_manifest_overrides(works, ovs, pid, vcode, notes):
    """manifest_overrides.tsv を適用。戻り値は (works, ignore_all)。"""
    for o in ovs:
        act = o.get('action', '')
        if act == 'ignore_all':
            notes['gigi'].append((pid, vcode, '', 'Manifest 補正：structures を無視（%s）' % o.get('note', '')))
            return [], True
        if act == 'add':
            w = {'title': o['title'], 'p1': int(o['p1']), 'p2': int(o['p2'] or o['p1']),
                 'canvas': int(o['canvas']) if o.get('canvas') else None, 'label': '', 'fix': 'Manifest 補正：追加（%s）' % o.get('note', '')}
            works.append(w)
            notes['gigi'].append((pid, vcode, '', 'Manifest 補正：文献「%s」%d–%dp を追加（%s）' % (w['title'], w['p1'], w['p2'], o.get('note', ''))))
        elif act == 'set_range':
            if not works:
                continue
            w = max(works, key=lambda x: title_sim(x['title'], o['title']))
            if title_sim(w['title'], o['title']) < 0.5:
                notes['gigi'].append((pid, vcode, '', 'Manifest 補正：set_range の title「%s」に該当する文献がない' % o['title']))
                continue
            old = (w['p1'], w['p2'])
            if o.get('p1'):
                w['p1'] = int(o['p1'])
            if o.get('p2'):
                w['p2'] = int(o['p2'])
            if o.get('canvas'):
                w['canvas'] = int(o['canvas'])
            w['fix'] = 'Manifest 補正：頁範囲 %d–%d → %d–%d（%s）' % (old[0], old[1], w['p1'], w['p2'], o.get('note', ''))
            notes['gigi'].append((pid, vcode, '', '文献「%s」の %s' % (w['title'], w['fix'])))
    works.sort(key=lambda w: (w['p1'], w['p2']))
    return works, False


def load_manual_notes(pidtable_path):
    path = os.path.join(os.path.dirname(os.path.abspath(pidtable_path)), 'manual_notes.tsv')
    mn = defaultdict(list)
    if os.path.exists(path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f, delimiter='\t'):
                mn[r['pid'].strip()].append((r.get('koma_side', '').strip(), r['issue'].strip()))
    return mn


def load_duplicates(pidtable_path):
    path = os.path.join(os.path.dirname(os.path.abspath(pidtable_path)), 'duplicate_koma.tsv')
    dup = defaultdict(dict)
    if os.path.exists(path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f, delimiter='\t'):
                dup[r['pid'].strip()][int(r['koma'])] = int(r['same_as'])
    return dup


AUTHORS = {}   # id → catalog の author_as_printed に入れる値（main で author_as_printed.tsv から読む）


def load_authors(pidtable_path):
    path = os.path.join(os.path.dirname(os.path.abspath(pidtable_path)), 'author_as_printed.tsv')
    au = {}
    if os.path.exists(path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f, delimiter='\t', quoting=csv.QUOTE_NONE):
                if r['catalog_value']:
                    au[r['id'].strip()] = r['catalog_value']
    return au


CUTS = {}   # pid → {koma_side → {title → (first_line, nth)}}（main で same_page_cuts.tsv から読む）


def load_cuts(pidtable_path):
    path = os.path.join(os.path.dirname(os.path.abspath(pidtable_path)), 'same_page_cuts.tsv')
    cu = {}
    if os.path.exists(path):
        with open(path, encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f, delimiter='\t', quoting=csv.QUOTE_NONE):
                cu.setdefault(r['pid'].strip(), {}).setdefault(r['koma_side'].strip(), {})[r['title']] = (r['first_line'], int(r['nth'] or 1))
    return cu


def nth_line(lines, first_line, nth):
    """lines のうち、文字列が first_line と同じ行の nth 回目の index。なければ None。"""
    n = 0
    for i, l in enumerate(lines):
        if l == first_line:
            n += 1
            if n == nth:
                return i
    return None


def duplicate_candidates(pid, vcode, frames, notes):
    """隣接コマの本文（両頁連結・漢字のみ・先頭1500字）の類似度が 0.9 以上なら候補に出す。"""
    prev = None
    for fr in frames:
        t = norm_kanji(''.join(fr['pages']['r']['lines'] + fr['pages']['l']['lines']))[:1500]
        if prev is not None and len(t) >= 200 and len(prev[1]) >= 200:
            r = difflib.SequenceMatcher(None, prev[1], t, autojunk=False).ratio()
            if r >= 0.9:
                notes['dup_cand'].append((pid, vcode, fr['koma'], prev[0], '%.3f' % r))
        prev = (fr['koma'], t)


def c_at(koma, c_default, overrides):
    c = c_default
    for fk, cc in overrides:
        if koma >= fk:
            c = cc
    return c


def votes_by_koma(frames, works):
    """コマごとの c の投票（柱頁×文献開始頁）。切替候補の検出用。"""
    out = []
    for fr in frames:
        v = Counter()
        for side in ('r', 'l'):
            for pn in fr['pages'][side]['pagenum']:
                n = kansuji_to_int(pn)
                if n is None or n <= 0 or n > 600:
                    continue
                for w in works:
                    tp = w['p1'] + n - 1
                    if w['p1'] <= tp <= w['p2']:
                        v[tp - 2 * fr['koma'] - (1 if side == 'l' else 0)] += 1
        if v:
            out.append((fr['koma'], v.most_common(1)[0][0], dict(v)))
    return out


def fit_offset(frames, works):
    votes = Counter()
    for fr in frames:
        for side in ('r', 'l'):
            for pn in fr['pages'][side]['pagenum']:
                n = kansuji_to_int(pn)
                if n is None or n <= 0 or n > 600:
                    continue
                for w in works:
                    tp = w['p1'] + n - 1
                    if w['p1'] <= tp <= w['p2']:
                        votes[tp - 2 * fr['koma'] - (1 if side == 'l' else 0)] += 1
    if not votes:
        return None, 0, 0
    c, cnt = votes.most_common(1)[0]
    return c, cnt, sum(votes.values())


def koma_of(tp, c):
    return (tp - c) // 2, ('l' if (tp - c) % 2 else 'r')


def title_sim(line, title):
    a, b = norm_kanji(line), norm_kanji(title)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def find_heading(lines, title):
    """頁内の行のうち、文献名に最も似た行の index（類似度 ≥ 0.6 かつ行が短い）。なければ None。"""
    best, bi = 0.0, None
    for i, l in enumerate(lines):
        if len(norm_kanji(l)) > 2 * len(norm_kanji(title)) + 6:
            continue
        s = title_sim(l, title)
        # 文献名の漢字が行に順序どおり7割以上含まれる場合も見出しとみなす
        a, b = norm_kanji(l), norm_kanji(title)
        if b:
            m = difflib.SequenceMatcher(None, b, a, autojunk=False)
            cov = sum(bl.size for bl in m.get_matching_blocks()) / len(b)
            s = max(s, cov * 0.8)
        if s > best:
            best, bi = s, i
    return bi if best >= 0.6 else None


def vol_code(volstr):
    n = int(re.match(r'\d+', unicodedata.normalize('NFKC', volstr)).group(0))
    return n, 'v%03d' % n


def build_volume(pid, pidrow, workdir, manidir, outdir, catalog_rows, notes, overrides=(), dups=None, manual=(), movs=()):
    dups = dups or {}
    r = json.load(open(os.path.join(workdir, pid + '.json'), encoding='utf-8'))
    frames = sorted(r['frames'], key=lambda f: f['koma'])
    label, n_canvas, works, others = parse_manifest(os.path.join(manidir, pid + '.json'))
    voln, vcode = vol_code(pidrow['巻'])
    if movs:
        works, _ignore = apply_manifest_overrides(works, movs, pid, vcode, notes)
    volname = '第%d巻' % voln
    n_koma = len(frames)
    if n_koma != n_canvas:
        notes['missing_koma'].append((pid, vcode, n_koma, n_canvas, 'コマ数と Manifest の canvas 数が食い違う'))
    if voln >= 151:
        text_type_vol = '図像'
    elif voln <= 2:
        text_type_vol = '表組'
    else:
        text_type_vol = None

    duplicate_candidates(pid, vcode, frames, notes)
    if text_type_vol == '表組':
        notes['gigi'].append((pid, vcode, '', '表組み・行順乱れ（仏教書籍目録＝表組み。書名・巻数・撰者が別ブロックになり行順が乱れる。統括文書2.10）'))
    for ks, issue in manual:
        notes['gigi'].append((pid, vcode, ks, issue))
    for k, sa in sorted(dups.items()):
        notes['gigi'].append((pid, vcode, '%dr' % k, 'duplicate_koma：コマ%d はコマ%d と同一見開き（スキャン重複）につき texts/ では本文を省略' % (k, sa)))
    if not works:
        return build_volume_nostructures(pid, pidrow, frames, label, n_canvas, voln, vcode, volname, text_type_vol,
                                         outdir, catalog_rows, notes, dups)
    c, cnt, tot = fit_offset(frames, works)
    if c is None:
        c = -8  # 既定値（パイロットの最頻値）。要確認に落とす
        notes['gigi'].append((pid, vcode, '', '柱の頁番号が取れず c を推定できない（既定値 -8 を使用）'))
    def koma_p(tp):
        # 切替表を考慮した頁→コマ変換：候補コマのうち、その区間の c で tp を再現するものを採る
        k, side = koma_of(tp, c)
        for fk, cc in overrides:
            k2, side2 = koma_of(tp, cc)
            if k2 >= fk:
                k, side = k2, side2
        return k, side
    exact = sum(1 for w in works if w['canvas'] is not None and koma_p(w['p1'])[0] == w['canvas'])
    near = sum(1 for w in works if w['canvas'] is not None and abs(koma_p(w['p1'])[0] - w['canvas']) <= 1)
    match = exact
    n_cv = sum(1 for w in works if w['canvas'] is not None)   # canvas のある文献だけを分母にする（add で追加した文献は除く）
    rate = near / n_cv if n_cv else 1.0
    if n_cv and rate < 0.9:
        notes['gigi'].append((pid, vcode, '', 'Manifest 開始canvas との一致率（±1コマ許容）%.2f、完全一致 %d/%d（c=%d）' % (rate, exact, n_cv, c)))
    elif n_cv and exact < n_cv:
        notes['gigi'].append((pid, vcode, '', 'Manifest 開始canvas が ±1 コマずれる文献 %d 件（柱頁による c=%d を優先。要確認にはしない）' % (near - exact, c)))
    # c の切替候補（柱頁の投票がコマの途中で変わる箇所）
    vb = []
    for koma, cm, v in votes_by_koma(frames, works):
        v2 = {k: n for k, n in v.items() if abs(k - c) <= 6}   # 冊の既定 c から ±6 以内の投票だけを見る
        if v2:
            vb.append((koma, max(v2, key=v2.get), v2))
    # 連続する4コマ以上で最頻 c が同じ区間（run）だけを採り、run 同士の境で c が変わる箇所を候補にする
    runs = []
    for koma, cm, v in vb:
        if runs and runs[-1][0] == cm:
            runs[-1][2] = koma
            runs[-1][3] += 1
        else:
            runs.append([cm, koma, koma, 1])
    stable = [r for r in runs if r[3] >= 4]
    for a, b in zip(stable, stable[1:]):
        if a[0] != b[0]:
            notes['c_switch'].append((pid, vcode, b[1], a[0], b[0], 'コマ%d–%d c=%d（%d投票）→ コマ%d–%d c=%d（%d投票）' % (a[1], a[2], a[0], a[3], b[1], b[2], b[0], b[3])))
    if overrides:
        for fk, cc in overrides:
            notes['gigi'].append((pid, vcode, '%dr' % fk, 'page_offset_overrides：コマ%d以降 c=%d を適用（スキャンの重複コマ等でコマ番号と通し頁の対応が変わるため）' % (fk, cc)))

    # 頁→文献の割り当て
    pages = []  # (koma, side, 通p, page-dict)
    for fr in frames:
        for side in ('r', 'l'):
            tp = 2 * fr['koma'] + c_at(fr['koma'], c, overrides) + (1 if side == 'l' else 0)
            pages.append((fr['koma'], side, tp, fr['pages'][side]))
    first_p = works[0]['p1'] if works else 10 ** 9
    last_p = works[-1]['p2'] if works else -1
    # 文献ごとの頁リスト（重複頁は見出し行で分割）
    work_pages = defaultdict(list)  # key -> list of (koma, side, tp, lines, hashira, pagenum, band_method, shared_flag)
    for koma, side, tp, p in pages:
        lines = p['lines']
        if tp < first_p:
            key = 'front'
            work_pages[key].append((koma, side, tp, lines, p, ''))
            continue
        if tp > last_p:
            key = 'back'
            work_pages[key].append((koma, side, tp, lines, p, ''))
            continue
        here = [i for i, w in enumerate(works) if w['p1'] <= tp <= w['p2']]
        if not here:
            prevw = [i for i, w in enumerate(works) if w['p2'] < tp]
            nextw = [i for i, w in enumerate(works) if w['p1'] > tp]
            cand = ([prevw[-1]] if prevw else []) + ([nextw[0]] if nextw else [])
            hs = ' '.join(p['hashira'])
            pick = None
            best = 0.0
            for i in cand:
                sim = title_sim(hs, works[i]['title']) if hs else 0.0
                if sim >= 0.6 and sim > best:
                    best, pick = sim, i
            if pick is None:
                pick = nextw[0] if nextw else (prevw[-1] if prevw else None)
                why = '直後の文献に付けた' if nextw else '直前の文献に付けた'
            else:
                why = '柱「%s」が一致する隣接文献に付けた' % hs
            if pick is None:
                work_pages['gap'].append((koma, side, tp, lines, p, ''))
                notes['gigi'].append((pid, vcode, '%d%s' % (koma, side), '通し頁 %d がどの文献の範囲にも入らず、隣接文献もない' % tp))
                continue
            work_pages[pick].append((koma, side, tp, lines, p, 'orphan'))
            notes['gigi'].append((pid, vcode, '%d%s' % (koma, side), '通し頁 %d が Manifest のどの文献範囲にも入らない：%s（%s）' % (tp, why, works[pick]['title'])))
            continue
        if len(here) == 1:
            work_pages[here[0]].append((koma, side, tp, lines, p, ''))
            continue
        # 同一頁に複数文献：先頭の文献以外について見出し行を探す
        spec = CUTS.get(pid, {}).get('%d%s' % (koma, side), {})
        by_table = False
        cut = [0]
        ok = True
        for i in here[1:]:
            h = None
            if works[i]['title'] in spec:
                h = nth_line(lines, *spec[works[i]['title']])
                if h is None:
                    notes['gigi'].append((pid, vcode, '%d%s' % (koma, side), 'same_page_cuts：文献「%s」の最初の行の指定がこの頁に見つからない（見出し行の検出に戻した）' % works[i]['title']))
                else:
                    by_table = True
            if h is None:
                h = find_heading(lines, works[i]['title'])
            if h is None or h < cut[-1]:
                ok = False
                break
            cut.append(h)
        if ok and len(cut) == len(here):
            cut.append(len(lines))
            for j, i in enumerate(here):
                work_pages[i].append((koma, side, tp, lines[cut[j]:cut[j + 1]], p, 'cut' if by_table else 'split'))
            notes['same_page'].append((pid, vcode, '%d%s' % (koma, side), tp,
                                       '／'.join(works[i]['title'] for i in here), '指定の行で分割（same_page_cuts.tsv）' if by_table else '見出し行で分割'))
        else:
            for i in here:
                work_pages[i].append((koma, side, tp, lines, p, 'dup'))
            notes['same_page'].append((pid, vcode, '%d%s' % (koma, side), tp,
                                       '／'.join(works[i]['title'] for i in here), '頁内境界未確定（両文献に重複収録）'))

    os.makedirs(os.path.join(outdir, 'texts'), exist_ok=True)

    def write_work(seq, key, title, w):
        pl = work_pages.get(key, [])
        fid = '%s_%03d' % (vcode, seq)
        fname = 'texts/%s.txt' % fid
        if not pl and key not in ('front', 'back'):
            notes['gigi'].append((pid, vcode, '', '文献「%s」に頁が割り当たらない' % title))
        n_lines = n_cjk = n_geta = n_wari = 0
        prior = check = 0
        shared = ''
        hashira_all = Counter()
        pagenum_first = ''
        out = []
        cand_lines = []
        if w:
            out.append('# 大日本仏教全書 %s [%s] %s' % (volname, fid, title))
            out.append('# 底本：仏書刊行会編『大日本仏教全書』%s（1912–22）通し頁%d–%d｜NDLデジタルコレクション pid %s コマ%s–%s'
                       % (volname, w['p1'], w['p2'], pid,
                          '%d%s' % koma_p(w['p1']), '%d%s' % koma_p(w['p2'])))
        else:
            out.append('# 大日本仏教全書 %s [%s] %s' % (volname, fid, title))
            out.append('# 底本：仏書刊行会編『大日本仏教全書』%s（1912–22）｜NDLデジタルコレクション pid %s' % (volname, pid))
        out.append('# 本文：NDLOCR（次世代デジタルライブラリー、%s取得）未校正。凡例はREADME.mdを参照' % FETCH_DATE)
        for koma, side, tp, lines, p, flag in pl:
            hashira = ' '.join(p['hashira'])
            pagenum = ' '.join(p['pagenum'])
            for h in p['hashira']:
                hashira_all[h] += 1
            if w:
                inner = tp - w['p1'] + 1
                if flag == 'orphan' or inner < 1:
                    marker = '【%s コマ%03d%s 通p.%d｜%sp.—' % (vcode, koma, '右' if side == 'r' else '左', tp, title)
                else:
                    marker = '【%s コマ%03d%s 通p.%d｜%sp.%d' % (vcode, koma, '右' if side == 'r' else '左', tp, title, inner)
            else:
                marker = '【%s コマ%03d%s 通p.%d' % (vcode, koma, '右' if side == 'r' else '左', tp)
            if pagenum:
                marker += ' 柱頁:%s' % pagenum
            if hashira:
                marker += ' 柱:%s' % hashira
            if flag == 'dup':
                marker += ' 同頁別文献あり(境界未確定)'
                shared = 'dup'
            elif flag == 'split':
                marker += ' 同頁別文献あり(見出しで分割)'
                shared = shared or 'split'
            elif flag == 'cut':
                marker += ' 同頁別文献あり(指定の行で分割)'
                shared = shared or 'cut'
            elif flag == 'orphan':
                marker += ' Manifest範囲外(隣接文献に付与)'
            if koma in dups:
                marker += ' 重複コマ(コマ%dと同一見開き)につき本文省略' % dups[koma]
                out.append(marker + '】')
                continue
            marker += '】'
            out.append(marker)
            if p.get('band_method') == 'prior':
                prior += 1
            if p.get('band_method') == 'check':
                check += 1
            if not lines:
                out.append('〔この頁に、この文献の行なし（分割の指定による）〕' if flag == 'cut' else '〔本文なし（NDLOCR出力なし）〕')
            for l in lines:
                out.append(l)
                n_lines += 1
                n_cjk += sum(1 for ch in l if CJK.match(ch))
                n_geta += l.count('〓')
                n_wari += l.count('（')
                cand_lines.append((koma, side, l))
        with open(os.path.join(outdir, fname), 'w', encoding='utf-8', newline='\n') as f:
            f.write('\n'.join(out) + '\n')
        # text_type
        alltext = ''.join(l for _, _, _, lines, _, _ in pl for l in lines)
        kana_ratio = len(KANA.findall(alltext)) / max(n_cjk, 1)
        if text_type_vol:
            tt = text_type_vol
        else:
            tt = '漢文' if kana_ratio < 0.2 else '和文〔仮名率による機械判定〕'
        # 幻覚行の検出：数字・英字・% は全文献、6字以上の片仮名連続は漢文文献のみ
        for koma, side, l in cand_lines:
            if HALLU_NUM.search(l) or (tt == '漢文' and HALLU_KATA.search(l)):
                notes['hallu'].append((pid, vcode, fid, '%d%s' % (koma, side), l[:60]))
        row = {
            'id': fid, 'file': fname, 'vol': volname, 'ndl_pid': pid, 'seq': seq,
            'kind': 'front' if key == 'front' else ('back' if key == 'back' else 'work'),
            'title': title, 'title_as_printed': hashira_all.most_common(1)[0][0] if hashira_all else '',
            'author_as_printed': AUTHORS.get(fid, ''), 'work_id': '', 'part': '', 'bu': '', 'sect': '', 'era': '', 'range': '',
            'text_type': tt, 'kana_ratio': '%.3f' % kana_ratio, 'taisho_no': '',
            'page_start': w['p1'] if w else (pl[0][2] if pl else ''), 'page_end': w['p2'] if w else (pl[-1][2] if pl else ''),
            'koma_start': ('%d%s' % (pl[0][0], pl[0][1])) if pl else '', 'koma_end': ('%d%s' % (pl[-1][0], pl[-1][1])) if pl else '',
            'n_pages': len(pl), 'n_lines': n_lines, 'n_cjk_chars': n_cjk, 'n_geta': n_geta, 'n_warichu_blocks': n_wari,
            'band_prior_pages': prior, 'band_check_pages': check, 'same_page_flag': shared,
            'proof_status': 'unproofed', 'ndlocr_fetched': FETCH_DATE,
            'manifest_canvas_match': ('' if not w else ('yes' if (w['canvas'] is not None and koma_p(w['p1'])[0] == w['canvas']) else ('off-by-1' if (w['canvas'] is not None and abs(koma_p(w['p1'])[0] - w['canvas']) <= 1) else 'no'))),
            'note': '', 'source': 'NDLOCR',
        }
        if w and w.get('fix'):
            row['note'] = w['fix']
        if key == 'front':
            row['note'] = '本文の前にある頁（扉・目次等。OCR誤認識が多い）'
        if key == 'back':
            row['note'] = '本文の後にある頁（奥付等）'
        catalog_rows.append(row)

    write_work(0, 'front', '%s 前付（扉・目次等）' % volname, None)
    for i, w in enumerate(works, 1):
        write_work(i, i - 1, w['title'], w)
    write_work(999, 'back', '%s 奥付等' % volname, None)

    # notes: page_map, geta_by_page, band
    for koma, side, tp, p in pages:
        here = [i + 1 for i, w in enumerate(works) if w['p1'] <= tp <= w['p2']]
        notes['page_map'].append((pid, vcode, koma, side, tp, ' '.join('%s_%03d' % (vcode, i) for i in here) or ('000' if tp < first_p else '999'),
                                  ' '.join(p['hashira']), ' '.join(p['pagenum']), p.get('band_method') or ''))
        g = sum(l.count('〓') for l in p['lines'])
        if g:
            notes['geta'].append((pid, vcode, koma, side, tp, g))
        if p.get('band_method') in ('prior', 'check', 'single'):
            notes['band'].append((pid, vcode, koma, side, p.get('band_method'), p['n_main'], p['n_warichu']))
    hashira_runs(pid, vcode, frames, notes)
    notes['vol_summary'].append((pid, vcode, label, n_koma, n_canvas, len(works), c, cnt, tot, match, '%.3f' % rate))
    return c, rate


def hashira_runs(pid, vcode, frames, notes):
    """柱の文献名（正規化）が変わる箇所を notes/hashira_runs.tsv に出す。戻り値は (正規化柱, 頁数) の一覧。"""
    runs = []
    prev = None
    for fr in frames:
        for side in ('r', 'l'):
            p = fr['pages'][side]
            h = ' '.join(p['hashira'])
            hn = re.sub(r'[上中下卷巻第一二三四五六七八九十〇]+$', '', norm_kanji(h))
            if not hn:
                continue
            if prev is not None and (hn == prev[0] or title_sim(hn, prev[0]) >= 0.7):
                prev[3] += 1
                continue
            prev = [hn, h, '%d%s' % (fr['koma'], side), 1]
            runs.append(prev)
    for hn, h, start, n in runs:
        notes['hashira_runs'].append((pid, vcode, start, h, n))
    return runs


def build_volume_nostructures(pid, pidrow, frames, label, n_canvas, voln, vcode, volname, text_type_vol,
                              outdir, catalog_rows, notes, dups=None):
    dups = dups or {}
    """Manifest に structures のない冊：冊全体を1文献として収録する（統括文書 3.4 特殊ケース）。"""
    n_koma = len(frames)
    title = re.sub(r'^第\d+巻\s*', '', unicodedata.normalize('NFKC', pidrow['巻次表記(NDL)'])).strip()
    hashira_all = Counter()
    for fr in frames:
        for side in ('r', 'l'):
            for h in fr['pages'][side]['hashira']:
                hashira_all[h] += 1
    if not title or re.fullmatch(r'\d+', title):
        title = (hashira_all.most_common(1)[0][0] if hashira_all else '') + '〔柱の最頻値。Manifest目次なし〕'
    runs = hashira_runs(pid, vcode, frames, notes)
    distinct = [r for r in runs if r[3] >= 4]
    names = Counter(r[0] for r in distinct)
    notes['gigi'].append((pid, vcode, '', 'Manifest に目次（structures）なし：冊全体を1文献 %s_001 として収録。'
                          '文献単位の分割は冊目次OCR（コマ3〜5）と柱で要確認' % vcode))
    if len(names) > 1:
        notes['gigi'].append((pid, vcode, '', '柱の文献名が複数（%s）：複数文献の可能性' % '／'.join(list(names)[:8])))
    os.makedirs(os.path.join(outdir, 'texts'), exist_ok=True)
    fid = '%s_001' % vcode
    fname = 'texts/%s.txt' % fid
    out = ['# 大日本仏教全書 %s [%s] %s' % (volname, fid, title),
           '# 底本：仏書刊行会編『大日本仏教全書』%s（1912–22）冊全体｜NDLデジタルコレクション pid %s（Manifest に目次データなし。文献単位の分割は未実施）' % (volname, pid),
           '# 本文：NDLOCR（次世代デジタルライブラリー、%s取得）未校正。凡例はREADME.mdを参照' % FETCH_DATE]
    n_lines = n_cjk = n_geta = n_wari = prior = check = 0
    cand = []
    alltext = []
    for fr in frames:
        for side in ('r', 'l'):
            p = fr['pages'][side]
            koma = fr['koma']
            marker = '【%s コマ%03d%s 通p.—' % (vcode, koma, '右' if side == 'r' else '左')
            if p['pagenum']:
                marker += ' 柱頁:%s' % ' '.join(p['pagenum'])
            if p['hashira']:
                marker += ' 柱:%s' % ' '.join(p['hashira'])
            if koma in dups:
                out.append(marker + ' 重複コマ(コマ%dと同一見開き)につき本文省略】' % dups[koma])
                continue
            out.append(marker + '】')
            if p.get('band_method') == 'prior':
                prior += 1
            if p.get('band_method') == 'check':
                check += 1
            if not p['lines']:
                out.append('〔本文なし（NDLOCR出力なし）〕')
            for l in p['lines']:
                out.append(l)
                n_lines += 1
                n_cjk += sum(1 for ch in l if CJK.match(ch))
                n_geta += l.count('〓')
                n_wari += l.count('（')
                cand.append((koma, side, l))
                alltext.append(l)
            g = sum(l.count('〓') for l in p['lines'])
            if g:
                notes['geta'].append((pid, vcode, koma, side, '', g))
            if p.get('band_method') in ('prior', 'check', 'single'):
                notes['band'].append((pid, vcode, koma, side, p.get('band_method'), p['n_main'], p['n_warichu']))
            notes['page_map'].append((pid, vcode, koma, side, '', fid, ' '.join(p['hashira']), ' '.join(p['pagenum']), p.get('band_method') or ''))
    with open(os.path.join(outdir, fname), 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(out) + '\n')
    txt = ''.join(alltext)
    kana_ratio = len(KANA.findall(txt)) / max(n_cjk, 1)
    tt = text_type_vol or ('漢文' if kana_ratio < 0.2 else '和文〔仮名率による機械判定〕')
    for koma, side, l in cand:
        if HALLU_NUM.search(l) or (tt == '漢文' and HALLU_KATA.search(l)):
            notes['hallu'].append((pid, vcode, fid, '%d%s' % (koma, side), l[:60]))
    catalog_rows.append({
        'id': fid, 'file': fname, 'vol': volname, 'ndl_pid': pid, 'seq': 1, 'kind': 'work', 'title': title,
        'title_as_printed': hashira_all.most_common(1)[0][0] if hashira_all else '', 'author_as_printed': AUTHORS.get(fid, ''),
        'work_id': '', 'part': '', 'bu': '', 'sect': '', 'era': '', 'range': '', 'text_type': tt,
        'kana_ratio': '%.3f' % kana_ratio, 'taisho_no': '', 'page_start': '', 'page_end': '',
        'koma_start': '%dr' % frames[0]['koma'], 'koma_end': '%dl' % frames[-1]['koma'], 'n_pages': 2 * n_koma,
        'n_lines': n_lines, 'n_cjk_chars': n_cjk, 'n_geta': n_geta, 'n_warichu_blocks': n_wari,
        'band_prior_pages': prior, 'band_check_pages': check, 'same_page_flag': '', 'proof_status': 'unproofed',
        'ndlocr_fetched': FETCH_DATE, 'manifest_canvas_match': '',
        'note': 'Manifest に目次データなし。冊全体を1文献として収録（文献単位の分割は要確認）', 'source': 'NDLOCR'})
    if n_koma != n_canvas:
        notes['missing_koma'].append((pid, vcode, n_koma, n_canvas, 'コマ数と Manifest の canvas 数が食い違う'))
    notes['vol_summary'].append((pid, vcode, label, n_koma, n_canvas, 0, '', '', '', '', ''))
    return None, 0.0


CATALOG_COLS = ['id', 'file', 'vol', 'ndl_pid', 'seq', 'kind', 'title', 'title_as_printed', 'author_as_printed',
                'work_id', 'part', 'bu', 'sect', 'era', 'range', 'text_type', 'kana_ratio', 'taisho_no', 'page_start', 'page_end',
                'koma_start', 'koma_end', 'n_pages', 'n_lines', 'n_cjk_chars', 'n_geta', 'n_warichu_blocks',
                'band_prior_pages', 'band_check_pages', 'same_page_flag', 'proof_status', 'ndlocr_fetched',
                'manifest_canvas_match', 'note', 'source']

NOTE_FILES = {
    'page_map': ('page_map.tsv', ['pid', 'vol', 'koma', 'side', 'page', 'work_ids', 'hashira', 'pagenum', 'band_method']),
    'geta': ('geta_by_page.tsv', ['pid', 'vol', 'koma', 'side', 'page', 'n_geta']),
    'band': ('band_notes.tsv', ['pid', 'vol', 'koma', 'side', 'band_method', 'n_main', 'n_warichu']),
    'same_page': ('same_page_works.tsv', ['pid', 'vol', 'koma_side', 'page', 'works', 'treatment']),
    'hallu': ('hallucination_lines.tsv', ['pid', 'vol', 'file', 'koma_side', 'line_head']),
    'gigi': ('gigi_list.tsv', ['pid', 'vol', 'koma_side', 'issue']),
    'missing_koma': ('missing_koma.tsv', ['pid', 'vol', 'n_koma_files', 'n_canvas', 'issue']),
    'dup_cand': ('duplicate_koma_candidates.tsv', ['pid', 'vol', 'koma', 'same_as_candidate', 'similarity']),
    'c_switch': ('c_switch_candidates.tsv', ['pid', 'vol', 'koma', 'c_before', 'c_after', 'evidence']),
    'hashira_runs': ('hashira_runs.tsv', ['pid', 'vol', 'start_koma_side', 'hashira', 'n_pages']),
    'vol_summary': ('vol_summary.tsv', ['pid', 'vol', 'manifest_label', 'n_koma', 'n_canvas', 'n_works', 'c', 'c_votes', 'c_votes_total', 'canvas_match', 'match_rate']),
}


def main():
    if len(sys.argv) < 5:
        print(__doc__, file=sys.stderr)
        sys.exit(1)
    pidtable, workdir, manidir, outdir = sys.argv[1:5]
    pids = sys.argv[5:] or sorted(f[:-5] for f in os.listdir(workdir) if f.endswith('.json'))
    tbl = load_pid_table(pidtable)
    overrides = load_overrides(pidtable)
    dups = load_duplicates(pidtable)
    manual = load_manual_notes(pidtable)
    movs = load_manifest_overrides(pidtable)
    AUTHORS.update(load_authors(pidtable))
    CUTS.update(load_cuts(pidtable))
    notes = defaultdict(list)
    catalog_rows = []
    for pid in pids:
        if pid not in tbl:
            print('pid表にない pid:', pid, file=sys.stderr)
            continue
        c, rate = build_volume(pid, tbl[pid], workdir, manidir, outdir, catalog_rows, notes, overrides.get(pid, ()), dups.get(pid, {}), manual.get(pid, ()), movs.get(pid, ()))
        if c is None:
            print('%s %s Manifest目次なし：冊全体を1文献として収録' % (pid, tbl[pid]['巻']))
        else:
            print('%s %s c=%d canvas一致率=%.3f' % (pid, tbl[pid]['巻'], c, rate))
    # catalog（既存行の置換）
    cpath = os.path.join(outdir, 'catalog.csv')
    old = []
    if os.path.exists(cpath):
        with open(cpath, encoding='utf-8', newline='') as f:
            old = [r for r in csv.DictReader(f) if r['ndl_pid'] not in pids]
    rows = old + catalog_rows
    rows.sort(key=lambda r: (int(re.search(r'\d+', r['vol']).group(0)), int(r['seq'])))
    with open(cpath, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=CATALOG_COLS, lineterminator='\n')
        w.writeheader()
        for r in rows:
            w.writerow(r)
    # notes（追記型：既存ファイルの当該 pid 行を除いて書き直す）
    ndir = os.path.join(outdir, 'notes')
    os.makedirs(ndir, exist_ok=True)
    for key, (fname, cols) in NOTE_FILES.items():
        path = os.path.join(ndir, fname)
        keep = []
        if os.path.exists(path):
            with open(path, encoding='utf-8', newline='') as f:
                rd = csv.reader(f, delimiter='\t')
                next(rd, None)
                keep = [row for row in rd if row and row[0] not in pids]
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write('\t'.join(cols) + '\n')
            for row in keep + [[str(x) for x in t] for t in notes[key]]:
                f.write('\t'.join(row) + '\n')
    # 新旧の id の対応表（入力の表を、そのまま notes/ に書き出す）
    ipath = os.path.join(os.path.dirname(os.path.abspath(pidtable)), 'id_changes.tsv')
    if os.path.exists(ipath):
        with open(ipath, encoding='utf-8', newline='') as f:
            idc = f.read()
        with open(os.path.join(ndir, 'id_changes.tsv'), 'w', encoding='utf-8', newline='') as f:
            f.write(idc)
    print('catalog rows', len(rows))


if __name__ == '__main__':
    main()
