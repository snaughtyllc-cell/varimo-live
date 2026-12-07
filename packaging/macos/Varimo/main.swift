// Tiny menu-bar wrapper around `variant-launch`.
//
// The launcher stays the source of truth. This app only owns the process lifetime:
// it starts the launcher, waits for the URL file, opens the browser, and sends
// SIGTERM on quit so the API and web server go away with it.
//
// Build: packaging/macos/build.sh. Not sandboxed - it has to spawn Python.
import AppKit

// Bundled layout: Varimo.app/Contents/Resources/app (the frozen tree).
// Source layout (swiftc from the repo): four levels up is the repo root.
private func resourceRoot() -> URL {
    if let res = Bundle.main.resourceURL {
        let frozen = res.appendingPathComponent("app")
        if FileManager.default.fileExists(atPath: frozen.appendingPathComponent("bundle/python/bin/python3").path) {
            return frozen
        }
    }
    return URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()
}

final class Controller: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private var process: Process?
    private let urlFile = FileManager.default.temporaryDirectory
        .appendingPathComponent("varimo-url-\(UUID().uuidString)")
    private var poll: Timer?
    private var quitting = false
    private var signalSources: [DispatchSourceSignal] = []
    private var up = false
    private let repo = resourceRoot()
    // Fixed at launch: an update installs a new versioned bundle and "Show Logs"
    // must not follow it to a folder the running copy does not write to.
    private let logDir = URL(fileURLWithPath: NSHomeDirectory())
        .appendingPathComponent("Library/Application Support/Varimo/logs")

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "Varimo: starting"

        let menu = NSMenu()
        menu.addItem(NSMenuItem(title: "Open Varimo", action: #selector(openUI), keyEquivalent: "o"))
        menu.addItem(NSMenuItem(title: "Show Logs", action: #selector(showLogs), keyEquivalent: "l"))
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Quit Varimo", action: #selector(quit), keyEquivalent: "q"))
        statusItem.menu = menu

        for sig in [SIGTERM, SIGINT] {
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler { [weak self] in
                self?.quitting = true
                self?.shutdownChild()
                exit(0)
            }
            source.resume()
            signalSources.append(source)
        }

        start()
    }

    private func start() {
        let bundled = repo.appendingPathComponent("bundle/python/bin/python3")
        let launcher = FileManager.default.isExecutableFile(atPath: bundled.path)
            ? bundled
            : repo.appendingPathComponent(".venv/bin/python")
        guard FileManager.default.isExecutableFile(atPath: launcher.path) else {
            fail("no Python at \(repo.path)")
            return
        }
        let p = Process()
        p.executableURL = launcher
        p.arguments = ["-m", "variant_maker.launch", "--no-open", "--licence", "--url-file", urlFile.path]
        p.currentDirectoryURL = repo
        var env = ProcessInfo.processInfo.environment
        let bundledBin = repo.appendingPathComponent("bundle/bin").path
        env["PATH"] = "\(bundledBin):/usr/bin:/bin:/usr/sbin:/sbin"
        env["DYLD_FALLBACK_LIBRARY_PATH"] = repo.appendingPathComponent("bundle/lib").path
        // Bytecode goes outside the app: written .pyc would otherwise break the
        // signature seal, and fail entirely when run read-only from Downloads.
        env["PYTHONPYCACHEPREFIX"] = URL(fileURLWithPath: NSHomeDirectory())
            .appendingPathComponent("Library/Caches/Varimo/pyc").path
        if let keys = Bundle.main.object(forInfoDictionaryKey: "VarimoLeaseKeys") as? String {
            env["VARIMO_LEASE_KEYS"] = keys
        }
        if let hq = Bundle.main.object(forInfoDictionaryKey: "VarimoLicenceServer") as? String,
           !hq.isEmpty {
            env["VARIMO_LICENCE_SERVER"] = hq
        }
        p.environment = env
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self, self.process != nil else { return }
                self.process = nil
                self.poll?.invalidate()
                self.statusItem.button?.title = "Varimo: stopped"
                if !self.quitting {
                    self.fail(self.up ? "Varimo stopped unexpectedly; see logs."
                                      : "Varimo could not start; see logs.",
                              title: self.up ? "Varimo stopped" : "Varimo could not start")
                }
            }
        }
        do { try p.run() } catch { fail("could not start: \(error.localizedDescription)"); return }
        process = p

        poll = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            guard let self else { return }
            if let url = try? String(contentsOf: self.urlFile, encoding: .utf8),
               let parsed = URL(string: url.trimmingCharacters(in: .whitespacesAndNewlines)) {
                self.poll?.invalidate()
                self.up = true
                self.statusItem.button?.title = "Varimo"
                NSWorkspace.shared.open(parsed)
            }
        }
    }

    private func fail(_ why: String, title: String = "Varimo could not start") {
        statusItem.button?.title = "Varimo: problem"
        poll?.invalidate()
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = why
        alert.addButton(withTitle: "Show Logs")
        alert.addButton(withTitle: "Quit")
        if alert.runModal() == .alertFirstButtonReturn {
            showLogs()
        } else {
            NSApp.terminate(nil)
        }
    }

    // The URL file holds the single-use login grant, which expires in a minute.
    // Reopening the plain root uses the session cookie instead.
    @objc private func openUI() {
        guard up, let base = try? String(contentsOf: urlFile, encoding: .utf8),
              var parts = URLComponents(string: base.trimmingCharacters(in: .whitespacesAndNewlines)),
              parts.scheme == "http", parts.host == "127.0.0.1" else {
            statusItem.button?.title = "Varimo: starting"
            return
        }
        parts.fragment = nil
        parts.path = "/"
        if let root = parts.url { NSWorkspace.shared.open(root) }
    }

    @objc private func showLogs() {
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        NSWorkspace.shared.open(logDir)
    }

    @objc func quit() {
        quitting = true
        NSApp.terminate(nil)
    }

    func shutdownChild() {
        poll?.invalidate()
        guard let p = process, p.isRunning else { return }
        process = nil  // suppress the termination alert before asking it to stop
        p.terminate()  // SIGTERM; launch.py turns it into an orderly group shutdown.
        // Bounded wait: the system kills apps about five seconds after logout or
        // shutdown, so spend four and a half of them, then SIGKILL.
        for _ in 0..<45 where p.isRunning { usleep(100_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        shutdownChild()
    }
}

// Install the handlers before anything can block. SIG_IGN stops the default
// terminate so the dispatch source has time to finish the orderly shutdown.
for sig in [SIGTERM, SIGINT] { signal(sig, SIG_IGN) }
let app = NSApplication.shared
let controller = Controller()
app.delegate = controller
app.setActivationPolicy(.accessory)
app.run()
