import AppKit

// Native iconset for iconutil. Layered, rounded VM disks and a verification mark.
let directory = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
func color(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat) -> NSColor {
    NSColor(srgbRed: r, green: g, blue: b, alpha: 1)
}
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = size * scale
        let raster = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: raster)
        let context = NSGraphicsContext.current!.cgContext
        context.scaleBy(x: CGFloat(pixels) / 1024, y: CGFloat(pixels) / 1024)
        let base = NSBezierPath(roundedRect: NSRect(x: 89, y: 89, width: 846, height: 846),
                                xRadius: 192, yRadius: 192)
        context.saveGState()
        context.setShadow(offset: CGSize(width: 0, height: -16), blur: 28, color: NSColor.black.withAlphaComponent(0.26).cgColor)
        color(0.10, 0.15, 0.52).setFill()
        base.fill()
        context.restoreGState()
        NSGradient(colors: [color(0.18, 0.12, 0.62), color(0.16, 0.40, 0.92),
                            color(0.22, 0.74, 1)])!.draw(in: base, angle: 62)
        for (y, tint) in [(373.0, color(0.35,0.91,0.91)), (491.0, color(0.72,0.94,1)), (609.0, NSColor.white)] {
            let layer = NSBezierPath()
            layer.move(to: NSPoint(x: 249, y: y))
            layer.line(to: NSPoint(x: 512, y: y + 141))
            layer.line(to: NSPoint(x: 775, y: y))
            layer.line(to: NSPoint(x: 512, y: y - 141))
            layer.close()
            layer.lineJoinStyle = .round
            layer.lineWidth = 56
            context.saveGState()
            context.setShadow(offset: CGSize(width: 0, height: -16), blur: 23, color: color(0,0.1,0.52).withAlphaComponent(0.45).cgColor)
            tint.set()
            layer.stroke()
            layer.fill()
            context.restoreGState()
        }
        let mark = NSBezierPath()
        mark.move(to: NSPoint(x: 417,y: 612))
        mark.line(to: NSPoint(x: 478,y: 556))
        mark.line(to: NSPoint(x: 602,y: 664))
        mark.lineCapStyle = .round
        mark.lineJoinStyle = .round
        mark.lineWidth = 46
        color(0.12,0.33,0.86).setStroke()
        mark.stroke()
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 1 ? "" : "@2x"
        let url = directory.appendingPathComponent("icon_\(size)x\(size)\(suffix).png")
        try raster.representation(using: .png, properties: [:])!.write(to: url)
    }
}
