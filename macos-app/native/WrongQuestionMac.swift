import Cocoa
import WebKit
import Foundation
import Darwin

final class LogTailBuffer {
    private let lock = NSLock()
    private var chunks = Data()
    private let maxBytes: Int

    init(maxBytes: Int = 16 * 1024) {
        self.maxBytes = maxBytes
    }

    func append(_ data: Data) {
        guard !data.isEmpty else { return }
        lock.lock()
        defer { lock.unlock() }
        chunks.append(data)
        if chunks.count > maxBytes {
            chunks = chunks.subdata(in: (chunks.count - maxBytes)..<chunks.count)
        }
    }

    func tailText(maxLines: Int = 45) -> String {
        lock.lock()
        let snapshot = chunks
        lock.unlock()
        let text = String(data: snapshot, encoding: .utf8) ?? String(decoding: snapshot, as: UTF8.self)
        let lines = text.split(separator: "\n", omittingEmptySubsequences: false)
        return lines.suffix(maxLines).joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    var backendProcess: Process?
    var stderrPipe: Pipe?
    var stdoutPipe: Pipe?
    let stderrTail = LogTailBuffer()
    var serverPort: Int = 18770
    var downloadDestinations: [ObjectIdentifier: URL] = [:]
    var isTerminating = false

    // MARK: - 端口探测

    func isPortAvailable(_ port: Int) -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { close(fd) }

        var opt: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &opt, socklen_t(MemoryLayout<Int32>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port).bigEndian)
        addr.sin_addr = in_addr(s_addr: INADDR_ANY)

        let bindResult = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { ptr in
                Darwin.bind(fd, ptr, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        return bindResult == 0
    }

    func findFreePort(startingAt startPort: Int = 18770, maxTries: Int = 100) -> Int {
        for offset in 0..<maxTries {
            let candidate = startPort + offset
            if isPortAvailable(candidate) {
                return candidate
            }
        }
        return startPort
    }

    // MARK: - 后端启动与生命周期

    func appSupportBaseDir() -> URL {
        let fm = FileManager.default
        let base = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? fm.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support", isDirectory: true)
        return base.appendingPathComponent("WrongQuestionH5", isDirectory: true)
    }

    func resolveBundledPython(resURL: URL) -> URL {
        let fm = FileManager.default
        let candidates = [
            resURL.appendingPathComponent("backend/.venv/bin/python"),
            resURL.appendingPathComponent("backend/.venv/bin/python3"),
            resURL.appendingPathComponent("python/bin/python3"),
        ]
        for cand in candidates {
            if fm.isExecutableFile(atPath: cand.path) {
                return cand
            }
        }
        return candidates[0]
    }

    func startBackend() -> Error? {
        guard let resURL = Bundle.main.resourceURL else {
            return NSError(domain: "WrongQuestionMac", code: 1, userInfo: [NSLocalizedDescriptionKey: "无法定位应用内置资源目录 Contents/Resources"])
        }

        let fm = FileManager.default
        let supportDir = appSupportBaseDir()
        let dataDir = supportDir.appendingPathComponent("data", isDirectory: true)
        let mineruHome = supportDir.appendingPathComponent("mineru_home", isDirectory: true)
        do {
            try fm.createDirectory(at: dataDir, withIntermediateDirectories: true)
            try fm.createDirectory(at: mineruHome, withIntermediateDirectories: true)
        } catch {
            return error
        }

        let backendDir = resURL.appendingPathComponent("backend", isDirectory: true)
        let frontendDist = resURL.appendingPathComponent("frontend/dist", isDirectory: true)
        let mineruModels = resURL.appendingPathComponent("mineru_models", isDirectory: true)
        let pythonExec = resolveBundledPython(resURL: resURL)

        guard fm.isExecutableFile(atPath: pythonExec.path) else {
            return NSError(
                domain: "WrongQuestionMac",
                code: 2,
                userInfo: [NSLocalizedDescriptionKey: "未找到内置 Python 解释器：\(pythonExec.path)"]
            )
        }

        serverPort = findFreePort(startingAt: 18770, maxTries: 100)

        let proc = Process()
        proc.executableURL = pythonExec
        proc.currentDirectoryURL = backendDir
        proc.arguments = ["-m", "app", "--lan", "--port", String(serverPort)]

        var env = ProcessInfo.processInfo.environment
        let venvBin = backendDir.appendingPathComponent(".venv/bin").path
        let pyBin = resURL.appendingPathComponent("python/bin").path
        env["PATH"] = "\(venvBin):\(pyBin):/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
        env["PYTHONPATH"] = backendDir.path
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"
        env["WQH_PORT"] = String(serverPort)
        env["WQH_LAN"] = "1"
        env["WQH_DATA_DIR"] = dataDir.path
        env["WQH_FRONTEND_DIST"] = frontendDist.path
        env["MINERU_HOME"] = mineruHome.path
        env["MINERU_MODEL_BASE_DIR"] = mineruModels.path
        env["MINERU_MODEL_SOURCE"] = "local"
        env["MINERU_MODEL_SMALL_BACKEND"] = "torch"
        proc.environment = env

        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = errPipe
        self.stdoutPipe = outPipe
        self.stderrPipe = errPipe

        // 持续排空 stdout/stderr 管道，避免 64KB 缓冲区写满导致后端阻塞，同时保留 stderr 尾部用于异常排错
        outPipe.fileHandleForReading.readabilityHandler = { handle in
            _ = handle.availableData
        }
        errPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty {
                handle.readabilityHandler = nil
                return
            }
            self?.stderrTail.append(data)
        }

        do {
            try proc.run()
            self.backendProcess = proc
            return nil
        } catch {
            outPipe.fileHandleForReading.readabilityHandler = nil
            errPipe.fileHandleForReading.readabilityHandler = nil
            return error
        }
    }

