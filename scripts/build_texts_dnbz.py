#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_texts_dnbz.py v0.3（2026-09-12）— 『大日本仏教全書』用の組立スクリプト
restore_reading_order_dnbz.py の出力（work/<pid>.json）と IIIF Manifest（manifests/<pid>.json）から、
texts/（文献単位、頁マーカー付き）・catalog 行・notes を生成する。

使い方：
  python3 build_texts_dnbz.py <pid表.csv> <work/> <manifests/> <出力ディレクトリ> [pid ...]
  pid を省略すると work/ にある全冊を処理する。出力ディレクトリに texts/・notes/・catalog.csv を書く
  （既存の catalog.csv があれば同じ pid の行を置き換えて追記する）。

方式（統括文書 sagyo_tokatsu_dnbz v1 第2・5章）
  - 文献の一次典拠＝Manifest の structures（label「文献名/開始p〜終了p」、canvases[0]＝開始コマ）
  - 頁↔コマ：通し頁 = 2×コマ + c + (左頁なら1)。c は柱の頁番号（文献内頁）と文献開始頁から多数決で推定し、
    Manifest の開始canvas との一致率で検算する
  - 同一頁に複数文献：頁内の見出し行（Manifest 文献名との類似）で切る。見つからなければ両文献に重複収録し
    notes/same_page_works.tsv に「頁内境界未確定」を記す
  - text_type：第1・2巻=表組、第151〜160巻=図像、他は仮名率（仮名字数／漢字字数）0.2以上を和文〔機械判定〕、未満を漢文
  - 幻覚行の検出：算用数字・%・英字を含む行（全文献）、6字以上の片仮名連続を含む行（漢文文献のみ）を
    notes/hallucination_lines.tsv に出す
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
        mm = re.match(r'(.*?)/(\d+)p(?:〜(\d+)p)?$', lab)
        if mm:
            works.append({'title': re.sub(r'^[一（\(]\s*[）\)]?\s*', '', mm.group(1).strip()) or mm.group(1).strip(), 'p1': int(mm.group(2)),
                          'p2': int(mm.group(3) or mm.group(2)), 'canvas': k, 'label': lab})
        else:
            others.append({'title': lab, 'canvas': k})
    works.sort(key=lambda w: (w['p1'], w['p2']))
    return m.get('label', ''), n_canvas, works, others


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


def build_volume(pid, pidrow, workdir, manidir, outdir, catalog_rows, notes):
    r = json.load(open(os.path.join(workdir, pid + '.json'), encoding='utf-8'))
    frames = sorted(r['frames'], key=lambda f: f['koma'])
    label, n_canvas, works, others = parse_manifest(os.path.join(manidir, pid + '.json'))
    voln, vcode = vol_code(pidrow['巻'])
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

    c, cnt, tot = fit_offset(frames, works)
    if c is None:
        c = -8  # 既定値（パイロットの最頻値）。要確認に落とす
        notes['gigi'].append((pid, vcode, '', '柱の頁番号が取れず c を推定できない（既定値 -8 を使用）'))
    match = sum(1 for w in works if w['canvas'] is not None and koma_of(w['p1'], c)[0] == w['canvas'])
    rate = match / len(works) if works else 0.0
    if works and rate < 0.9:
        notes['gigi'].append((pid, vcode, '', 'Manifest 開始canvas との一致率 %.2f（c=%d）' % (rate, c)))

    # 頁→文献の割り当て
    pages = []  # (koma, side, 通p, page-dict)
    for fr in frames:
        for side in ('r', 'l'):
            tp = 2 * fr['koma'] + c + (1 if side == 'l' else 0)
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
            work_pages['gap'].append((koma, side, tp, lines, p, ''))
            notes['gigi'].append((pid, vcode, '%d%s' % (koma, side), '通し頁 %d がどの文献の範囲にも入らない' % tp))
            continue
        if len(here) == 1:
            work_pages[here[0]].append((koma, side, tp, lines, p, ''))
            continue
        # 同一頁に複数文献：先頭の文献以外について見出し行を探す
        cut = [0]
        ok = True
        for i in here[1:]:
            h = find_heading(lines, works[i]['title'])
            if h is None or h < cut[-1]:
                ok = False
                break
            cut.append(h)
        if ok and len(cut) == len(here):
            cut.append(len(lines))
            for j, i in enumerate(here):
                work_pages[i].append((koma, side, tp, lines[cut[j]:cut[j + 1]], p, 'split'))
            notes['same_page'].append((pid, vcode, '%d%s' % (koma, side), tp,
                                       '／'.join(works[i]['title'] for i in here), '見出し行で分割'))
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
                          '%d%s' % koma_of(w['p1'], c), '%d%s' % koma_of(w['p2'], c)))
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
            marker += '】'
            out.append(marker)
            if p.get('band_method') == 'prior':
                prior += 1
            if p.get('band_method') == 'check':
                check += 1
            if not lines:
                out.append('〔本文なし（NDLOCR出力なし）〕')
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
            'author_as_printed': '', 'work_id': '', 'part': '', 'bu': '', 'sect': '', 'era': '', 'range': '',
            'text_type': tt, 'kana_ratio': '%.3f' % kana_ratio, 'taisho_no': '',
            'page_start': w['p1'] if w else (pl[0][2] if pl else ''), 'page_end': w['p2'] if w else (pl[-1][2] if pl else ''),
            'koma_start': ('%d%s' % (pl[0][0], pl[0][1])) if pl else '', 'koma_end': ('%d%s' % (pl[-1][0], pl[-1][1])) if pl else '',
            'n_pages': len(pl), 'n_lines': n_lines, 'n_cjk_chars': n_cjk, 'n_geta': n_geta, 'n_warichu_blocks': n_wari,
            'band_prior_pages': prior, 'band_check_pages': check, 'same_page_flag': shared,
            'proof_status': 'unproofed', 'ndlocr_fetched': FETCH_DATE,
            'manifest_canvas_match': ('' if not w else ('yes' if (w['canvas'] is not None and koma_of(w['p1'], c)[0] == w['canvas']) else 'no')),
            'note': '', 'source': 'NDLOCR',
        }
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
    notes['vol_summary'].append((pid, vcode, label, n_koma, n_canvas, len(works), c, cnt, tot, match, '%.3f' % rate))
    return c, rate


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
    'vol_summary': ('vol_summary.tsv', ['pid', 'vol', 'manifest_label', 'n_koma', 'n_canvas', 'n_works', 'c', 'c_votes', 'c_votes_total', 'canvas_match', 'match_rate']),
}


def main():
    if len(sys.argv) < 5:
        print(__doc__, file=sys.stderr)
        sys.exit(1)
    pidtable, workdir, manidir, outdir = sys.argv[1:5]
    pids = sys.argv[5:] or sorted(f[:-5] for f in os.listdir(workdir) if f.endswith('.json'))
    tbl = load_pid_table(pidtable)
    notes = defaultdict(list)
    catalog_rows = []
    for pid in pids:
        if pid not in tbl:
            print('pid表にない pid:', pid, file=sys.stderr)
            continue
        c, rate = build_volume(pid, tbl[pid], workdir, manidir, outdir, catalog_rows, notes)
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
    print('catalog rows', len(rows))


if __name__ == '__main__':
    main()
