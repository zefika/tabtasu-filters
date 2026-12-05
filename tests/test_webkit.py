"""変換したルールが実際のWebKitで期待どおりに働くことを確かめる。macOSだけで実行する。

    python3 -m unittest discover -s tests
"""

import json
import platform
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from convert import convert  # noqa: E402

WEBKIT_CHECK = ["swift", str(ROOT / "tools" / "webkit_check.swift")]


@unittest.skipUnless(platform.system() == "Darwin", "WebKitでの確認はmacOSだけで行う")
class WebKitTests(unittest.TestCase):
    def test_変換したルールは広告を読み込まず要素を隠し例外を通しページそのものは止めない(self):
        # tools/webkit_check.swift の FixtureSchemeHandler が返すページに合わせた行。
        conversion = convert([
            "/ads/*",
            "@@/ads/allowed.png",
            "##.ad-banner",
        ])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps(conversion.rules), encoding="utf-8")
            result = subprocess.run([*WEBKIT_CHECK, "behavior", str(path)], capture_output=True, text=True)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_WebKitで不正なセレクターを見分ける(self):
        selectors = [".ad", "div:has(> .ad)", ".banner {height:0px;}", ".ad:has-text(x)"]
        result = subprocess.run(
            [*WEBKIT_CHECK, "selectors"], input=json.dumps(selectors).encode(), capture_output=True, check=True)

        self.assertEqual(json.loads(result.stdout), [True, True, False, False])


if __name__ == "__main__":
    unittest.main()