    func stopBackend() {
        isTerminating = true
        stdoutPipe?.fileHandleForReading.readabilityHandler = nil
        stderrPipe?.fileHandleForReading.readabilityHandler = nil
        guard let proc = backendProcess else { return }
        if proc.isRunning {
            proc.terminate()
            let deadline = Date().addingTimeInterval(1.5)
            while proc.isRunning && Date() < deadline {
                Thread.sleep(forTimeInterval: 0.05)
            }
            if proc.isRunning {
                kill(proc.processIdentifier, SIGKILL)
            }
        }
        backendProcess = nil
    }

    // MARK: - 菜单与窗口

    func setupMainMenu() {
        let mainMenu = NSMenu()

        // 应用菜单
        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于 错题星航工作台 Mac版", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "退出 错题星航工作台 Mac版", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        // 编辑菜单（保证 WKWebView 内 ⌘C/⌘V/⌘X/⌘A/⌘Z 正常可用）
        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu

        // 视图菜单
        let viewItem = NSMenuItem()
        mainMenu.addItem(viewItem)
        let viewMenu = NSMenu(title: "显示")
        viewMenu.addItem(withTitle: "刷新页面", action: #selector(reloadPage), keyEquivalent: "r")
        viewItem.submenu = viewMenu

        NSApp.mainMenu = mainMenu
    }

    @objc func reloadPage() {
        webView?.reload()
    }

    func showStartupError(title: String, detail: String) {
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = title
        let tail = stderrTail.tailText()
        if tail.isEmpty {
            alert.informativeText = detail
        } else {
            alert.informativeText = "\(detail)\n\n--- 后端错误日志（stderr 尾部） ---\n\(tail)"
        }
        alert.addButton(withTitle: "退出")
        alert.runModal()
        NSApp.terminate(nil)
    }

    func loadingHTML() -> String {
        return """
        <!doctype html>
        <html lang="zh-CN">
        <head>
          <meta charset="utf-8" />
          <style>
            body {
              margin: 0; height: 100vh; display: flex; align-items: center; justify-content: center;
              font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif;
              background: linear-gradient(135deg, #f8fafc 0%, #eef2ff 100%); color: #1e293b;
            }
            .box { text-align: center; padding: 36px 44px; background: rgba(255,255,255,0.9); border-radius: 20px; box-shadow: 0 12px 36px rgba(30,41,59,0.08); }
            .spinner {
              width: 36px; height: 36px; margin: 0 auto 18px; border-radius: 50%;
              border: 3px solid #cbd5e1; border-top-color: #4f46e5; animation: spin 0.9s linear infinite;
            }
            @keyframes spin { to { transform: rotate(360deg); } }
            h2 { margin: 0 0 8px; font-size: 18px; font-weight: 700; }
            p { margin: 0; font-size: 13px; color: #64748b; }
          </style>
        </head>
        <body>
          <div class="box">
            <div class="spinner"></div>
            <h2>正在启动错题星航工作台…</h2>
            <p>正在初始化本地服务（端口 \(serverPort)）与离线 MinerU 4.3 引擎，请稍候</p>
          </div>
        </body>
        </html>
        """
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMainMenu()

        let rect = NSRect(x: 0, y: 0, width: 1360, height: 860)
        window = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "错题星航工作台 Mac版"
        window.minSize = NSSize(width: 1080, height: 720)
        window.center()

        let config = WKWebViewConfiguration()
        config.preferences.javaScriptCanOpenWindowsAutomatically = true

        webView = WKWebView(frame: rect, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.autoresizingMask = [.width, .height]
        window.contentView = webView
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        if let err = startBackend() {
            showStartupError(title: "无法启动本地后端服务", detail: err.localizedDescription)
            return
        }

        webView.loadHTMLString(loadingHTML(), baseURL: nil)

        let healthURL = URL(string: "http://127.0.0.1:\(serverPort)/api/health")!
        let appURL = URL(string: "http://127.0.0.1:\(serverPort)/")!

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let sessionCfg = URLSessionConfiguration.ephemeral
            sessionCfg.timeoutIntervalForRequest = 1.0
            sessionCfg.timeoutIntervalForResource = 1.5
            let session = URLSession(configuration: sessionCfg)

            let maxAttempts = 200 // 最长等待约 30 秒
            for _ in 0..<maxAttempts {
                if self.isTerminating { return }
                if let proc = self.backendProcess, !proc.isRunning {
                    DispatchQueue.main.async {
                        self.showStartupError(
                            title: "后端服务启动异常退出（退出码 \(proc.terminationStatus)）",
                            detail: "请检查以下日志排查问题："
                        )
                    }
                    return
                }

                let sem = DispatchSemaphore(value: 0)
                var healthy = false
                let task = session.dataTask(with: healthURL) { data, resp, _ in
                    if let http = resp as? HTTPURLResponse, http.statusCode == 200, let d = data, !d.isEmpty {
                        healthy = true
                    }
                    sem.signal()
                }
                task.resume()
                _ = sem.wait(timeout: .now() + 1.5)

                if healthy {
                    DispatchQueue.main.async {
                        self.webView.load(URLRequest(url: appURL))
                    }
                    return
                }
                Thread.sleep(forTimeInterval: 0.15)
            }

            DispatchQueue.main.async {
                self.showStartupError(
                    title: "后端服务启动超时（端口 \(self.serverPort)）",
                    detail: "等待 /api/health 超过 30 秒未就绪。"
                )
            }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopBackend()
    }

    // MARK: - 导出下载判定与 WKNavigationDelegate

    func isExportDownloadURL(_ url: URL) -> Bool {
        let path = url.path.lowercased()
        if path.hasSuffix("/export.gddoc.md") || path.hasSuffix(".gddoc.md") || path.hasSuffix("/export.html") {
            return true
        }
        if let comps = URLComponents(url: url, resolvingAgainstBaseURL: false),
           let items = comps.queryItems,
           items.contains(where: { $0.name == "download" && $0.value == "1" }) {
            return true
        }
        return false
    }

    func defaultSuggestedFilename(for response: URLResponse, fallback: String) -> String {
        if !fallback.isEmpty && fallback != "Unknown" && fallback != "export.html" {
            return fallback
        }
        if let url = response.url {
            let path = url.path.lowercased()
            if path.hasSuffix("/export.gddoc.md") {
                return "handout.gddoc.md"
            }
            if path.hasSuffix("/export.html") {
                let isTeacher = URLComponents(url: url, resolvingAgainstBaseURL: false)?
                    .queryItems?
                    .first(where: { $0.name == "teacher" })?.value == "1"
                return isTeacher ? "错题讲义_教师版.html" : "错题讲义_学生版.html"
            }
            if path.hasSuffix("/mistake-report.html") {
                return "错题分析报告.html"
            }
            if path.hasSuffix("/exam-report.html") {
                return "命题者出卷报告.html"
            }
        }
        return fallback.isEmpty ? "export.html" : fallback
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        preferences: WKWebpagePreferences,
        decisionHandler: @escaping (WKNavigationActionPolicy, WKWebpagePreferences) -> Void
    ) {
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download, preferences)
            return
        }
        if let url = navigationAction.request.url, isExportDownloadURL(url) {
            decisionHandler(.download, preferences)
            return
        }
        decisionHandler(.allow, preferences)
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disp = http.value(forHTTPHeaderField: "Content-Disposition"),
           disp.lowercased().contains("attachment") {
            decisionHandler(.download)
            return
        }
        if !navigationResponse.canShowMIMEType {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    // MARK: - WKUIDelegate（文件选择上传 + 新窗口/导出处理 + JS 弹窗）

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.resolvesAliases = true
        panel.beginSheetModal(for: window) { response in
            if response == .OK {
                completionHandler(panel.urls)
            } else {
                completionHandler(nil)
            }
        }
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url {
            if isExportDownloadURL(url) {
                webView.startDownload(using: navigationAction.request) { [weak self] download in
                    download.delegate = self
                }
            } else {
                NSWorkspace.shared.open(url)
            }
        }
        return nil
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "提示"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "确认"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        alert.beginSheetModal(for: window) { resp in
            completionHandler(resp == .alertFirstButtonReturn)
        }
    }

    // MARK: - WKDownloadDelegate

    func download(
        _ download: WKDownload,
        decideDestinationUsing response: URLResponse,
        suggestedFilename: String,
        completionHandler: @escaping (URL?) -> Void
    ) {
        let name = defaultSuggestedFilename(for: response, fallback: suggestedFilename)
        DispatchQueue.main.async {
            let panel = NSSavePanel()
            panel.nameFieldStringValue = name
            panel.canCreateDirectories = true
            panel.beginSheetModal(for: self.window) { resp in
                if resp == .OK, let dest = panel.url {
                    self.downloadDestinations[ObjectIdentifier(download)] = dest
                    completionHandler(dest)
                } else {
                    completionHandler(nil)
                }
            }
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        let key = ObjectIdentifier(download)
        if let dest = downloadDestinations.removeValue(forKey: key) {
            NSWorkspace.shared.activateFileViewerSelecting([dest])
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloadDestinations.removeValue(forKey: ObjectIdentifier(download))
        let nsErr = error as NSError
        if nsErr.domain == NSURLErrorDomain && nsErr.code == NSURLErrorCancelled {
            return
        }
        DispatchQueue.main.async {
            let alert = NSAlert()
            alert.alertStyle = .warning
            alert.messageText = "导出下载失败"
            alert.informativeText = error.localizedDescription
            alert.addButton(withTitle: "确定")
            alert.beginSheetModal(for: self.window, completionHandler: nil)
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
