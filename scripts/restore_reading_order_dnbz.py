#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
restore_reading_order_dnbz.py v0.4（2026-12-12、大日本仏教全書用。kukai-texts の restore_reading_order.py を上下二段組に対応させたもの）
NDLOCR（次世代デジタルライブラリー）の文字ブロック座標（.json）から
縦組・見開き・上下二段組の読み順を復元し、頁ごとの本文・割注・頭注・柱・頁番号に分離する。

入力：raw_ndlocr/<pid>/<pid>_NNNNNNN.json（1コマ＝見開き2頁、ブロック配列）
出力：JSON（コマ→右頁・左頁→分類済みブロックと読み順どおりの行）

分類の規則（すべて座標と幅に基づく機械的判定。頁ごとに主文字幅 M を推定する）
  kunten   : 幅 < 0.42M の小ブロック（返り点・送り仮名・記号の断片）→ 本文から除外
  hashira  : 本文領域の外側（小口側の余白）にある幅 < 0.8M のブロック → 柱（書名・巻次）
  pagenum  : 柱と同じ位置にあり内容が漢数字・算用数字のみ → 頁番号
  headnote : 本文上端より上（欄外上部）にあるブロック → 頭注（校異など。この全書では、ほとんどが頁の上の算用数字＝冊内の頁）
             本文上端は、その頁の本文幅のブロックのうち、高さが最大の半分以上あるものの上端。ただし、それが冊の通常の上端
             （本文幅のブロックが8以上ある頁の本文上端の、冊での中央値）より 1.0M を超えて低い頁では、冊の通常の上端を使う
             （上下二段の頁で、上段が短い行だけのとき、上段の行が頭注になるのを防ぐ。v0.4 で加えた規則）。
             その頁でも、算用数字だけのブロックは、冊の通常の上端から 1.5M までにあれば、頁の本文上端による判定のままにする
  warichu  : 幅 0.42M〜0.72M で本文領域内 → 割注（右行→左行の順に読み、（　）で囲む）
  main     : 幅 ≥ 0.72M → 本文の1行（1列）
読み順：右頁→左頁。頁内は上段→下段（上下二段組。段境は頁ごとに検出し、検出できない頁は冊の中央値で代用、
        band_method に detected / prior / single / check を記録）、段内は列（x座標の降順＝右から左）、列内は上から下。
        同一列内で割注は主文と y 座標順に混在させ、隣接する割注ブロック群は右行→左行の順に連結する。
