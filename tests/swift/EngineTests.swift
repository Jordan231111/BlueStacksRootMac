import Foundation

@main
struct EngineTests {
    static func mustFail(_ operation: () throws -> Void) {
        do {
            try operation()
            fatalError("An invalid engine response was accepted")
        } catch { }
    }

    static func main() throws {
        let sample = #"{"schema":1,"event":"inventory","targets":[{"name":"Example","product":"desktop","title":"BlueStacks Desktop","display":"A test VM","id":"A","snapshot":"confirmed","app":"/A B.app","version":"a","image":"a.img","imageHash":"x","payloadHash":"y","data":"disk","configuration":"conf","state":"folder","abi":"arm64","managed":true,"adbEnabled":false,"builtInRoot":false,"action":"verify","recovery":false,"canRestore":true,"canUnroot":true,"recorded":true}],"issues":[]}"#
        let progress = #"{"schema":1,"event":"progress","phase":"verify","message":"Test ✓"}"#
        let success = #"{"schema":1,"event":"result","action":"verify","id":"A","verified":true,"magisk":"test"}"#
        var stream = EventStream()
        var messages = [String]()
        for byte in (progress + "\n" + sample + "\n").utf8 {
            try stream.append(Data([byte])) { messages.append($0.message ?? "") }
        }
        let inventory = try stream.finish(exit: 0)
        precondition(messages == ["Test ✓"])
        let row = inventory.targets![0]
        precondition(row.status == "Rooted at last check")
        precondition(row.arguments(for: "verify") == [
            "--events", "--native", "--product", "desktop", "--app", "/A B.app",
            "--snapshot", "confirmed", "verify", "--yes", "--instance", "Example"
        ])
        precondition(!row.arguments(for: "full-scrub").contains("--instance"))
        let request = Request(target: row, command: "full-scrub", affected: [row])
        precondition(request.explanation.contains("A test VM"))
        var operation = EventStream()
        try operation.append(Data((progress + "\n" + success + "\n").utf8)) { _ in }
        let result = try operation.finish(exit: 0)
        precondition(result.verified == true)
        mustFail { _ = try operation.finish(exit: 1) }
        for bad in [success, progress + "\n", success + "\n" + success + "\n",
                    sample.replacingOccurrences(of: "schema\":1", with: "schema\":2") + "\n",
                    success.replacingOccurrences(of: "true", with: "false") + "\n",
                    #"{"schema":1,"event":"error","message":"cancelled"}"# + "\n", "bad\n"] {
            mustFail {
                var malformed = EventStream()
                try malformed.append(Data(bad.utf8)) { _ in }
                _ = try malformed.finish(exit: 0)
            }
        }
        print("Swift engine protocol and confirmation checks passed")
    }
}
