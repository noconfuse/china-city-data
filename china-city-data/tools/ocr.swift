// ocr.swift —— 用 macOS Vision 框架做中文 OCR，输出带坐标的识别结果。
//
// 为什么要自己写：tesseract 在本机只装了 eng 语言包，中文表格识别基本不可用；
// macOS 自带的 VNRecognizeTextRequest 中文识别质量足够读统计公报里的表格图片，
// 且零额外依赖（本机有 Xcode）。
//
// 用法：
//   tools/ocr <图片路径> [--min-conf 0.3]
// 输出（TSV，一行一个文本块，供上层按 y 聚合成表格行）：
//   x<TAB>y<TAB>w<TAB>h<TAB>conf<TAB>text
// 其中 x/y/w/h 归一化到 0~1，y 已翻转为「从上到下」的屏幕坐标。

import Foundation
import Vision
import AppKit

func fail(_ msg: String) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(1)
}

var args = CommandLine.arguments
guard args.count >= 2 else {
    fail("用法: ocr <图片路径> [--min-conf 0.3]")
}
let path = args[1]
var minConf: Float = 0.0
if let i = args.firstIndex(of: "--min-conf"), i + 1 < args.count {
    minConf = Float(args[i + 1]) ?? 0.0
}

let url = URL(fileURLWithPath: path)
guard FileManager.default.fileExists(atPath: url.path) else { fail("文件不存在: \(path)") }

guard let image = NSImage(contentsOf: url) else { fail("无法读取图片: \(path)") }
var rect = NSRect(origin: .zero, size: image.size)
guard let cgImage = image.cgImage(forProposedRect: &rect, context: nil, hints: nil) else {
    fail("无法转换为 CGImage: \(path)")
}

let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "en-US"]
// 表格里的数字不容许「语言纠正」猜词，否则 1234 可能被修成别的
request.usesLanguageCorrection = false
if #available(macOS 13.0, *) {
    request.revision = VNRecognizeTextRequestRevision3
}

let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
do {
    try handler.perform([request])
} catch {
    fail("OCR 失败: \(error)")
}

guard let observations = request.results else { fail("无识别结果") }

var lines: [String] = []
for ob in observations {
    guard let top = ob.topCandidates(1).first else { continue }
    if top.confidence < minConf { continue }
    let b = ob.boundingBox  // 原点左下，y 向上
    let x = b.origin.x
    let y = 1.0 - b.origin.y - b.size.height  // 翻转成从上到下
    let text = top.string.replacingOccurrences(of: "\t", with: " ")
    lines.append(String(format: "%.4f\t%.4f\t%.4f\t%.4f\t%.3f\t%@",
                        x, y, b.size.width, b.size.height, top.confidence, text))
}
// 按 y 再按 x 排序，方便上层直接顺序消费
lines.sort { a, b in
    let fa = a.split(separator: "\t"), fb = b.split(separator: "\t")
    guard fa.count >= 2, fb.count >= 2,
          let ya = Double(fa[1]), let yb = Double(fb[1]),
          let xa = Double(fa[0]), let xb = Double(fb[0]) else { return false }
    if abs(ya - yb) > 0.008 { return ya < yb }
    return xa < xb
}
print(lines.joined(separator: "\n"))
