import SwiftUI

@main
struct BlueStacksRootApp: App {
    @StateObject private var model = Model()
    @NSApplicationDelegateAdaptor(Lifecycle.self) private var lifecycle

    var body: some Scene {
        Window("BlueStacks Root", id: "main") {
            MainView(model: model)
                .onAppear {
                    lifecycle.model = model
                    if model.targets.isEmpty { model.scan() }
                }
                .background(WindowGuard(protected: model.busy && !model.scanning))
        }
        .defaultSize(width: 660, height: 430)
        .windowResizability(.contentMinSize)
        .commands {
            CommandGroup(after: .toolbar) {
                Button("Refresh Instances") { model.scan() }
                    .keyboardShortcut("r").disabled(model.busy || model.pending != nil)
                Button("Diagnostics") { model.showingDetails = true }
                    .keyboardShortcut("d")
            }
        }
    }
}

@MainActor
final class Lifecycle: NSObject, NSApplicationDelegate {
    weak var model: Model?
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if let model, model.busy && !model.scanning {
            NSSound.beep()
            return .terminateCancel
        }
        return .terminateNow
    }
}

struct WindowGuard: NSViewRepresentable {
    let protected: Bool
    func makeNSView(context: Context) -> NSView { NSView() }
    func updateNSView(_ nsView: NSView, context: Context) {
        DispatchQueue.main.async {
            nsView.window?.standardWindowButton(.closeButton)?.isEnabled = !protected
        }
    }
}

struct MainView: View {
    @ObservedObject var model: Model

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 14) {
                Image(nsImage: NSApp.applicationIconImage)
                    .resizable().frame(width: 54, height: 54)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Android instances").font(.title.bold())
                    Text("Magisk for BlueStacks on Mac").foregroundStyle(.secondary)
                }
                Spacer()
                Button { model.scan() } label: {
                    Label("Refresh", systemImage: "arrow.clockwise")
                }.disabled(model.busy)
            }
            .padding(.horizontal, 23).padding(.vertical, 18)
            Divider()
            ScrollViewReader { reader in
                ScrollView {
                    VStack(spacing: 14) {
                        if let notice = model.notice {
                            NoticeView(notice: notice)
                        }
                        if model.busy {
                            HStack(spacing: 14) {
                                ProgressView().controlSize(.small)
                                VStack(alignment: .leading, spacing: 5) {
                                    Text(model.headline).fontWeight(.medium)
                                    Text(model.detail).font(.callout).foregroundStyle(.secondary)
                                }
                                Spacer()
                                if !model.scanning {
                                    Button("Details") { model.showingDetails = true }
                                }
                            }.padding(12)
                        }
                        ForEach(model.issues, id: \.self) { issue in
                            NoticeView(notice: Notice(title: "Check installation", text: issue, failed: true))
                        }
                        if !model.targets.isEmpty {
                            VStack(spacing: 0) {
                                ForEach(model.targets) { target in
                                    if target.id != model.targets.first?.id { Divider().padding(.leading, 76) }
                                    row(target)
                                }
                            }
                            .background(Color(nsColor: .controlBackgroundColor),
                                        in: RoundedRectangle(cornerRadius: 14))
                            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(.quaternary))
                        } else if !model.busy && model.issues.isEmpty {
                            Text("Open BlueStacks once, then refresh to find your instances.")
                        }
                    }.padding(22).id("inventory")
                }.onChange(of: model.busy) { _ in
                    reader.scrollTo("inventory", anchor: .top)
                }
            }
            Divider()
            HStack {
                more
                Spacer()
                if model.busy && !model.scanning {
                    Label("Operation in progress", systemImage: "clock")
                } else if !model.targets.isEmpty {
                    Text("Verification restarts the selected instance.")
                }
            }
            .font(.callout).foregroundStyle(.secondary).padding(.horizontal, 22).padding(.vertical, 14)
        }
        .frame(minWidth: 565, minHeight: 380)
        .sheet(isPresented: $model.showingDetails) { Diagnostics(model: model) }
        .alert(item: $model.pending) { request in
            let start = { model.perform(request) }
            let label = Text(request.verb)
            let remove = ["unroot", "full-scrub"].contains(request.command)
            return Alert(title: Text(request.question), message: Text(request.explanation),
                         primaryButton: remove ? .destructive(label, action: start) : .default(label, action: start),
                         secondaryButton: .cancel())
        }
    }

    private func row(_ t: Target) -> some View {
        let verified = model.verifiedID == t.id && t.managed
        let review = t.action == "review"
        return HStack(spacing: 14) {
            Image(nsImage: NSWorkspace.shared.icon(forFile: t.app))
                .resizable().frame(width: 46, height: 46).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Text(t.display).font(.headline)
                    if t.display != t.title { Text(t.title).foregroundStyle(.secondary) }
                }
                Text("\(t.name)  ·  \(t.version)").foregroundStyle(.secondary)
                    .font(.callout).textSelection(.enabled)
                Label(verified ? "Verified this session" : t.status,
                      systemImage: verified ? "checkmark.seal.fill" : review ? "exclamationmark.circle" : "clock")
                    .foregroundStyle(verified ? Color.green : review ? Color.orange : Color.secondary)
                    .font(.callout)
            }
            Spacer()
            if review {
                Button("Review") { model.ask(t, "review") }.controlSize(.large)
            } else {
                Button(t.action == "verify" ? "Verify" : "Root") { model.ask(t, t.action) }
                    .controlSize(.large).buttonStyle(.borderedProminent)
                    .disabled(model.busy)
            }
        }.padding(.horizontal, 17).padding(.vertical, 18)
    }

    private var more: some View {
        Menu {
            Button("Diagnostics…") { model.showingDetails = true }
            ForEach(model.targets.filter(\.canUnroot)) { t in
                Divider()
                Menu("\(t.title) · \(t.name)") {
                    Button("Unroot…") { model.ask(t, "unroot") }
                    if t.action == "verify" {
                        Button("Reinstall Magisk…") { model.ask(t, "root") }
                    } else {
                        Button("Verify root…") { model.ask(t, "verify") }
                    }
                }.disabled(model.busy)
            }
            ForEach(model.targets.filter { t in
                t.canRestore && t.id == model.targets.first(where: { $0.product == t.product })?.id
            }) { t in
                Divider()
                Button("Restore all \(t.title) instances…") {
                    model.ask(t, "full-scrub")
                }.disabled(model.busy)
            }
        } label: {
            Label("More", systemImage: "ellipsis.circle")
        }.fixedSize()
    }
}

