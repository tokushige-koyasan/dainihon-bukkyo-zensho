#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_iiif_manifests_dnbz_v1_2026-09-12.py
大日本仏教全書（仏書刊行会版）160冊の IIIF Manifest を NDL デジタルコレクションから順次取得する。

使い方（pid表 dnbz_pid_table_v1_2026-09-12.csv と同じフォルダで）：
    python fetch_iiif_manifests_dnbz_v1_2026-09-12.py
    python fetch_iiif_manifests_dnbz_v1_2026-09-12.py --from 81 --to 120     （巻範囲を限定）

動作：
  - pid表を読み、manifests/<pid>.json が無い冊だけ取得する（中断しても再実行すれば続きから）
  - 1冊ごとに1秒待つ（サーバ負荷への配慮。--interval で変更可）
  - 取得した内容が JSON として読めるかを確認し、読めなければ保存せず manifests/_errors.log に記録
  - 取得結果の一覧を manifests/_fetch_log.tsv に追記（巻・pid・状態・バイト数・日時）
標準ライブラリのみ。Python 3.8 以上。
"""
import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

BASE = 'https://www.dl.ndl.go.jp/api/iiif/{pid}/manifest.json'
UA = 'dnbz-manifest-fetch/1.0 (personal research use; 1 request per second)'


def load_pid_table(path):
    rows = []
    with open(path, encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            rows.append((int(r['巻']), r['pid'].strip()))
    rows.sort()
    return rows


def fetch(pid, timeout=60):
    req = urllib.request.Request(BASE.format(pid=pid), headers={'User-Agent': UA, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--table', default='scripts/pid_table.csv')
    ap.add_argument('--out', default='manifests')
    ap.add_argument('--from', dest='v_from', type=int, default=1)
    ap.add_argument('--to', dest='v_to', type=int, default=160)
    ap.add_argument('--interval', type=float, default=1.0)
    ap.add_argument('--retry', type=int, default=3)
    args = ap.parse_args()

    if not os.path.exists(args.table):
        print('pid表が見つからない:', args.table, file=sys.stderr)
        sys.exit(1)
    os.makedirs(args.out, exist_ok=True)
    log_path = os.path.join(args.out, '_fetch_log.tsv')
    err_path = os.path.join(args.out, '_errors.log')
    if not os.path.exists(log_path):
        with open(log_path, 'w', encoding='utf-8', newline='\n') as f:
            f.write('巻\tpid\t状態\tバイト数\t日時\n')

    rows = [r for r in load_pid_table(args.table) if args.v_from <= r[0] <= args.v_to]
    done = skipped = failed = 0
    for vol, pid in rows:
        dst = os.path.join(args.out, pid + '.json')
        if os.path.exists(dst) and os.path.getsize(dst) > 0:
            skipped += 1
            continue
        data = None
        last_err = ''
        for attempt in range(1, args.retry + 1):
            try:
                data = fetch(pid)
                json.loads(data.decode('utf-8'))  # JSONとして読めるかだけ確認
                break
            except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError) as e:
                last_err = '%s (try %d)' % (e, attempt)
                data = None
                time.sleep(args.interval * 2)
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if data is None:
            failed += 1
            with open(err_path, 'a', encoding='utf-8', newline='\n') as f:
                f.write('%s\t%d\t%s\t%s\n' % (now, vol, pid, last_err))
            with open(log_path, 'a', encoding='utf-8', newline='\n') as f:
                f.write('%d\t%s\tERROR\t0\t%s\n' % (vol, pid, now))
            print('第%d巻 pid %s: 失敗 (%s)' % (vol, pid, last_err))
        else:
            with open(dst, 'wb') as f:
                f.write(data)
            done += 1
            with open(log_path, 'a', encoding='utf-8', newline='\n') as f:
                f.write('%d\t%s\tOK\t%d\t%s\n' % (vol, pid, len(data), now))
            print('第%d巻 pid %s: 取得 %d bytes' % (vol, pid, len(data)))
        time.sleep(args.interval)
    print('取得 %d／既存につき省略 %d／失敗 %d（失敗は _errors.log 参照。再実行すれば失敗分だけ再取得する）'
          % (done, skipped, failed))


if __name__ == '__main__':
    main()
