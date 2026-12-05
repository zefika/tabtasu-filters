"""元のフィルターを取得して変換し、配るファイル一式を dist/ へ作る。

    python3 build.py            元のリストを取得して変換し、WebKitで確かめる（macOS）
    python3 build.py --offline  lists/ にある取得済みのリストを使う

作るもの（dist/ がそのまま https://filters.zefika.co/ になる）:
    dist/index.html                出典とライセンスのページ
    dist/tabtasu/v1/manifest.json  目録。版、作成日、本体のファイル名の一覧
    dist/tabtasu/v1/adblock*.json  本体。WebKitのコンテンツルールの形式
あわせて、配った内容の記録を last-build.json へ書く。
"""

from __future__ import annotations

import argparse
import datetime
import json
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from convert import MAX_RULES_PER_LIST, convert

ROOT = Path(__file__).parent
LISTS = ROOT / "lists"
DIST = ROOT / "dist"
OUTPUT = DIST / "tabtasu" / "v1"
WEBKIT_CHECK = ["swift", str(ROOT / "tools" / "webkit_check.swift")]

# 変換する順。例外は同じリストの中にしか効かないため、1つのリストへまとめる。
SOURCES = {
    "easylist": "https://easylist.to/easylist/easylist.txt",
    "easyprivacy": "https://easylist.to/easylist/easyprivacy.txt",
    "adguard-japanese": "https://filters.adtidy.org/extension/safari/filters/7.txt",
}


def fetch() -> None:
    LISTS.mkdir(exist_ok=True)
    for name, url in SOURCES.items():
        request = urllib.request.Request(url, headers={"User-Agent": "tabtasu-filters"})
        with urllib.request.urlopen(request, timeout=120) as response:
            (LISTS / f"{name}.txt").write_bytes(response.read())


def validate_selectors(selectors: list[str]) -> list[bool]:
    """WebKitで有効なセレクターかを確かめる。"""
    result = subprocess.run(
        [*WEBKIT_CHECK, "selectors"],
        input=json.dumps(selectors, ensure_ascii=False).encode(),
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true", help="lists/ にある取得済みのリストを使う")
    parser.add_argument("--skip-webkit", action="store_true", help="WebKitでの確認を省く（macOS以外での試し用。配る時は使わない）")
    arguments = parser.parse_args()

    if not arguments.offline:
        fetch()
    lines: list[str] = []
    for name in SOURCES:
        lines += (LISTS / f"{name}.txt").read_text(encoding="utf-8").splitlines()

    conversion = convert(lines, None if arguments.skip_webkit else validate_selectors)
    for key, count in sorted(conversion.stats.items()):
        print(f"{count:>8}  {key}")
    print(f"{len(conversion.rules):>8}  total rules")
    if len(conversion.rules) > MAX_RULES_PER_LIST:
        # 分けると、例外が別のリストの遮断に効かなくなる。分け方を決めてから対応する。
        print(f"error: {len(conversion.rules)} rules exceed the limit of {MAX_RULES_PER_LIST} per list", file=sys.stderr)
        return 1

    shutil.rmtree(DIST, ignore_errors=True)
    OUTPUT.mkdir(parents=True)
    rules_path = OUTPUT / "adblock.json"
    rules_path.write_text(json.dumps(conversion.rules, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if not arguments.skip_webkit:
        subprocess.run([*WEBKIT_CHECK, "compile", str(rules_path)], check=True)

    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    manifest = {
        # 版が変わった時だけ、アプリは本体を取得し直す。
        "version": now.strftime("%Y%m%d%H%M"),
        "updatedAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "lists": [rules_path.name],
    }
    (OUTPUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    # 配った内容の記録。CIが定期実行のたびにコミットする。
    record = {**manifest, "rules": len(conversion.rules), "stats": dict(sorted(conversion.stats.items()))}
    (ROOT / "last-build.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    shutil.copy(ROOT / "site" / "index.html", DIST / "index.html")
    print(f"wrote {rules_path} ({rules_path.stat().st_size / 1_000_000:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
