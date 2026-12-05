# tabtasu-filters

iPhoneとiPadのブラウザアプリ[TabTasu](https://zefika.co/ja/apps/tabtasu/)の広告ブロックが使うフィルターを、公開されているフィルターリストから変換して配るリポジトリ。

Filter lists for ad blocking in [TabTasu](https://zefika.co/en/apps/tabtasu/), a browser app for iPhone and iPad. This repository converts public filter lists into the WebKit content rule list format and publishes them at <https://filters.zefika.co/>. The converted lists are distributed under the GNU GPL version 3 (see [LICENSE](LICENSE) and [Sources](#出典とライセンス)).

## 仕組み

1. GitHub Actions（`.github/workflows/update.yml`）が、週1回、元のリストを取得する
2. `convert.py`が、Adblock Plus形式の行をWebKitのコンテンツルール（`WKContentRuleList`）の形式へ変換する
3. `tools/webkit_check.swift`が、macOSのWebKitでセレクターを確かめ、変換したリストを実際にコンパイルする。コンパイルできなければ配らない
4. Cloudflareの静的ファイルとして`https://filters.zefika.co/`へ配る
5. アプリは、広告ブロックが働いている時だけ、目録を取得して版を比べ、版が変わっていれば本体を取得して端末内でコンパイルする

アプリには同梱しない。変換の手順と出典を誰でも見られるよう、このリポジトリを公開している。

## 出典とライセンス

| リスト | 作者 | ライセンス |
| --- | --- | --- |
| [EasyList](https://easylist.to/) | The EasyList authors | [GNU GPL version 3以降、またはCC BY-SA 3.0以降](https://easylist.to/pages/licence.html) |
| [EasyPrivacy](https://easylist.to/) | The EasyList authors | 同上 |
| [AdGuard Japanese filter](https://github.com/AdguardTeam/AdguardFilters) | AdGuard Software Ltd. | [GNU GPL version 3](https://github.com/AdguardTeam/AdguardFilters/blob/master/LICENSE) |

変換したフィルターと、このリポジトリのプログラムは、GNU GPL version 3で配布する。配信先の<https://filters.zefika.co/>にも同じ出典を載せている（`site/index.html`）。

リストを足す時は、ライセンスが営利目的の利用と改変物の配布を認めることを確かめ、上の表と`site/index.html`へ足す。営利目的の利用を禁じるリスト（豆腐フィルタ、DuckDuckGo Tracker Radar、Disconnectなど）は使えない。

## 配るファイル

`build.py`が作る`dist/`が、そのまま`https://filters.zefika.co/`になる。

| パス | 内容 |
| --- | --- |
| `/` | 出典とライセンスのページ（`site/index.html`）。アプリの「出典とライセンス」が開く |
| `/tabtasu/v1/manifest.json` | 目録 |
| `/tabtasu/v1/adblock.json` | 本体。WebKitのコンテンツルールのJSON |

目録の形:

```json
{
  "version": "202611230317",
  "updatedAt": "2026-11-23T03:17:00Z",
  "lists": ["adblock.json"]
}
```

| 項目 | 内容 |
| --- | --- |
| `version` | 版。英数字。アプリは前回と違う時だけ本体を取得し直す |
| `updatedAt` | 作成日時（ISO 8601、UTC）。アプリの「更新日」に表示する |
| `lists` | 本体のファイル名の一覧。目録と同じ場所に置く。アプリは挙げられた順にすべてをコンパイルして付ける |

- パスにアプリ名（`tabtasu`）と形式の版（`v1`）を入れている。配布済みのアプリが読み続けるため、`v1`の形は壊さない。形を変える時は`v2`を足し、`v1`も配り続ける。
- WebKitは1つのリストに入れられるルールを150,000件までとしている。`lists`を配列にしているのは、超えた時にアプリを更新せずに本体を分けられるようにするため。今は1つに収まる。分けると、例外が別の本体の遮断に効かなくなるため、分け方を決めてから対応する（`build.py`は超えた時に失敗して配らない）。

## 変換の規則

`convert.py`の先頭と各関数のコメント、`tests/test_convert.py`を正本とする。要点:

- 並び: 遮断、例外（`ignore-previous-rules`）、ページそのものを止めないルール、要素隠し（`css-display-none`）の順。例外は同じリストの前のルールにしか効かない。
- ページそのものを止めないルール: WebKitは、種類の指定がない遮断で、利用者が開こうとしたページそのもの（メインフレームの文書）も止める。広告やアフィリエイトのリンクを開けなくなるため、メインフレームの文書だけは前のルールを無視する。フレームの中の文書は対象にせず、遮断する。
- 要素隠し: 対象のサイトの組ごとに、セレクターを50個ずつ1つのルールへまとめる。WebKitは不正なセレクターを含むルールを丸ごと無視するため、まとめる前にWebKitで1つずつ確かめて、不正なものを除く。
- 落とすもの: スクリプトレット、拡張CSS、要素隠しの例外（`#@#`）、`$popup`、`$document`、`$redirect`、`$removeparam`、`$csp`、正規表現のパターンなど、WKWebViewのコンテンツルールで表せない行。落とした数は理由ごとに出力し、`last-build.json`へ記録する。YouTubeの動画の中の広告のように、スクリプトで対策するものは消せない。

## 使い方

Python 3.9以降（標準ライブラリだけ）と、macOS（WebKitでの確認）が要る。

```sh
python3 -m unittest discover -s tests   # 変換の規則のテストと、WebKitでの動作の確認（macOSだけ）
python3 build.py                        # 元のリストを取得して変換し、WebKitで確かめて dist/ を作る
python3 build.py --offline              # lists/ にある取得済みのリストを使う
```

`build.py`は、変換した数と落とした数を出力し、`dist/`と`last-build.json`を作る。150,000件を超えた時と、WebKitでコンパイルできなかった時は失敗する。

## テスト

| ファイル | 確かめること |
| --- | --- |
| `tests/test_convert.py` | 変換の規則。期待値はWebKitのコンテンツルールの形で直接書く |
| `tests/test_webkit.py` | 変換したルールを実際のWebKitへ付け、広告のリソースとフレームを読み込まないこと、要素を隠すこと、例外を通すこと、ページそのものは止めないこと。不正なセレクターを見分けること。macOSだけで動く |

## デプロイ

mainへのpush、週1回の定期実行（月曜 03:17 UTC）、手動の実行（Actionsの「Run workflow」）で、テスト、変換、WebKitでの確認、配信までを行う。プルリクエストでは配らない。

- 配信はCloudflareの静的ファイル（Workerスクリプトなし。`wrangler.jsonc`）。スクリプトを通さないため、リクエスト数の無料枠の対象にならない。
- 定期実行と手動の実行の後、配った内容の記録（`last-build.json`）をコミットする。GitHubは60日間動きのない公開リポジトリの定期実行を止めるため、記録のコミットがそれを防ぐ。
- 失敗した時は配らず、前回のファイルが配られ続ける。アプリは端末にあるコンパイル済みのフィルターを使い続ける。失敗はGitHubの通知で届く。

### 秘密の値の登録

GitHubのリポジトリの Settings → Secrets and variables → Actions に、次の2つを登録する。値をリポジトリ、文書、チャットに書かない。

| 名前 | 内容 |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | CloudflareのAPIトークン。テンプレート「Edit Cloudflare Workers」で作り、対象をこのアカウントと`zefika.co`のゾーンに絞る |
| `CLOUDFLARE_ACCOUNT_ID` | CloudflareのアカウントID |

### 手元から配る時

```sh
python3 build.py
npx wrangler@4 deploy
```
