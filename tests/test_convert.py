"""変換の規則のテスト。期待値はWebKitのコンテンツルールの形式で直接書く。

    python3 -m unittest discover -s tests
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from convert import SELECTORS_PER_RULE, TOP_DOCUMENT_RULE, convert, url_filter  # noqa: E402

DOMAIN_ANCHOR = r"^[^:]+:(//)?([^/]+\.)?"
SEPARATOR = "[^a-zA-Z0-9_.%-]"
BLOCK = {"type": "block"}


def rules(*lines, is_valid_selector=None):
    """行から変換したルール。どの変換にも入る、ページそのものを止めないルールは除く。"""
    return [rule for rule in convert(lines, is_valid_selector).rules if rule is not TOP_DOCUMENT_RULE]


class URLFilterTests(unittest.TestCase):
    def test_ホスト名だけの行はホスト名の直後がパスかポートのURLに一致する短い形にする(self):
        self.assertEqual(url_filter("||ads.example.com^"), DOMAIN_ANCHOR + r"ads\.example\.com[/:]")

    def test_ドメインの先頭一致はスキームと任意のサブドメインに一致させる(self):
        self.assertEqual(url_filter("||example.com/ads/"), DOMAIN_ANCHOR + r"example\.com/ads/")

    def test_先頭と末尾の縦棒はURLの先頭と末尾に一致させる(self):
        self.assertEqual(url_filter("|https://example.com/ad.js|"), r"^https://example\.com/ad\.js$")

    def test_ワイルドカードは任意の文字列にし区切りは区切り文字に一致させる(self):
        self.assertEqual(url_filter("/banner/*/img^id"), "/banner/.*/img" + SEPARATOR + "id")

    def test_ホスト名以外の末尾の区切りは区切り文字かURLの終わりに一致させる(self):
        self.assertEqual(url_filter("/ads.js^"), r"/ads\.js(" + SEPARATOR + ".*)?$")
        self.assertEqual(url_filter("||example.com/ad^"), DOMAIN_ANCHOR + r"example\.com/ad(" + SEPARATOR + ".*)?$")

    def test_正規表現で意味を持つ文字はエスケープする(self):
        self.assertEqual(url_filter("/ad?id=(1)+[2]{3}$|x"), r"/ad\?id=\(1\)\+\[2\]\{3\}\$\|x")

    def test_前後のワイルドカードは付けなくても同じ意味のため取り除く(self):
        self.assertEqual(url_filter("*/ads/*"), "/ads/")

    def test_パターンがない時はすべてのURLに一致させる(self):
        self.assertEqual(url_filter(""), ".*")

    def test_ASCII以外を含むパターンは表せない(self):
        self.assertIsNone(url_filter("/広告/"))


class NetworkRuleTests(unittest.TestCase):
    def test_種類の指定がない遮断はすべての種類を対象にする(self):
        self.assertEqual(
            rules("||ads.example.com^"),
            [{"trigger": {"url-filter": DOMAIN_ANCHOR + r"ads\.example\.com[/:]"}, "action": BLOCK}],
        )

    def test_サードパーティとファーストパーティの指定をload_typeにする(self):
        self.assertEqual(rules("/track.js$third-party")[0]["trigger"]["load-type"], ["third-party"])
        self.assertEqual(rules("/track.js$~third-party")[0]["trigger"]["load-type"], ["first-party"])
        self.assertEqual(rules("/track.js$1p")[0]["trigger"]["load-type"], ["first-party"])

    def test_種類の指定をresource_typeにする(self):
        self.assertEqual(
            rules("/ad.$script,image,stylesheet,xmlhttprequest,font,media,websocket,ping,other")[0]["trigger"],
            {
                "url-filter": r"/ad\.",
                "resource-type": [
                    "fetch", "font", "image", "media", "other", "ping", "script", "style-sheet", "websocket",
                ],
            },
        )

    def test_種類の否定だけの指定は文書以外の全種類から除く(self):
        self.assertEqual(
            rules("/ad.$~script,~image")[0]["trigger"]["resource-type"],
            ["fetch", "font", "media", "other", "ping", "style-sheet", "svg-document", "websocket"],
        )

    def test_フレームの指定はフレームの中の文書だけを対象にしページそのものは止めない(self):
        self.assertEqual(
            rules("||ads.example.com^$subdocument"),
            [{
                "trigger": {
                    "url-filter": DOMAIN_ANCHOR + r"ads\.example\.com[/:]",
                    "resource-type": ["document"],
                    "load-context": ["child-frame"],
                },
                "action": BLOCK,
            }],
        )

    def test_フレームとほかの種類を合わせた指定は2つのルールに分ける(self):
        converted = rules("/ad.$script,subdocument,third-party")

        self.assertEqual(len(converted), 2)
        self.assertEqual(converted[0]["trigger"], {
            "url-filter": r"/ad\.", "load-type": ["third-party"], "resource-type": ["script"],
        })
        self.assertEqual(converted[1]["trigger"], {
            "url-filter": r"/ad\.", "load-type": ["third-party"],
            "resource-type": ["document"], "load-context": ["child-frame"],
        })

    def test_ドメインの指定はサブドメインを含むif_domainとunless_domainにする(self):
        self.assertEqual(
            rules("/ad.$domain=example.com|News.Example.org")[0]["trigger"]["if-domain"],
            ["*example.com", "*news.example.org"],
        )
        self.assertEqual(rules("/ad.$domain=~example.com")[0]["trigger"]["unless-domain"], ["*example.com"])

    def test_対象と除外のドメインを合わせた指定は同時に持てないため対象だけを使う(self):
        trigger = rules("/ad.$domain=example.com|~shop.example.com")[0]["trigger"]

        self.assertEqual(trigger["if-domain"], ["*example.com"])
        self.assertNotIn("unless-domain", trigger)

    def test_日本語のドメインはPunycodeにする(self):
        self.assertEqual(rules("/ad.$domain=日本語.jp")[0]["trigger"]["if-domain"], ["*xn--wgv71a119e.jp"])

    def test_大文字と小文字の区別の指定を引き継ぐ(self):
        self.assertIs(rules("/BannerAd.$match-case")[0]["trigger"]["url-filter-is-case-sensitive"], True)

    def test_例外は前のルールを無視するルールにし遮断の後に並べる(self):
        converted = rules("@@||example.com/ads.js$script", "||example.com^")

        self.assertEqual([rule["action"]["type"] for rule in converted], ["block", "ignore-previous-rules"])
        self.assertEqual(converted[1]["trigger"], {
            "url-filter": DOMAIN_ANCHOR + r"example\.com/ads\.js", "resource-type": ["script"],
        })

    def test_WKWebViewで表せない指定の行は理由を数えて落とす(self):
        lines = [
            "||example.com^$popup",
            "||example.com^$document",
            "@@||example.com^$generichide",
            "||example.com/ad.js$redirect=noopjs",
            "||example.com^$removeparam=utm",
            "||example.com^$csp=script-src 'none'",
            "||example.com^$unknownoption",
            "/^https?:\\/\\/example\\.com\\/[a-z]{8}\\.js$/",
            "/広告/banner.",
            "/ad.$domain=example.*",
        ]
        conversion = convert(lines)

        self.assertEqual(conversion.rules, [TOP_DOCUMENT_RULE])
        self.assertEqual(
            {key: count for key, count in conversion.stats.items() if key.startswith("dropped")},
            {
                "dropped: $popup": 1,
                "dropped: $document": 1,
                "dropped: $generichide": 1,
                "dropped: $redirect": 1,
                "dropped: $removeparam": 1,
                "dropped: $csp": 1,
                "dropped: unknown option": 1,
                "dropped: regex pattern": 1,
                "dropped: non-ASCII pattern": 1,
                "dropped: unsupported domain": 1,
            },
        )

    def test_コメントと見出しと空行と重複した行は変換しない(self):
        conversion = convert(["[Adblock Plus 2.0]", "! Title: test", "", "  ", "/ad.", "/ad."])

        self.assertEqual([rule["action"]["type"] for rule in conversion.rules], ["block", "ignore-previous-rules"])
        self.assertEqual(conversion.stats["dropped: duplicate"], 1)

    def test_パス中のドル記号は指定の区切りとして扱わない(self):
        self.assertEqual(rules("/ad$/banner.gif")[0]["trigger"], {"url-filter": r"/ad\$/banner\.gif"})


class TopDocumentTests(unittest.TestCase):
    def test_ページそのものを止めないルールを遮断と例外の後で要素隠しの前に1つ置く(self):
        converted = convert(["##.ad", "@@||example.com/ads.js", "||ads.example.com^"]).rules

        self.assertEqual(
            [rule["action"]["type"] for rule in converted],
            ["block", "ignore-previous-rules", "ignore-previous-rules", "css-display-none"],
        )
        self.assertEqual(converted[2], {
            "trigger": {"url-filter": ".*", "resource-type": ["document"], "load-context": ["top-frame"]},
            "action": {"type": "ignore-previous-rules"},
        })

    def test_変換する行がなくてもページそのものを止めないルールだけは出す(self):
        self.assertEqual(convert([]).rules, [TOP_DOCUMENT_RULE])


class ElementHidingTests(unittest.TestCase):
    def test_どのサイトにも効く要素隠しは1つのルールへまとめる(self):
        self.assertEqual(
            rules("##.ad-banner", "###sponsored"),
            [{
                "trigger": {"url-filter": ".*"},
                "action": {"type": "css-display-none", "selector": ".ad-banner, #sponsored"},
            }],
        )

    def test_サイトを指定した要素隠しは対象のサイトの組ごとにまとめる(self):
        converted = rules("example.com,news.example.org##.ad", "example.com,news.example.org##.pr", "example.com##.x")

        self.assertEqual(converted, [
            {
                "trigger": {"url-filter": ".*", "if-domain": ["*example.com", "*news.example.org"]},
                "action": {"type": "css-display-none", "selector": ".ad, .pr"},
            },
            {
                "trigger": {"url-filter": ".*", "if-domain": ["*example.com"]},
                "action": {"type": "css-display-none", "selector": ".x"},
            },
        ])

    def test_除外だけを指定した要素隠しはunless_domainにし対象もある時は対象だけを使う(self):
        self.assertEqual(rules("~example.com##.ad")[0]["trigger"], {"url-filter": ".*", "unless-domain": ["*example.com"]})
        self.assertEqual(
            rules("example.com,~shop.example.com##.ad")[0]["trigger"],
            {"url-filter": ".*", "if-domain": ["*example.com"]},
        )

    def test_セレクターは決めた数ごとに分ける(self):
        lines = [f"##.ad-{index}" for index in range(SELECTORS_PER_RULE + 1)]
        converted = rules(*lines)

        self.assertEqual(len(converted), 2)
        self.assertEqual(len(converted[0]["action"]["selector"].split(", ")), SELECTORS_PER_RULE)
        self.assertEqual(converted[1]["action"]["selector"], f".ad-{SELECTORS_PER_RULE}")

    def test_要素隠しは例外に打ち消されないよう例外の後に並べる(self):
        converted = rules("##.ad", "@@||example.com^", "||ads.example.com^")

        self.assertEqual(
            [rule["action"]["type"] for rule in converted],
            ["block", "ignore-previous-rules", "css-display-none"],
        )

    def test_WKWebViewで効かない要素隠しは理由を数えて落とす(self):
        lines = [
            "example.com#@#.ad",
            "example.com#?#.ad:has-text(広告)",
            "example.com#$#.ad { display: none !important; }",
            "example.com#%#//scriptlet('abort-on-property-read', 'ads')",
            "example.com##+js(aopr, ads)",
            "example.com##^script:has-text(ads)",
            "example.com##.ad:contains(広告)",
            "example.com##.ad:-abp-has(.label)",
            "example.com##.ad:upward(2)",
            "example.*##.ad",
        ]
        conversion = convert(lines)

        self.assertEqual(conversion.rules, [TOP_DOCUMENT_RULE])
        self.assertEqual(
            {key: count for key, count in conversion.stats.items() if key.startswith("dropped")},
            {
                "dropped: element hiding exception": 1,
                "dropped: #?# rule": 1,
                "dropped: #$# rule": 1,
                "dropped: #%# rule": 1,
                "dropped: scriptlet or HTML filter": 2,
                "dropped: extended selector": 3,
                "dropped: unsupported domain": 1,
            },
        )

    def test_WebKitで不正と判定されたセレクターはまとめる前に除く(self):
        conversion = convert(
            ["##.ad", "##.banner {height:0px;}", "example.com##.pr", "example.com##.broken {top:0;}"],
            is_valid_selector=lambda selectors: ["{" not in selector for selector in selectors],
        )

        self.assertEqual(
            [rule["action"]["selector"] for rule in conversion.rules if rule is not TOP_DOCUMENT_RULE],
            [".ad", ".pr"],
        )
        self.assertEqual(conversion.stats["dropped: invalid selector"], 2)

    def test_標準のCSSのhasを使うセレクターは残す(self):
        self.assertEqual(rules("example.com##div:has(> .ad-label)")[0]["action"]["selector"], "div:has(> .ad-label)")


if __name__ == "__main__":
    unittest.main()