標準ライブラリのみ使用。
"""
import json
import os
import re
import statistics
import sys
from collections import defaultdict

KANSUJI = '〇○一二三四五六七八九十百千'
NUM_RE = re.compile(r'^[〇○一二三四五六七八九十百千0-9０-９\s]+$')
ARABIC_RE = re.compile(r'^[0-9０-９\s]+$')
TOP_SHIFT = 1.0      # 頁の本文上端が、冊の通常の上端よりこの値×M を超えて低い頁では、冊の通常の上端を使う
TOP_NUM_ZONE = 1.5   # 冊の通常の上端からこの値×M までにある算用数字だけのブロックは、頭注の判定を v0.3 のままにする
TOP_MIN_BLOCKS = 8   # 冊の通常の上端を求めるときに使う頁の条件（本文幅のブロックの数）


def kansuji_to_int(s):
    """漢数字（十進位取り・十百千併用）を整数に。失敗時 None。"""
    s = s.strip()
    if not s:
        return None
    if re.fullmatch(r'[0-9０-９]+', s):
        return int(s.translate(str.maketrans('０１２３４５６７８９', '0123456789')))
    if not re.fullmatch(r'[〇○一二三四五六七八九十百千]+', s):
        return None
    digits = {'〇': 0, '○': 0, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5,
              '六': 6, '七': 7, '八': 8, '九': 9}
    # 位取り式（一〇五 等）
    if all(ch in digits for ch in s):
        return int(''.join(str(digits[ch]) for ch in s))
    total = 0
    cur = 0
    for ch in s:
        if ch in digits:
            cur = digits[ch]
        elif ch == '十':
            total += (cur if cur else 1) * 10
            cur = 0
        elif ch == '百':
            total += (cur if cur else 1) * 100
            cur = 0
        elif ch == '千':
            total += (cur if cur else 1) * 1000
            cur = 0
    total += cur
    return total


def dedup(blocks):
    seen = set()
    out = []
    for b in blocks:
        key = (b['xmin'], b['ymin'], b['xmax'], b['ymax'], b['text'])
        if key in seen:
            continue
        seen.add(key)
        out.append(b)
    return out


def load_frame(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    blocks = []
    for b in d:
        t = b.get('contenttext', '')
        if t is None:
            t = ''
        blocks.append({'id': b['id'], 'text': t,
                       'xmin': float(b['xmin']), 'ymin': float(b['ymin']),
                       'xmax': float(b['xmax']), 'ymax': float(b['ymax'])})
    blocks = dedup(blocks)
    for b in blocks:
        b['w'] = b['xmax'] - b['xmin']
        b['h'] = b['ymax'] - b['ymin']
        b['xc'] = (b['xmin'] + b['xmax']) / 2
        b['yc'] = (b['ymin'] + b['ymax']) / 2
    return blocks


def estimate_M(blocks, default):
    """主文字幅（本文列の幅）の推定：高さの大きいブロックの幅の中央値。"""
    if not blocks:
        return default
    hmax = max(b['h'] for b in blocks)
    tall = [b for b in blocks if b['h'] >= 0.6 * hmax and b['w'] >= 40]
    if len(tall) < 3:
        return default
    return statistics.median(b['w'] for b in tall)


def find_split(blocks, W, Mvol):
    """見開きの左右頁の境界 x を推定する。
    本文幅のブロックが x 軸上で被覆しない区間（gap）のうち幅 ≥ 0.3M のものを候補とし、
    事前推定値（両小口の柱ブロックの中点、なければ W/2）に最も近い候補の中点を採る。"""
    prior = W / 2
    lefts = [b for b in blocks if b['xc'] < 0.15 * W and b['w'] < 0.8 * Mvol and b['h'] > 2 * b['w']]
    rights = [b for b in blocks if b['xc'] > 0.85 * W and b['w'] < 0.8 * Mvol and b['h'] > 2 * b['w']]
    if lefts and rights:
        prior = (min(b['xmin'] for b in lefts) + max(b['xmax'] for b in rights)) / 2
    mains = [b for b in blocks if b['w'] >= 0.7 * Mvol]
    if not mains:
        return prior
    iv = sorted((b['xmin'], b['xmax']) for b in mains)
    gaps = []
    cur_end = 0.0
    for a, c in iv:
        if a > cur_end:
            gaps.append((cur_end, a))
        cur_end = max(cur_end, c)
    if cur_end < W:
        gaps.append((cur_end, W))
    cand = [g for g in gaps if (g[1] - g[0]) >= 0.3 * Mvol and g[1] > 0.3 * W and g[0] < 0.7 * W]
    if not cand:
        return prior
    # prior を含む候補があればそれを優先
    for g in cand:
        if g[0] <= prior <= g[1]:
            return prior
    g = min(cand, key=lambda g: abs((g[0] + g[1]) / 2 - prior))
    return (g[0] + g[1]) / 2


def page_top(blocks, M):
    """頁の本文上端（本文幅のブロックのうち、高さが最大の半分以上あるものの上端）と、本文幅のブロックの数。"""
    main_like = [b for b in blocks if b['w'] >= 0.72 * M]
    if not main_like:
        return None, 0
    hmax = max(b['h'] for b in main_like)
    tall_main = [b for b in main_like if b['h'] >= 0.5 * hmax]
    top_y = min(b['ymin'] for b in tall_main) if tall_main else min(b['ymin'] for b in main_like)
    return top_y, len(main_like)


def classify_page(blocks, W, side, Mvol, top_vol=None):
    """1頁分のブロックを分類する。side は 'r' / 'l'。top_vol は冊の通常の本文上端（None なら使わない）。"""
    M = estimate_M(blocks, Mvol)
    main_like = [b for b in blocks if b['w'] >= 0.72 * M]
    if main_like:
        left_edge = min(b['xmin'] for b in main_like)
        right_edge = max(b['xmax'] for b in main_like)
        hmax = max(b['h'] for b in main_like)
        tall_main = [b for b in main_like if b['h'] >= 0.5 * hmax]
        top_y = min(b['ymin'] for b in tall_main) if tall_main else min(b['ymin'] for b in main_like)
        top_page = top_y
        # 上段が短い行だけの頁では、頁の本文上端が下段の頭になる。冊の通常の上端より大きく低いときは、冊の上端を使う
        if top_vol is not None and top_y > top_vol + TOP_SHIFT * M:
            top_y = top_vol
    else:
        left_edge = right_edge = None
        top_y = None
        top_page = None
    out = []
    for b in blocks:
        t = b['text'].strip()
        w = b['w']
        cat = None
        if not t:
            cat = 'empty'
        elif w < 0.42 * M:
            cat = 'kunten'
        else:
            in_margin = False
            if left_edge is not None:
                if side == 'l' and b['xc'] < left_edge - 0.2 * M and w < 0.8 * M:
                    in_margin = True
                if side == 'r' and b['xc'] > right_edge + 0.2 * M and w < 0.8 * M:
                    in_margin = True
                # 反対側（ノド側）にはみ出た小ブロックも余白扱い
                if side == 'l' and b['xc'] > right_edge + 0.2 * M and w < 0.8 * M:
                    in_margin = True
                if side == 'r' and b['xc'] < left_edge - 0.2 * M and w < 0.8 * M:
                    in_margin = True
            else:
                if (b['xc'] < 0.13 * W or b['xc'] > 0.87 * W) and w < 0.8 * M:
                    in_margin = True
            if in_margin:
                cat = 'pagenum' if NUM_RE.match(t) else 'hashira'
            elif top_y is not None and b['ymax'] <= top_y + 0.25 * M and b['yc'] < top_y:
                cat = 'headnote'
            elif (top_y is not None and top_y != top_page and ARABIC_RE.match(t)
                  and b['ymax'] <= top_y + TOP_NUM_ZONE * M
                  and b['ymax'] <= top_page + 0.25 * M and b['yc'] < top_page):
                cat = 'headnote'      # 頁の上の算用数字（冊内の頁）。頁が下にずれていても本文に入れない
            elif w >= 0.72 * M:
                cat = 'main'
            elif w < 0.6 * M:
                cat = 'warichu'
            else:
                # 0.6M〜0.72M：同じ列幅の中に相方（割注のもう一行）があれば割注、なければ本文（偈頌の短行など）
                partner = False
                for o in blocks:
                    if o is b or o['w'] >= 0.72 * M or o['w'] < 0.3 * M:
                        continue
                    ov = min(o['ymax'], b['ymax']) - max(o['ymin'], b['ymin'])
                    if abs(o['xc'] - b['xc']) < 0.6 * M and ov > 0.3 * min(o['h'], b['h']):
                        partner = True
                        break
                cat = 'warichu' if partner else 'main'
        b['cat'] = cat
        out.append(b)
    return out, M


def find_band_split(blocks, M):
    """上下二段組の段境 y を推定する。本文ブロックが y 軸上で被覆しない区間のうち、
    頁の中央付近（本文領域の 0.3〜0.7）にあり幅 ≥ 0.3M のものを段境とする。なければ None（一段組）。"""
    mains = [b for b in blocks if b['cat'] in ('main', 'warichu')]
    if len(mains) < 4:
        return None
    top = min(b['ymin'] for b in mains)
    bot = max(b['ymax'] for b in mains)
    iv = sorted((b['ymin'], b['ymax']) for b in mains)
    gaps = []
    cur_end = top
    for a, c in iv:
        if a > cur_end:
            gaps.append((cur_end, a))
        cur_end = max(cur_end, c)
    cand = [g for g in gaps if (g[1] - g[0]) >= 0.12 * M
            and g[0] > top + 0.3 * (bot - top) and g[1] < top + 0.7 * (bot - top)]
    if not cand:
        return None
    g = max(cand, key=lambda g: g[1] - g[0])
    return (g[0] + g[1]) / 2


def order_page(blocks, M, prior=None):
    """分類済みブロックから読み順の行を作る。二段組なら上段（右→左）→下段（右→左）。
    段境が検出できない頁は、冊全体の段境の中央値 prior を用いる（prior を跨ぐ本文ブロックが
    2 個以下のとき）。"""
    ysplit = find_band_split(blocks, M)
    method = 'detected' if ysplit is not None else 'single'
    if ysplit is None and prior is not None:
        mains = [b for b in blocks if b['cat'] == 'main']
        strad = [b for b in mains if b['ymin'] < prior - 0.5 * M and b['ymax'] > prior + 0.5 * M]
        if len(mains) >= 8:
            if len(strad) <= 2:
                ysplit = prior
                method = 'prior'          # 段境を冊の中央値で代用（notes に頁一覧を残す）
            else:
                method = 'check'          # 段境を跨ぐ本文ブロックが3個以上：一段として処理し要確認に回す
    if ysplit is None:
        return order_band(blocks, M), 1, None, method
    upper = [b for b in blocks if b['yc'] < ysplit]
    lower = [b for b in blocks if b['yc'] >= ysplit]
    return order_band(upper, M) + order_band(lower, M), 2, ysplit, method


def order_band(blocks, M):
    """一段分の分類済みブロックから読み順の行を作る。"""
    mains = [b for b in blocks if b['cat'] == 'main']
    wari = [b for b in blocks if b['cat'] == 'warichu']
    # 列のクラスタリング（x中心の近さ）
    clusters = []
    for b in sorted(mains, key=lambda b: -b['xc']):
        for c in clusters:
            if abs(c['xc'] - b['xc']) < 0.5 * M:
                c['items'].append(b)
                n = len(c['items'])
                c['xc'] = (c['xc'] * (n - 1) + b['xc']) / n
                break
        else:
            clusters.append({'xc': b['xc'], 'items': [b]})
    # 割注ブロックを最も重なる列に付ける
    for b in wari:
        best = None
        best_ov = 0.0
        for c in clusters:
            cxmin = min(i['xmin'] for i in c['items'])
            cxmax = max(i['xmax'] for i in c['items'])
            ov = min(cxmax, b['xmax']) - max(cxmin, b['xmin'])
            if ov > best_ov:
                best_ov, best = ov, c
        if best is not None and best_ov >= 0.3 * b['w']:
            best['items'].append(b)
        else:
            clusters.append({'xc': b['xc'], 'items': [b], 'solo_wari': True})
    clusters.sort(key=lambda c: -c['xc'])
    lines = []
    for c in clusters:
        items = sorted(c['items'], key=lambda b: b['ymin'])
        parts = []
        i = 0
        while i < len(items):
            b = items[i]
            if b['cat'] == 'main':
                parts.append(b['text'].strip())
                i += 1
                continue
            # 連続する割注ブロック群
            grp = []
            while i < len(items) and items[i]['cat'] == 'warichu':
                grp.append(items[i])
                i += 1
            gxc = statistics.mean(g['xc'] for g in grp)
            if len(grp) >= 2 and (max(g['xc'] for g in grp) - min(g['xc'] for g in grp)) > 0.25 * M:
                right = sorted([g for g in grp if g['xc'] >= gxc], key=lambda g: g['ymin'])
                left = sorted([g for g in grp if g['xc'] < gxc], key=lambda g: g['ymin'])
                txt = ''.join(g['text'].strip() for g in right) + ''.join(g['text'].strip() for g in left)
            else:
                txt = ''.join(g['text'].strip() for g in grp)
            parts.append('（' + txt + '）')
        line = ''.join(parts)
        if line:
            lines.append(line)
    return lines


def group_headnotes(hn, M):
    """頭注ブロックを右から左へ並べ、x方向に隣接するブロックを1件の注にまとめる。"""
    notes = []
    cur = []
    prev = None
    for b in sorted(hn, key=lambda b: -b['xc']):
        if prev is not None and (prev['xmin'] - b['xmax']) > 0.5 * M:
            notes.append(''.join(x['text'].strip() for x in cur))
            cur = []
        cur.append(b)
        prev = b
    if cur:
        notes.append(''.join(x['text'].strip() for x in cur))
    return notes


def process_frame(path, Wvol, Mvol, prior=None, top_vol=None):
    blocks = load_frame(path)
    result = {'file': os.path.basename(path), 'pages': {}}
    if not blocks:
        result['empty'] = True
        for side in ('r', 'l'):
            result['pages'][side] = {'lines': [], 'hashira': [], 'pagenum': [], 'headnotes': [],
                                     'n_main': 0, 'n_warichu': 0, 'n_kunten': 0, 'M': None}
        return result
    W = max(max(b['xmax'] for b in blocks), 0.9 * Wvol)
    split = find_split(blocks, W, Mvol)
    result['W'] = W
    result['split'] = split
    for side in ('r', 'l'):
        pb = [b for b in blocks if (b['xc'] >= split) == (side == 'r')]
        cls, M = classify_page(pb, W, side, Mvol, top_vol)
        lines, nband, ysplit, method = order_page(cls, M, prior)
        hashira = [b['text'].strip() for b in sorted(cls, key=lambda b: b['ymin']) if b['cat'] == 'hashira']
        pagenum = [b['text'].strip() for b in cls if b['cat'] == 'pagenum']
        headnotes = group_headnotes([b for b in cls if b['cat'] == 'headnote'], M)
        result['pages'][side] = {
            'lines': lines, 'hashira': hashira, 'pagenum': pagenum, 'headnotes': headnotes,
            'n_main': sum(1 for b in cls if b['cat'] == 'main'),
            'n_warichu': sum(1 for b in cls if b['cat'] == 'warichu'),
            'n_kunten': sum(1 for b in cls if b['cat'] == 'kunten'),
            'M': M, 'n_band': nband, 'ysplit': ysplit, 'band_method': method,
        }
    return result


def volume_params(json_files):
    Ws = []
    widths = []
    for p in json_files:
        bl = load_frame(p)
        if not bl:
            continue
        Ws.append(max(b['xmax'] for b in bl))
        hmax = max(b['h'] for b in bl)
        widths += [b['w'] for b in bl if b['h'] >= 0.6 * hmax and b['w'] >= 40]
    Wvol = statistics.median(Ws) if Ws else 3000.0
    Mvol = statistics.median(widths) if widths else 90.0
    return Wvol, Mvol


def volume_top(json_files, Wvol, Mvol):
    """冊の通常の本文上端：本文幅のブロックが TOP_MIN_BLOCKS 以上ある頁の、本文上端の中央値。該当の頁がなければ None。"""
    tops = []
    for p in json_files:
        blocks = load_frame(p)
        if not blocks:
            continue
        W = max(max(b['xmax'] for b in blocks), 0.9 * Wvol)
        split = find_split(blocks, W, Mvol)
        for side in ('r', 'l'):
            pb = [b for b in blocks if (b['xc'] >= split) == (side == 'r')]
            top_y, n_main_like = page_top(pb, estimate_M(pb, Mvol))
            if n_main_like >= TOP_MIN_BLOCKS:
                tops.append(top_y)
    return statistics.median(tops) if tops else None


def process_volume(pid_dir):
    pid = os.path.basename(pid_dir.rstrip('/'))
    files = sorted(f for f in os.listdir(pid_dir) if re.fullmatch(pid + r'_\d{7}\.json', f))
    paths = [os.path.join(pid_dir, f) for f in files]
    Wvol, Mvol = volume_params(paths)
    top_vol = volume_top(paths, Wvol, Mvol)
    # 1回目：段境を検出できた頁から冊全体の段境の中央値（prior）を求める
    ys = []
    for p in paths:
        r = process_frame(p, Wvol, Mvol, None, top_vol)
        for side in ('r', 'l'):
            y = r['pages'][side].get('ysplit')
            if y is not None:
                ys.append(y)
    prior = statistics.median(ys) if len(ys) >= 10 else None
    frames = []
    for p in paths:
        r = process_frame(p, Wvol, Mvol, prior, top_vol)
        r['koma'] = int(re.search(r'_(\d{7})\.json$', p).group(1))
        frames.append(r)
    return {'pid': pid, 'Wvol': Wvol, 'Mvol': Mvol, 'band_prior': prior, 'top_vol': top_vol, 'frames': frames}


def write_band_notes(res, path):
    """段境処理の頁一覧（prior／check／single）を TSV で書き出す。"""
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('pid\tkoma\tside\tband_method\tn_main\tn_warichu\n')
        for fr in res['frames']:
            for side in ('r', 'l'):
                p = fr['pages'][side]
                m = p.get('band_method')
                if m in ('prior', 'check', 'single'):
                    f.write('%s\t%d\t%s\t%s\t%d\t%d\n' % (res['pid'], fr['koma'], side, m, p['n_main'], p['n_warichu']))


def main():
    if len(sys.argv) < 3:
        print('usage: restore_reading_order_dnbz.py <raw_ndlocr/<pid>/> <out.json> [band_notes.tsv]', file=sys.stderr)
        sys.exit(1)
    res = process_volume(sys.argv[1])
    with open(sys.argv[2], 'w', encoding='utf-8', newline='\n') as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    if len(sys.argv) >= 4:
        write_band_notes(res, sys.argv[3])


if __name__ == '__main__':
    main()
