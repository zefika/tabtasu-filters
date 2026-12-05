// WebKitでの確認を行う道具。macOSで `swift tools/webkit_check.swift <コマンド>` として実行する。
//
//   selectors
//     標準入力のJSON（セレクターの配列）を受け取り、WebKitで有効かどうかの真偽値の配列をJSONで出力する。
//     WebKitは不正なセレクターを含む要素隠しのルールを丸ごと無視するため、変換の前に不正なものを除く。
//   compile <ファイル>...
//     各ファイルをWKContentRuleListStoreで実際にコンパイルする。1つでも失敗したら、理由を出して終了コード1で終わる。
//     不正なルールが1件あるとリスト全体が使えなくなるため、配る前に必ず確かめる。
//   behavior <ファイル>
//     変換したルールを実際のWebKitへ付けてページを読み込み、遮断、要素隠し、例外が期待どおりに働くことを確かめる。

import Foundation
import WebKit

@MainActor
func validateSelectors() async throws {
    let input = FileHandle.standardInput.readDataToEndOfFile()
    let selectors = try JSONDecoder().decode([String].self, from: input)
    let webView = WKWebView(frame: .zero)
    let result = try await webView.callAsyncJavaScript(
        """
        return selectors.map((selector) => {
            try { document.querySelector(selector); return true; } catch (error) { return false; }
        });
        """,
        arguments: ["selectors": selectors],
        contentWorld: .defaultClient
    )
    guard let flags = result as? [Bool], flags.count == selectors.count else {
        throw NSError(domain: "webkit_check", code: 1, userInfo: [NSLocalizedDescriptionKey: "unexpected result"])
    }
    FileHandle.standardOutput.write(try JSONEncoder().encode(flags))
}

@MainActor
func compile(paths: [String]) async -> Bool {
    let directory = FileManager.default.temporaryDirectory
        .appendingPathComponent("tabtasu-filters-check-\(UUID().uuidString)", isDirectory: true)
    defer { try? FileManager.default.removeItem(at: directory) }
    guard let store = WKContentRuleListStore(url: directory) else {
        print("error: cannot create a rule list store")
        return false
    }
    var succeeded = true
    for (index, path) in paths.enumerated() {
        do {
            let source = try String(contentsOfFile: path, encoding: .utf8)
            let started = Date()
            _ = try await store.compileContentRuleList(forIdentifier: "check-\(index)", encodedContentRuleList: source)
            print(String(format: "ok: %@ (%.1f s)", path, Date().timeIntervalSince(started)))
        } catch {
            print("error: \(path): \(error)")
            succeeded = false
        }
    }
    return succeeded
}

/// `behavior`で使う、決まった内容を返すページ。受けたリクエストのパスを記録する。
final class FixtureSchemeHandler: NSObject, WKURLSchemeHandler {
    static let scheme = "fixture"
    private(set) var requestedPaths: [String] = []

    private static let pages: [String: (type: String, body: String)] = [
        "/page.html": ("text/html", """
            <!doctype html><html><body>
            <div class="ad-banner" id="banner">ad</div>
            <img src="/ads/banner.png">
            <img src="/ads/allowed.png">
            <iframe src="/ads/frame.html"></iframe>
            <iframe src="/frame.html"></iframe>
            <img src="/content.png">
            </body></html>
            """),
        "/ads/landing.html": ("text/html", "<!doctype html><html><body><p id=\"landing\">landing</p></body></html>"),
        "/ads/frame.html": ("text/html", "<!doctype html><html><body>ad frame</body></html>"),
        "/frame.html": ("text/html", "<!doctype html><html><body>frame</body></html>"),
    ]

    func webView(_ webView: WKWebView, start urlSchemeTask: any WKURLSchemeTask) {
        guard let url = urlSchemeTask.request.url else { return }
        requestedPaths.append(url.path)
        let page = Self.pages[url.path] ?? ("image/png", "")
        let data = Data(page.body.utf8)
        urlSchemeTask.didReceive(URLResponse(
            url: url, mimeType: page.type, expectedContentLength: data.count, textEncodingName: "utf-8"))
        urlSchemeTask.didReceive(data)
        urlSchemeTask.didFinish()
    }

    func webView(_ webView: WKWebView, stop urlSchemeTask: any WKURLSchemeTask) {}
}

