import SwiftUI

struct Request: Identifiable {
    let target: Target
    let command: String
    let affected: [Target]
    var id: String { command + target.id }
    var verb: String {
        switch command {
        case "root": return "Root"
        case "verify": return "Verify"
        case "unroot": return "Unroot"
        default: return "Restore"
        }
    }
    var question: String {
        if command == "full-scrub" { return "Restore \(target.title)?" }
        return "\(verb) \(target.display)?"
    }
    var explanation: String {
        let description: String
        switch command {
        case "root":
            description = "Install Kitsune Next for this instance. If present, BlueStacks’ built-in su will be removed from the shared system image for all instances. Changed images are backed up. Android will restart and macOS may request approval."
        case "verify":
            description = "Restart this instance to check Magisk, root access and the built-in root settings."
        case "unroot":
            description = "Restart this instance and remove Magisk, including its modules and scripts. The shared boot image stays in place."
        default:
            let names = affected.map(\.display).joined(separator: ", ")
            return "Remove Magisk and its modules from all \(affected.count) instances in this installation and restore the original shared images, including any removed BlueStacks su. This affects \(names). Close these instances first. macOS may request administrator approval."
        }
        return "\(target.title) · \(target.name)\n\n\(description) The previous ADB setting will be restored."
    }
}

struct Notice {
    let title: String
    let text: String
    var failed = false
}

@MainActor
final class Model: ObservableObject {
    @Published var targets: [Target] = []
    @Published var issues: [String] = []
    @Published var log: [String] = []
    @Published var busy = false
    @Published var scanning = false
    @Published var headline = ""
    @Published var detail = ""
    @Published var pending: Request?
    @Published var notice: Notice?
    @Published var verifiedID: String?
    @Published var showingDetails = false

    func scan(preservingResult: Bool = false) {
        guard !busy else { return }
        if !preservingResult {
            notice = nil
            verifiedID = nil
            log = []
        }
        issues = []
        scanning = true
        start(nil)
    }

    func ask(_ target: Target, _ command: String) {
        guard !busy else { return }
        if command == "review" { showingDetails = true; return }
        pending = Request(target: target, command: command,
                          affected: targets.filter { $0.product == target.product })
    }

    func perform(_ request: Request) {
        guard !busy else { return }
        pending = nil
        notice = nil
        verifiedID = nil
        log = []
        start(request)
    }

    private func start(_ request: Request?) {
        busy = true
        headline = request.map { "Checking \($0.target.display)…" } ?? "Checking installations…"
        detail = request == nil ? "Reading local settings" : "Validating the selected instance"
        let arguments = request.map { $0.target.arguments(for: $0.command) } ?? ["--events", "doctor"]
        DispatchQueue.global(qos: .userInitiated).async {
            let outcome = Result {
                try Engine.run(arguments) { event in
                    DispatchQueue.main.async { self.receive(event) }
                }
            }
            DispatchQueue.main.async { self.finished(outcome, request: request) }
        }
    }

    private func receive(_ event: EngineEvent) {
        if let message = event.message {
            log.append(message)
            if log.count > 160 { log.removeFirst() }
            if message.contains("authorization") { detail = "Approve the request in the macOS dialog." }
        }
        if let phase = event.phase {
            let titles = [
                "stage": "Checking Android and preparing Magisk",
                "prep": "Backing up the boot image",
                "system": "Checking the shared disk for BlueStacks su",
                "data": "Starting Android with Magisk",
                "clean": "Removing temporary files",
                "finalize": "Checking BlueStacks settings",
                "verify": "Verifying root after a cold start",
                "rollback": "Restoring the previous installation",
                "unroot": "Removing Magisk and checking cleanup",
                "restore": "Restoring the boot image"
            ]
            headline = titles[phase] ?? phase.capitalized
            detail = "Keep this window open. Android may restart."
        }
    }

    private func finished(_ outcome: Result<EngineEvent, Error>, request: Request?) {
        busy = false
        scanning = false
        do {
            let event = try outcome.get()
            guard let request else {
                guard let rows = event.targets else { throw EngineFailure.invalid }
                targets = rows
                issues = event.issues ?? []
                return
            }
            guard event.action == request.command, event.id == request.target.id,
                  event.verified == true else { throw EngineFailure.invalid }
            if request.command == "root" || request.command == "verify" {
                guard let version = event.magisk, !version.isEmpty else { throw EngineFailure.invalid }
                verifiedID = request.target.id
                notice = Notice(title: "Root verified after restart",
                                text: "\(request.target.display) · Magisk \(version)")
            } else if request.command == "unroot" {
                notice = Notice(title: "Removal verified", text: "\(request.target.display) is unrooted.")
            } else {
                notice = Notice(title: "Restore verified",
                                text: "All \(request.target.title) instances are clean.")
            }
        } catch {
            if request == nil { targets = []; issues = [error.localizedDescription]; return }
            notice = Notice(title: "Operation stopped", text: error.localizedDescription, failed: true)
        }
        scan(preservingResult: true)
    }
}