struct NoticeView: View {
    let notice: Notice
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: notice.failed ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                .foregroundStyle(notice.failed ? Color.orange : Color.green)
            VStack(alignment: .leading, spacing: 4) {
                Text(notice.title).font(.headline)
                Text(notice.text).textSelection(.enabled).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer()
        }.padding(13)
        .background((notice.failed ? Color.orange : Color.green).opacity(0.09),
                    in: RoundedRectangle(cornerRadius: 12))
    }
}

struct Diagnostics: View {
    @ObservedObject var model: Model
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Diagnostics").font(.title2.bold())
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.defaultAction)
            }
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if !model.log.isEmpty {
                        Text("Operation log").font(.headline)
                        report(model.log.joined(separator: "\n"))
                    }
                    ForEach(model.issues, id: \.self) { report($0) }
                    ForEach(model.targets) { t in
                        Text("\(t.title) · \(t.name)").font(.headline)
                        if t.backupDiscarded == true {
                            Text("Factory backups were deleted. You can still verify, root or unroot individual instances.")
                        }
                        if t.differentPayload == true {
                            Text("Unroot all instances using the previous build before installing Kitsune Next.")
                        }
                        if t.recovery {
                            Text("A transaction is pending. Review its status before restoring this installation.")
                        }
                        report(details(t))
                        if t.backupDiscarded != true && FileManager.default.fileExists(atPath: t.state) {
                            Button("Show recovery folder") {
                                NSWorkspace.shared.open(URL(fileURLWithPath: t.state, isDirectory: true))
                            }
                        }
                        Divider()
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
        }.padding(22).frame(width: 570, height: 430)
    }

    private func report(_ value: String) -> some View {
        Text(value).font(.system(.callout, design: .monospaced))
            .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
    }

    private func details(_ t: Target) -> String {
        let last = t.lastVerified.map { Date(timeIntervalSince1970: TimeInterval($0)).formatted() } ?? "Never recorded"
        let recorded = t.recorded.map { $0 ? "Rooted" : "Unrooted" } ?? "Unknown"
        return """
        BlueStacks \(t.version) · \(t.abi)
        Recorded status   \(recorded)
        Last root check   \(last)
        Built-in root     \(t.builtInRoot ? "On" : "Off")
        ADB               \(t.adbEnabled ? "On" : "Off")
        Boot image        \(t.managed ? "Managed" : "Factory")
        \(t.image)
        SHA-256  \(t.imageHash)
        APK      \(t.payloadHash)
        Settings \(t.configuration)
        Disk     \(t.data)
        Recovery \(t.state)
        """
    }
}