final class NavigationWaiter: NSObject, WKNavigationDelegate {
    private var continuation: CheckedContinuation<Bool, Never>?

    @MainActor
    func load(_ url: URL, in webView: WKWebView) async -> Bool {
        await withCheckedContinuation { continuation in
            self.continuation = continuation
            webView.load(URLRequest(url: url))
        }
    }

    private func finish(_ succeeded: Bool) {
        continuation?.resume(returning: succeeded)
        continuation = nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { finish(true) }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: any Error) { finish(false) }
    func webView(
        _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: any Error
    ) { finish(false) }
}

/// 変換したルールが、実際のWebKitで期待どおりに働くことを確かめる。入力は`tests/test_webkit.py`が作る。
/// ページの中の広告のリソースとフレームは読み込まず、広告の要素を隠し、例外は通し、
/// 利用者が開こうとしたページそのものは、遮断のパターンに一致しても読み込む。
@MainActor
func checkBehavior(path: String) async -> Bool {
    let directory = FileManager.default.temporaryDirectory
        .appendingPathComponent("tabtasu-filters-behavior-\(UUID().uuidString)", isDirectory: true)
    defer { try? FileManager.default.removeItem(at: directory) }
    guard let store = WKContentRuleListStore(url: directory),
          let source = try? String(contentsOfFile: path, encoding: .utf8),
          let ruleList = try? await store.compileContentRuleList(forIdentifier: "behavior", encodedContentRuleList: source)
    else {
        print("error: cannot compile \(path)")
        return false
    }
    let handler = FixtureSchemeHandler()
    let configuration = WKWebViewConfiguration()
    configuration.setURLSchemeHandler(handler, forURLScheme: FixtureSchemeHandler.scheme)
    configuration.userContentController.add(ruleList)
    let webView = WKWebView(frame: CGRect(x: 0, y: 0, width: 400, height: 600), configuration: configuration)
    let waiter = NavigationWaiter()
    webView.navigationDelegate = waiter

    var failures: [String] = []
    func expect(_ condition: Bool, _ message: String) {
        if !condition { failures.append(message) }
    }

    let pageLoaded = await waiter.load(URL(string: "fixture://site.test/page.html")!, in: webView)
    expect(pageLoaded, "the page should load")
    // フレームと画像の要求が出そろうまで待つ。
    for _ in 0..<50 where !handler.requestedPaths.contains("/frame.html") || !handler.requestedPaths.contains("/content.png") {
        try? await Task.sleep(for: .milliseconds(100))
    }
    expect(handler.requestedPaths.contains("/content.png"), "a normal image should load")
    expect(handler.requestedPaths.contains("/frame.html"), "a normal frame should load")
    expect(!handler.requestedPaths.contains("/ads/banner.png"), "an ad image should be blocked")
    expect(!handler.requestedPaths.contains("/ads/frame.html"), "an ad frame should be blocked")
    expect(handler.requestedPaths.contains("/ads/allowed.png"), "an exception should allow the image")
    let display = try? await webView.evaluateJavaScript("getComputedStyle(document.getElementById('banner')).display")
    expect(display as? String == "none", "the ad element should be hidden")

    let landingLoaded = await waiter.load(URL(string: "fixture://site.test/ads/landing.html")!, in: webView)
    let landing = try? await webView.evaluateJavaScript("document.getElementById('landing') !== null")
    expect(landingLoaded && landing as? Bool == true, "the page the user opens should load even if it matches a blocking pattern")

    failures.forEach { print("error: \($0)") }
    if failures.isEmpty { print("ok: behavior") }
    return failures.isEmpty
}

let arguments = Array(CommandLine.arguments.dropFirst())
Task { @MainActor in
    switch arguments.first {
    case "selectors":
        do {
            try await validateSelectors()
            exit(0)
        } catch {
            FileHandle.standardError.write(Data("error: \(error)\n".utf8))
            exit(1)
        }
    case "compile" where arguments.count > 1:
        exit(await compile(paths: Array(arguments.dropFirst())) ? 0 : 1)
    case "behavior" where arguments.count == 2:
        exit(await checkBehavior(path: arguments[1]) ? 0 : 1)
    default:
        FileHandle.standardError.write(Data("usage: webkit_check.swift selectors | compile <file>... | behavior <file>\n".utf8))
        exit(2)
    }
}
RunLoop.main.run()
