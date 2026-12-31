import Foundation

struct Target: Decodable, Identifiable, Sendable {
    let id, snapshot, product, title, version, app, name, display: String
    let image, imageHash, payloadHash, data, configuration, state, abi, action: String
    let port, lastVerified: Int?
    let backupDiscarded, differentPayload: Bool?
    let recorded: Bool?
    let managed, adbEnabled, builtInRoot, recovery, canRestore, canUnroot: Bool

    var status: String {
        if recovery { return "Recovery needed" }
        if differentPayload == true { return "Previous Magisk build" }
        if recorded == true { return managed ? "Rooted at last check" : "Image replaced" }
        if recorded == false { return "Previously unrooted" }
        return managed ? "Unknown" : "Factory image"
    }

    func arguments(for command: String) -> [String] {
        var args = ["--events", "--native", "--product", product, "--app", app,
                    "--snapshot", snapshot, command, "--yes"]
        if command != "full-scrub" { args += ["--instance", name] }
        return args
    }
}

struct EngineEvent: Decodable, Sendable {
    let schema: Int
    let event: String
    let targets: [Target]?
    let issues: [String]?
    let message, phase, action, id, imageHash, magisk: String?
    let verified: Bool?
}

enum EngineFailure: LocalizedError {
    case missing, invalid, failed(String)
    var errorDescription: String? {
        switch self {
        case .missing: return "The bundled engine is missing. Reinstall BlueStacks Root."
        case .invalid: return "The engine returned an incomplete response. Refresh to check recovery."
        case .failed(let message): return message
        }
    }
}

struct EventStream {
    private var buffer = Data()
    private(set) var final: EngineEvent?

    mutating func append(_ chunk: Data, notify: (EngineEvent) -> Void) throws {
        buffer.append(chunk)
        if buffer.count > 2_000_000 { throw EngineFailure.invalid }
        while let end = buffer.firstIndex(of: 10) {
            let line = buffer[..<end]
            guard final == nil,
                  let event = try? JSONDecoder().decode(EngineEvent.self, from: line),
                  event.schema == 1 else { throw EngineFailure.invalid }
            switch event.event {
            case "log", "progress": notify(event)
            case "inventory", "error", "result": final = event
            default: throw EngineFailure.invalid
            }
            buffer.removeSubrange(...end)
        }
    }

    func finish(exit: Int32) throws -> EngineEvent {
        guard buffer.isEmpty, let final else { throw EngineFailure.invalid }
        if final.event == "error" {
            throw EngineFailure.failed(final.message ?? "Operation failed.")
        }
        if final.event == "inventory", final.targets != nil, final.issues != nil,
           exit == 0 || (exit == 1 && final.issues?.isEmpty == false) {
            return final
        }
        guard exit == 0, final.event == "result", final.verified == true,
              final.id != nil, final.action != nil else { throw EngineFailure.invalid }
        return final
    }
}

enum Engine {
    static func run(_ args: [String], notify: @escaping @Sendable (EngineEvent) -> Void) throws -> EngineEvent {
        let binary = Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/blueStackRoot")
        guard FileManager.default.isExecutableFile(atPath: binary.path) else { throw EngineFailure.missing }
        let task = Process()
        task.executableURL = binary
        task.arguments = args
        let inherited = ProcessInfo.processInfo.environment
        var env = inherited.filter { ["HOME", "TMPDIR", "USER", "LOGNAME", "LANG", "__CF_USER_TEXT_ENCODING"].contains($0.key) }
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        task.environment = env
        task.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
        let output = Pipe()
        task.standardOutput = output
        task.standardInput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        try task.run()
        var stream = EventStream()
        var broken = false
        while true {
            let data = output.fileHandleForReading.availableData
            if data.isEmpty { break }
            // Continue draining a malformed stream. Never kill an operation mid-rollback.
            if !broken {
                do { try stream.append(data, notify: notify) }
                catch { broken = true }
            }
        }
        task.waitUntilExit()
        guard !broken, task.terminationReason == .exit else { throw EngineFailure.invalid }
        return try stream.finish(exit: task.terminationStatus)
    }
}
