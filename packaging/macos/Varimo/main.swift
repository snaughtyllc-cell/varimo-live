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
    private let repo = resourceRoot()

    func applicationDidFinishLaunching(_ notification: Notification) {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "Varimo: starting"

        let menu = NSMenu()
        menu.addItem(NSMenuItem(title: "Open Varimo", action: #selector(openUI), keyEquivalent: "o"))
        menu.addItem(NSMenuItem(title: "Show Logs", action: #selector(showLogs), keyEquivalent: "l"))
        menu.addItem(.separator())
        menu.addItem(NSMenuItem(title: "Quit Varimo", action: #selector(quit), keyEquivalent: "q"))
        statusItem.menu = menu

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
                self.statusItem.button?.title = "Varimo: stopped"
                self.fail("launcher exited (\(proc.terminationStatus)); see logs")
            }
        }
        do { try p.run() } catch { fail("could not start: \(error.localizedDescription)"); return }
        process = p

        poll = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            guard let self else { return }
            if let url = try? String(contentsOf: self.urlFile, encoding: .utf8),
               let parsed = URL(string: url.trimmingCharacters(in: .whitespacesAndNewlines)) {
                self.poll?.invalidate()
                self.statusItem.button?.title = "Varimo"
                NSWorkspace.shared.open(parsed)
            }
        }
    }

    private func fail(_ why: String) {
        statusItem.button?.title = "Varimo: problem"
        let alert = NSAlert()
        alert.messageText = "Varimo could not start"
        alert.informativeText = why
        alert.addButton(withTitle: "Show Logs")
        alert.addButton(withTitle: "Quit")
        if alert.runModal() == .alertFirstButtonReturn { showLogs() }
    }

    @objc private func openUI() {
        if let url = try? String(contentsOf: urlFile, encoding: .utf8),
           let parsed = URL(string: url.trimmingCharacters(in: .whitespacesAndNewlines)) {
            NSWorkspace.shared.open(parsed)
        }
    }

    @objc private func showLogs() {
        let dir = repo.appendingPathComponent(".vmdata/logs")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        NSWorkspace.shared.open(dir)
    }

    @objc private func quit() { NSApp.terminate(nil) }

    func applicationWillTerminate(_ notification: Notification) {
        poll?.invalidate()
        guard let p = process, p.isRunning else { return }
        p.terminate()  // SIGTERM; launch.py turns it into an orderly group shutdown.
        // Give the launcher a bounded moment to reap the API and web server.
        for _ in 0..<60 where p.isRunning { usleep(100_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
    }
}

let app = NSApplication.shared
let controller = Controller()
app.delegate = controller
app.setActivationPolicy(.accessory)
app.run()
