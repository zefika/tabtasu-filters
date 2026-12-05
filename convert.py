"""Adblock Plus形式のフィルターを、WebKitのコンテンツルール（WKContentRuleList）の形式へ変換する。

WKWebViewで効く範囲だけを変換し、効かない行（スクリプトレット、拡張CSS、$redirectなど）は理由ごとに数えて落とす。
出力の並びは、遮断、例外（ignore-previous-rules）、ページそのものを止めないルール、要素隠し（css-display-none）の順にする。
例外は同じリストの中の前のルールにしか効かないため遮断の後に置き、要素隠しを打ち消さないようその前に置く。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

# 1つのリストに入れられるルール数の上限（WebKitのContentExtensionParser.cppのmaxRuleCount）。
MAX_RULES_PER_LIST = 150_000

# 要素隠しを1つのルールへまとめるセレクターの数。WebKitは不正なセレクターを含むルールを丸ごと無視するため、
# 見逃した不正なセレクターが巻き込む範囲を小さくする。
SELECTORS_PER_RULE = 50

# 利用者が開こうとしたページそのもの（メインフレームの文書）は、遮断のパターンに一致しても読み込む。
# WebKitは種類の指定がないルールでページそのものも止めるため、広告のリンクやアフィリエイトのリンクを開けなくなる。
# 遮断と例外の後、要素隠しの前に置き、要素隠しは打ち消さない。フレームの中の文書は対象にしない。
TOP_DOCUMENT_RULE = {
    "trigger": {"url-filter": ".*", "resource-type": ["document"], "load-context": ["top-frame"]},
    "action": {"type": "ignore-previous-rules"},
}

# Adblock Plusの種類の指定 → WebKitのresource-type。
RESOURCE_TYPES = {
    "script": "script",
    "image": "image",
    "stylesheet": "style-sheet",
    "font": "font",
    "media": "media",
    "xmlhttprequest": "fetch",
    "xhr": "fetch",
    "websocket": "websocket",
    "ping": "ping",
    "other": "other",
}

# 種類の否定（$~scriptなど）だけを指定した行で、否定された種類を除く前の全体。
# 文書（ページそのものとフレーム）とポップアップは、Adblock Plusでも種類を明示した時だけ対象になる。
DEFAULT_RESOURCE_TYPES = [
    "image", "style-sheet", "script", "font", "media", "svg-document", "fetch", "websocket", "ping", "other",
]

# 効果がなく、あっても無視してよい指定。
IGNORED_OPTIONS = {"important", "all"}

# WKWebViewでは表せず、行ごと落とす指定。
UNSUPPORTED_OPTIONS = {
    "popup", "document", "doc", "generichide", "ghide", "genericblock", "elemhide", "ehide", "specifichide", "shide",
    "redirect", "redirect-rule", "rewrite", "removeparam", "csp", "permissions", "header", "denyallow", "badfilter",
    "replace", "cookie", "stealth", "jsinject", "urlblock", "content", "extension", "app", "network", "method",
    "to", "from", "object", "object-subrequest", "webrtc", "empty", "mp4", "inline-script", "inline-font",
    "removeheader", "hls", "jsonprune", "xmlprune", "referrerpolicy", "strict1p", "strict3p", "strict-first-party",
    "strict-third-party", "cname", "uritransform", "urlskip", "ipaddress", "reason", "queryprune",
}

# 標準のCSSにない擬似クラス。WebKitでは不正なセレクターになるため落とす。
EXTENDED_SELECTOR_MARKS = (
    ":has-text(", ":contains(", ":-abp-", ":matches-css", ":matches-attr(", ":matches-property(", ":matches-path(",
    ":matches-media(", ":matches-prop(", ":xpath(", ":upward(", ":nth-ancestor(", ":remove(", ":remove-attr(",
    ":remove-class(", ":style(", ":if(", ":if-not(", ":min-text-length(", ":watch-attr(", ":others(", ":shadow(",
    "[-ext-",
)

_COSMETIC = re.compile(r"^(?P<domains>[^/|@\"!$^\s]*?)#(?P<mark>@?[?$%]?\??)#(?P<body>.+)$")
_OPTIONS = re.compile(r"^~?[\w-]+(=[^,]*)?(,~?[\w-]+(=[^,]*)?)*$")
_DOMAIN = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$")
_SEPARATOR = "[^a-zA-Z0-9_.%-]"
_REGEX_META = set(".+?${}()[]\\|")


@dataclass
class Conversion:
    """変換の結果。"""

    rules: list[dict] = field(default_factory=list)
    # 落とした行の理由ごとの数と、種類ごとの出力の数。
    stats: Counter = field(default_factory=Counter)


def _domain(value: str) -> str | None:
    """if-domainとunless-domainへ入れられる形（小文字のASCII）にする。入れられない時はNone。"""
    value = value.strip().lower().rstrip(".")
    if not value:
        return None
    if not value.isascii():
        try:
            value = value.encode("idna").decode("ascii")
        except UnicodeError:
            return None
    return value if _DOMAIN.match(value) else None


def _split_domains(values: list[str]) -> tuple[list[str], list[str]] | None:
    """ドメインの指定を、対象と除外へ分ける。表せないドメインを含む時はNone。"""
    included: list[str] = []
    excluded: list[str] = []
    for value in values:
        negated = value.startswith("~")
        domain = _domain(value[1:] if negated else value)
        if domain is None:
            return None
        # Adblock Plusのドメインの指定はサブドメインも含むため、先頭に*を付ける。
        (excluded if negated else included).append("*" + domain)
    return included, excluded


def _apply_domains(trigger: dict, included: list[str], excluded: list[str]) -> None:
    """WebKitはif-domainとunless-domainを同時に持てないため、対象があれば対象だけを使う。"""
    if included:
        trigger["if-domain"] = included
    elif excluded:
        trigger["unless-domain"] = excluded


def url_filter(pattern: str) -> str | None:
    """Adblock PlusのURLのパターンを、WebKitのurl-filterの正規表現にする。表せない時はNone。"""
    if not pattern.isascii():
        return None
    prefix = ""
    suffix = ""
    if pattern.startswith("||"):
        prefix = r"^[^:]+:(//)?([^/]+\.)?"
        pattern = pattern[2:]
    elif pattern.startswith("|"):
        prefix = "^"
        pattern = pattern[1:]
    if pattern.endswith("|"):
        suffix = "$"
        pattern = pattern[:-1]
    elif pattern.endswith("^"):
        pattern = pattern[:-1]
        if prefix.endswith("?") and _DOMAIN.match(pattern):
            # ||host^ は、ホスト名の直後がパスかポートの時だけ一致すればよい。件数が多いため短い形にする。
            suffix = "[/:]"
        else:
            # 末尾の区切りは、区切り文字か、URLの終わりに一致する。
            suffix = "(" + _SEPARATOR + ".*)?$"
    # 先頭と末尾の*は、付けなくても同じ意味になる。
    pattern = pattern.strip("*") if not (prefix or suffix) else pattern
    body = []
    for character in pattern:
        if character == "*":
            body.append(".*")
        elif character == "^":
            body.append(_SEPARATOR)
        elif character in _REGEX_META:
            body.append("\\" + character)
        else:
            body.append(character)
    result = prefix + "".join(body) + suffix
    return result or ".*"


def _network_rules(line: str, stats: Counter) -> list[dict]:
    """遮断または例外の1行を変換する。変換できない時は理由を数えて空を返す。"""
    is_exception = line.startswith("@@")
    body = line[2:] if is_exception else line
    pattern, options = body, ""
    index = body.rfind("$")
    if index != -1 and _OPTIONS.match(body[index + 1:]):
        pattern, options = body[:index], body[index + 1:]
    if len(pattern) > 1 and pattern.startswith("/") and pattern.endswith("/"):
        stats["dropped: regex pattern"] += 1
        return []

    trigger: dict = {}
    types: list[str] = []
    negated_types: list[str] = []
    has_subdocument = False
    for option in filter(None, options.split(",")):
        name, _, value = option.partition("=")
        negated = name.startswith("~")
        name = name.lstrip("~").lower()
        if name in IGNORED_OPTIONS:
            continue
        if name in ("third-party", "3p", "first-party", "1p"):
            is_third_party = (name in ("third-party", "3p")) != negated
            trigger["load-type"] = ["third-party" if is_third_party else "first-party"]
        elif name == "match-case":
            trigger["url-filter-is-case-sensitive"] = True
        elif name == "domain":
            domains = _split_domains(value.split("|"))
            if domains is None:
                stats["dropped: unsupported domain"] += 1
                return []
            _apply_domains(trigger, *domains)
        elif name == "subdocument" and not negated:
            has_subdocument = True
        elif name == "subdocument":
            # フレームは種類を明示した時だけ対象にするため、否定は何も変えない。
            continue
        elif name in RESOURCE_TYPES:
            (negated_types if negated else types).append(RESOURCE_TYPES[name])
        elif name in UNSUPPORTED_OPTIONS:
            stats[f"dropped: ${name}"] += 1
            return []
        else:
            stats["dropped: unknown option"] += 1
            return []

    filter_pattern = url_filter(pattern)
    if filter_pattern is None:
        stats["dropped: non-ASCII pattern"] += 1
        return []
    trigger = {"url-filter": filter_pattern, **trigger}
    if negated_types and not types:
        types = [value for value in DEFAULT_RESOURCE_TYPES if value not in negated_types]

    action = {"type": "ignore-previous-rules" if is_exception else "block"}
    rules = []
    if types or not has_subdocument:
        rule_trigger = dict(trigger)
        if types:
            rule_trigger["resource-type"] = sorted(set(types))
        rules.append({"trigger": rule_trigger, "action": action})
    if has_subdocument:
        # フレームの中の文書だけを対象にし、ページそのものの読み込みは止めない。
        rules.append({
            "trigger": {**trigger, "resource-type": ["document"], "load-context": ["child-frame"]},
            "action": action,
        })
    stats["exception" if is_exception else "block"] += len(rules)
    return rules


def convert(lines, is_valid_selector=None) -> Conversion:
    """フィルターの行を変換する。

    is_valid_selectorには、セレクターの一覧を受け取り、WebKitで有効かどうかの一覧を返す関数を渡す。
    渡さない時は、標準にない擬似クラスを含むものだけを落とす。
    """
    result = Conversion()
    stats = result.stats
    blocks: list[dict] = []
    exceptions: list[dict] = []
    # 要素隠しは、対象のドメインの組ごとにセレクターを集める。キーは(対象, 除外)。
    selectors: dict[tuple[tuple[str, ...], tuple[str, ...]], list[str]] = {}
    seen: set[str] = set()

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("!") or line.startswith("["):
            continue
        if line in seen:
            stats["dropped: duplicate"] += 1
            continue
        seen.add(line)

        cosmetic = None if line.startswith(("||", "@@")) else _COSMETIC.match(line)
        if cosmetic:
            mark, body = cosmetic["mark"], cosmetic["body"]
            if mark == "@":
                stats["dropped: element hiding exception"] += 1
            elif mark:
                stats[f"dropped: #{mark}# rule"] += 1
            elif body.startswith(("+js(", "^")):
                stats["dropped: scriptlet or HTML filter"] += 1
            elif any(extended in body for extended in EXTENDED_SELECTOR_MARKS):
                stats["dropped: extended selector"] += 1
            else:
                domains = _split_domains([value for value in cosmetic["domains"].split(",") if value])
                if domains is None:
                    stats["dropped: unsupported domain"] += 1
                else:
                    included, excluded = domains
                    # 対象があれば対象だけを使う（_apply_domainsと同じ）。
                    key = (tuple(included), ()) if included else ((), tuple(excluded))
                    selectors.setdefault(key, []).append(body)
            continue

        rules = _network_rules(line, stats)
        (exceptions if line.startswith("@@") else blocks).extend(rules)

    if is_valid_selector is not None:
        candidates = sorted({selector for values in selectors.values() for selector in values})
        valid = {
            selector for selector, is_valid in zip(candidates, is_valid_selector(candidates)) if is_valid
        }
        stats["dropped: invalid selector"] += len(candidates) - len(valid)
        selectors = {key: [value for value in values if value in valid] for key, values in selectors.items()}

    hides: list[dict] = []
    for (included, excluded), values in selectors.items():
        values = list(dict.fromkeys(values))
        for start in range(0, len(values), SELECTORS_PER_RULE):
            trigger: dict = {"url-filter": ".*"}
            _apply_domains(trigger, list(included), list(excluded))
            hides.append({
                "trigger": trigger,
                "action": {
                    "type": "css-display-none",
                    "selector": ", ".join(values[start:start + SELECTORS_PER_RULE]),
                },
            })
        stats["hidden selector"] += len(values)
    stats["element hiding"] = len(hides)

    result.rules = blocks + exceptions + [TOP_DOCUMENT_RULE] + hides
    return result
