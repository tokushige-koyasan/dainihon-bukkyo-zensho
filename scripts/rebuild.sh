#!/bin/sh
# dainihon-bukkyo-zensho: raw_ndlocr/ と manifests/ から texts/・catalog.csv・notes/ を再生成する
# 使い方：リポジトリのルートで  sh scripts/rebuild.sh   （標準ライブラリのみ、Python 3.8以上）
set -e
mkdir -p work
for d in raw_ndlocr/*/; do
  pid=$(basename "$d")
  python3 scripts/restore_reading_order_dnbz.py "$d" "work/$pid.json"
done
python3 scripts/build_texts_dnbz.py scripts/pid_table.csv work manifests .
