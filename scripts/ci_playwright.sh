#!/usr/bin/env bash
# CI で Chromium を入れる（5つの workflow から呼ぶ）。
# 2026-12-21: 一部の実行環境（Ubuntu 26.04）で packages.microsoft.com の置き場が 403 を返し、
# --with-deps の apt-get update が止まって Daily KPI が落ちた。Chromium の部品には要らない置き場なので外してから入れる。
# それでも部品が入らなければ、実行環境に入っている部品だけで Chromium を入れる
set -u
for f in $(grep -l "packages.microsoft.com" /etc/apt/sources.list.d/* 2>/dev/null); do
  sudo rm -f "$f"
done
python -m playwright install --with-deps chromium && exit 0
echo "::warning::Chromium の部品（apt）を入れられませんでした。部品なしで Chromium だけを入れます"
python -m playwright install chromium
