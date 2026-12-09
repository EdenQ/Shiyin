#!/usr/bin/env python3
"""多聲道麥克風正確降成單聲道（requirements F18、fork design §F18.3）。check.sh #20。

--offline：從 repo 抽出真的 `CaptureFormat`、`StreamConverter`（Sources/Shiyin/Capture/AudioSources.swift）和
  Fork/Capture/ForkMicDownmix.swift，連同「修改前」的 StreamConverter（同一份原始碼拿掉 MA-FORK(F18) 那一行）編成小程式，
  餵 440 Hz、振幅 0.5 的正弦波：
  - 1、2、3、4、6 聲道；有 layout（DiscreteInOrder、Unknown）／沒有 layout（只有 1、2 聲道建得出來）；
    interleaved／non-interleaved；Float32／Int16；
  - 3 聲道以上：輸出峰值在 0.45～0.55；有一個聲道是空的時也一樣；全部空的是 0；
  - 1、2 聲道：輸出跟修改前的 StreamConverter 逐位元組相同；
  - 失效對照：拿掉降聲道時 3 聲道以上的峰值是 0。
<SHIYIN_HOME> <shiyinctl>：對一個已經開著、用暫存 SHIYIN_HOME、測試 bundle id 的 DEBUG 版，用 `maaudio downmix <音檔>` 把
  3、4、6 聲道的 WAV 交給 app 裡真的 StreamConverter：峰值在範圍內；--control 時 `maaudio downmix off` 峰值是 0（再 on 回來）。
  不開麥克風。
用法：python3 scripts/fork/f18-mic-downmix-check.py --offline [--out <資料夾>]
      python3 scripts/fork/f18-mic-downmix-check.py <SHIYIN_HOME> <shiyinctl> --out <資料夾> [--control]
exit 0 通過、1 不符、2 沒辦法跑。
"""
import argparse
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('home', type=Path, nargs='?')
ap.add_argument('ctl', type=Path, nargs='?')
ap.add_argument('--out', type=Path)
ap.add_argument('--offline', action='store_true')
ap.add_argument('--control', action='store_true')
args = ap.parse_args()
OUT = (args.out or Path(tempfile.mkdtemp(prefix='f18-'))).resolve()
OUT.mkdir(parents=True, exist_ok=True)
LOG = open(OUT / 'f18.log', 'w')
results = []


def say(text):
    print(text); LOG.write(text + '\n'); LOG.flush()


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    say(f'{"PASS" if ok else "FAIL"} {name}' + (f'：{detail}' if detail else ''))
    return bool(ok)


def extract(source, start_pattern):
    """從 Swift 原始碼抽出 start_pattern 開頭那一行到對應的右大括號"""
    lines = source.splitlines()
    i = next(k for k, l in enumerate(lines) if re.match(start_pattern, l))
    depth, out = 0, []
    for l in lines[i:]:
        out.append(l)
        depth += l.count('{') - l.count('}')
        if depth == 0 and '{' in ''.join(out):
            break
    return '\n'.join(out)


HARNESS = r'''
import AVFoundation
import os

let log = Logger(subsystem: "f18-harness", category: "test")
let rate48 = 48000.0

/// 每個聲道的訊號：(聲道, 全域樣本編號, 取樣率) → 值
typealias Signal = (Int, Int, Double) -> Float
func tone(_ hz: Float, _ amp: Float = 0.5) -> (Int, Double) -> Float { { i, r in amp * sin(Float(i) * 2 * .pi * hz / Float(r)) } }

enum Sample { case f32, i16, i32 }

func makeBuffer(channels: Int, layout: AudioChannelLayoutTag?, interleaved: Bool, sample: Sample, frames: Int = 4800,
                rate: Double = rate48, offset: Int = 0, signal: Signal) -> AVAudioPCMBuffer? {
    let common: AVAudioCommonFormat = sample == .f32 ? .pcmFormatFloat32 : sample == .i16 ? .pcmFormatInt16 : .pcmFormatInt32
    let format: AVAudioFormat?
    if let layout {
        format = AVAudioFormat(commonFormat: common, sampleRate: rate, interleaved: interleaved, channelLayout: AVAudioChannelLayout(layoutTag: layout)!)
    } else {
        format = AVAudioFormat(commonFormat: common, sampleRate: rate, channels: AVAudioChannelCount(channels), interleaved: interleaved)
    }
    guard let format, let b = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(frames)) else { return nil }
    b.frameLength = AVAudioFrameCount(frames)
    for f in 0..<frames {
        for c in 0..<channels {
            let v = max(-1, min(1, signal(c, offset + f, rate)))
            let k = interleaved ? f * channels + c : f
            let p = interleaved ? 0 : c
            switch sample {
            case .f32: b.floatChannelData![p][k] = v
            case .i16: b.int16ChannelData![p][k] = Int16(v * 32767)
            case .i32: b.int32ChannelData![p][k] = Int32(Double(v) * 2147483647)
            }
        }
    }
    return b
}
func layout(_ n: Int) -> AudioChannelLayoutTag { kAudioChannelLayoutTag_DiscreteInOrder | AudioChannelLayoutTag(n) }
func peak(_ a: [Float]) -> Float { a.map { abs($0) }.max() ?? 0 }
func maxJump(_ a: [Float]) -> Float { zip(a, a.dropFirst()).map { abs($1 - $0) }.max() ?? 0 }
func maxDiff(_ a: [Float], _ b: [Float]) -> Float { a.count == b.count ? zip(a, b).map { abs($0 - $1) }.max() ?? 0 : .infinity }
func same(_ a: [Float], _ b: [Float]) -> Bool { a.count == b.count && a.withUnsafeBufferPointer { x in b.withUnsafeBufferPointer { y in memcmp(x.baseAddress, y.baseAddress, a.count * 4) == 0 } } }
func reset() {
    ForkMicDownmix.disabled.value = false; ForkMicDownmix.cancelGuardDisabled.value = false; ForkMicDownmix.crossfadeDisabled.value = false
    ForkMicDownmix.channelScaleDisabled.value = false; ForkMicDownmix.formatResetDisabled.value = false
}

var out: [String: Any] = [:]

// 1. 格式矩陣：同一個正弦波，部分聲道是空的（含第 0 聲道）
var rows: [[String: Any]] = []
let sine = tone(440)
for channels in [1, 2, 3, 4, 6] {
    let layouts: [AudioChannelLayoutTag?] = channels > 2 ? [layout(channels), kAudioChannelLayoutTag_Unknown | AudioChannelLayoutTag(channels), nil] : [nil]
    for lay in layouts {
        for interleaved in [false, true] {
            for sample in [Sample.f32, .i16, .i32] {
                let silentSets: [Set<Int>] = channels > 2 ? [[], [0], [channels - 1], Set(0..<channels)] : [[]]
                for silent in silentSets {
                    var row: [String: Any] = ["channels": channels, "layout": lay.map { Int($0) } ?? -1, "interleaved": interleaved,
                                              "sample": "\(sample)", "silent": silent.count, "silentFirst": silent.contains(0)]
                    guard let b = makeBuffer(channels: channels, layout: lay, interleaved: interleaved, sample: sample,
                                             signal: { c, i, r in silent.contains(c) ? 0 : sine(i, r) }) else {
                        row["unbuildable"] = true; rows.append(row); continue
                    }
                    reset()
                    let now = StreamConverter().convert(b)
                    let before = OldStreamConverter().convert(b)
                    ForkMicDownmix.disabled.value = true
                    let off = StreamConverter().convert(b)
                    reset()
                    row["count"] = now.count; row["peak"] = peak(now); row["peakBefore"] = peak(before); row["peakOff"] = peak(off)
                    row["sameAsBefore"] = same(now, before)
                    rows.append(row)
                }
            }
        }
    }
}
out["rows"] = rows

// 2. 抵消、第 0 聲道空、兩個不同的聲音（3 聲道、Float32、non-interleaved）
func three(_ s: @escaping Signal, sample: Sample = .f32, interleaved: Bool = false) -> AVAudioPCMBuffer {
    makeBuffer(channels: 3, layout: layout(3), interleaved: interleaved, sample: sample, signal: s)!
}
var special: [String: Any] = [:]
let inverse: Signal = { c, i, r in c == 0 ? sine(i, r) : c == 1 ? -sine(i, r) : 0 }
let near: Signal = { c, i, r in c == 0 ? sine(i, r) : c == 1 ? -0.9 * sine(i, r) : 0 }
let firstSilent: Signal = { c, i, r in c == 0 ? 0 : sine(i, r) }
let t660 = tone(660)
let different: Signal = { c, i, r in c == 0 ? sine(i, r) : c == 1 ? t660(i, r) : 0 }
for (name, sig) in [("inverse", inverse), ("near", near), ("firstSilent", firstSilent), ("different", different)] {
    for sample in [Sample.f32, .i32] {
        for interleaved in [false, true] {
            reset()
            let b = three(sig, sample: sample, interleaved: interleaved)
            let conv = StreamConverter()
            let now = conv.convert(b)
            ForkMicDownmix.cancelGuardDisabled.value = true
            let noGuard = StreamConverter().convert(b)
            reset()
            var r: [String: Any] = ["peak": peak(now), "peakNoGuard": peak(noGuard), "mode": "\(ForkMicDownmix.debugState(for: conv).mode)"]
            if name == "different" {
                // 加權的預期：兩個有聲聲道的平均先做成單聲道，交給修改前的 StreamConverter
                let expected = makeBuffer(channels: 1, layout: nil, interleaved: false, sample: .f32,
                                          signal: { _, i, r in (sine(i, r) + t660(i, r)) / 2 })!
                let want = OldStreamConverter().convert(expected)
                r["maxDiffFromExpected"] = maxDiff(now, want)
            }
            special["\(name)-\(sample)-\(interleaved ? "interleaved" : "planar")"] = r
        }
    }
}
out["special"] = special

// 2b. 多條互不相關（各自在 buffer 裡整數週期）：照樣平均，輸出等於「預期的平均先做成單聲道交給修改前的 StreamConverter」
func uncorrelated(_ freqs: [Float], scaleOff: Bool) -> [String: Any] {
    reset(); ForkMicDownmix.channelScaleDisabled.value = scaleOff
    let tones = freqs.map { tone($0) }
    let b = makeBuffer(channels: freqs.count, layout: layout(freqs.count), interleaved: false, sample: .f32,
                       signal: { c, i, r in tones[c](i, r) })!
    let conv = StreamConverter()
    let now = conv.convert(b)
    let mode = "\(ForkMicDownmix.debugState(for: conv).mode)"
    reset()
    let expected = makeBuffer(channels: 1, layout: nil, interleaved: false, sample: .f32,
                              signal: { _, i, r in tones.reduce(0) { $0 + $1(i, r) } / Float(tones.count) })!
    return ["mode": mode, "maxDiffFromExpected": maxDiff(now, OldStreamConverter().convert(expected)), "peak": peak(now)]
}
let six: [Float] = [220, 330, 440, 550, 660, 770], four: [Float] = [300, 500, 700, 900]
out["uncorrelated"] = ["six": uncorrelated(six, scaleOff: false), "four": uncorrelated(four, scaleOff: false),
                       "sixScaleOff": uncorrelated(six, scaleOff: true)]

// 2c. 格式轉移：先 [x, -x, 0] 進入單一聲道，再（2 聲道、換取樣率）到 4 聲道 [x, -x, y, z]（q = 0.5，在滯後區間）
func quad(rate: Double) -> AVAudioPCMBuffer {
    let x = tone(440), y = tone(660), z = tone(880)
    return makeBuffer(channels: 4, layout: layout(4), interleaved: false, sample: .f32, frames: Int(rate / 10), rate: rate,
                      signal: { c, i, r in c == 0 ? x(i, r) : c == 1 ? -x(i, r) : c == 2 ? y(i, r) : z(i, r) })!
}
// 直接比降聲道本身的輸出（不經過重取樣：同一個 StreamConverter 的重取樣器會帶著上一個 buffer 的尾巴，那是正常的串流行為）
func monoSamples(_ b: AVAudioPCMBuffer, _ owner: AnyObject) -> [Float] {
    let m = ForkMicDownmix.monoIfNeeded(b, for: owner)
    return Array(UnsafeBufferPointer(start: m.floatChannelData![0], count: Int(m.frameLength)))
}
func transition(viaStereo: Bool, rate: Double, resetOff: Bool) -> [String: Any] {
    reset(); ForkMicDownmix.formatResetDisabled.value = resetOff
    let owner = NSObject()
    _ = monoSamples(three(inverse), owner)
    let entered = "\(ForkMicDownmix.debugState(for: owner).mode)"
    if viaStereo {
        let stereo = makeBuffer(channels: 2, layout: nil, interleaved: false, sample: .f32, signal: { _, i, r in sine(i, r) })!
        _ = ForkMicDownmix.monoIfNeeded(stereo, for: owner)   // 1／2 聲道：原樣回傳
    }
    let q = quad(rate: rate)
    let now = monoSamples(q, owner)
    let mode = "\(ForkMicDownmix.debugState(for: owner).mode)"
    reset()
    let fresh = monoSamples(q, NSObject())
    return ["entered": entered, "mode": mode, "sameAsFresh": same(now, fresh), "peak": peak(now)]
}
out["transition"] = ["via2-44100": transition(viaStereo: true, rate: 44100, resetOff: false),
                     "direct-48000": transition(viaStereo: false, rate: 48000, resetOff: false),
                     "via2-44100-resetOff": transition(viaStereo: true, rate: 44100, resetOff: true),
                     "direct-48000-resetOff": transition(viaStereo: false, rate: 48000, resetOff: true)]

// 3. 同一個 converter：2 → 3 → 2 聲道、48 kHz → 44.1 kHz
reset()
let seqConv = StreamConverter()
var seq: [[String: Any]] = []
for (channels, rate) in [(2, 48000.0), (3, 48000.0), (2, 48000.0), (3, 44100.0), (2, 44100.0)] {
    let b = makeBuffer(channels: channels, layout: channels > 2 ? layout(channels) : nil, interleaved: false, sample: .f32, rate: rate,
                       signal: { _, i, r in sine(i, r) })!
    let now = seqConv.convert(b)
    var r: [String: Any] = ["channels": channels, "rate": rate, "count": now.count, "peak": peak(now)]
    if channels <= 2 { r["sameAsFreshBefore"] = same(now, OldStreamConverter().convert(b)) }
    seq.append(r)
}
out["sequence"] = seq

// 4. 連續 buffer：反相一直持續 → 只換一次；從單一聲道換到另一條（反相）時不爆音
func run(_ signals: [Signal], fade: Bool) -> (out: [Float], switches: Int) {
    reset(); ForkMicDownmix.crossfadeDisabled.value = !fade
    let conv = StreamConverter()
    var all: [Float] = []
    for (k, s) in signals.enumerated() {
        let b = makeBuffer(channels: 3, layout: layout(3), interleaved: false, sample: .f32, frames: 4096, offset: k * 4096, signal: s)!
        all += conv.convert(b)
    }
    let sw = ForkMicDownmix.debugState(for: conv).switches
    reset()
    return (all, sw)
}
let steady = run(Array(repeating: inverse, count: 10), fade: true)
// 輸入是連續的：第 0 聲道一直是 0.25x；第 1 聲道反相、倍數 0.9 → 1.5 → 2.5。1.5 倍時第 0 聲道還有第 1 聲道能量的 1/4 以上，
// 照規則不換（穩定）；2.5 倍時換到第 1 聲道（換聲道是我們造成的，淡入要讓它平順）
let small = tone(440, 0.25)
func pair(_ k: Float) -> Signal { { c, i, r in c == 0 ? small(i, r) : c == 1 ? -k * small(i, r) : 0 } }
let switchSeq: [Signal] = [pair(0.9), pair(1.5), pair(1.5), pair(1.5), pair(2.5), pair(2.5)]
let faded = run(switchSeq, fade: true), cut = run(switchSeq, fade: false)
let reference = run(Array(repeating: { c, i, r in c == 1 ? -2.5 * small(i, r) : 0 } as Signal, count: 6), fade: true)
out["continuous"] = ["steadySwitches": steady.switches, "steadyPeak": peak(steady.out), "switchSwitches": faded.switches,
                     "maxJumpFaded": maxJump(faded.out), "maxJumpCut": maxJump(cut.out), "maxJumpNormal": maxJump(reference.out)]

// 5. 每個 buffer（4096 樣本、48 kHz、Float32 non-interleaved）的處理時間
var timing: [String: Double] = [:]
for (channels, name, sig) in [(3, "inverse", inverse), (3, "different", different), (6, "same", { _, i, r in sine(i, r) } as Signal)] {
    reset()
    let b = makeBuffer(channels: channels, layout: layout(channels), interleaved: false, sample: .f32, frames: 4096, signal: sig)!
    let owner = NSObject()
    _ = ForkMicDownmix.monoIfNeeded(b, for: owner)
    let n = 300
    let start = DispatchTime.now().uptimeNanoseconds
    for _ in 0..<n { _ = ForkMicDownmix.monoIfNeeded(b, for: owner) }
    timing["\(channels)ch-\(name)"] = Double(DispatchTime.now().uptimeNanoseconds - start) / 1e6 / Double(n)
}
out["timingMsPerBuffer"] = timing
let data = try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
FileManager.default.createFile(atPath: CommandLine.arguments[1], contents: data)
'''


def offline():
    src = (ROOT / 'Sources/Shiyin/Capture/AudioSources.swift').read_text()
    marker = '// MA-FORK(F18)'
    capture = extract(src, r'^enum CaptureFormat \{')
    conv = extract(src, r'^final class StreamConverter \{')
    if marker not in conv:
        check('前置／StreamConverter 裡有 F18 的接點', False)
        return
    old = '\n'.join(l for l in conv.splitlines() if marker not in l).replace('final class StreamConverter', 'final class OldStreamConverter')
    work = OUT / 'harness'
    work.mkdir(exist_ok=True)
    (work / 'Extracted.swift').write_text('import AVFoundation\n' + capture + '\n' + conv + '\n' + old + '\n')
    (work / 'main.swift').write_text(HARNESS)
    files = [work / 'main.swift', work / 'Extracted.swift', ROOT / 'Sources/Shiyin/Fork/Capture/ForkMicDownmix.swift',
             ROOT / 'Sources/Shiyin/Fork/DF5/LockedValue.swift']
    exe = work / 'harness'
    r = subprocess.run(['xcrun', 'swiftc', '-O', '-D', 'DEBUG', '-module-cache-path', str(work / 'mc'), '-o', str(exe), *map(str, files)],
                       capture_output=True, text=True)
    (work / 'build.log').write_text(r.stdout + r.stderr)
    if not check('前置／離線小程式編得過（真的 StreamConverter、ForkMicDownmix）', r.returncode == 0, r.stderr[-400:]):
        return
    out = work / 'result.json'
    subprocess.run([str(exe), str(out)], check=True)
    res = json.loads(out.read_text())
    (OUT / 'offline-result.json').write_text(json.dumps(res, ensure_ascii=False, indent=1))
    rows = res['rows']
    built = [r for r in rows if not r.get('unbuildable')]
    say(f'離線：格式矩陣 {len(rows)} 種，建得出來的 {len(built)} 種（Float32／Int16／Int32；3 聲道以上沒有 layout 的建不出來）')
    low = [r for r in built if r['channels'] <= 2]
    check('1、2 聲道：輸出跟修改前的 StreamConverter 逐位元組相同（F18.2）', low and all(r['sameAsBefore'] for r in low),
          f'{len(low)} 種，峰值 {sorted({round(r["peak"], 4) for r in low})}')
    multi = [r for r in built if r['channels'] > 2]
    voiced = [r for r in multi if r['silent'] < r['channels']]
    bad = [r for r in voiced if not (0.45 <= r['peak'] <= 0.55)]
    check('3、4、6 聲道（有聲音，含第 0 聲道空的、最後一個空的、Int32）：峰值在 0.45～0.55',
          voiced and not bad, f'{len(voiced)} 種（第 0 聲道空的 {sum(r["silentFirst"] for r in voiced)} 種、Int32 {sum(r["sample"] == "i32" for r in voiced)} 種），'
          f'峰值 {min(r["peak"] for r in voiced):.4f}～{max(r["peak"] for r in voiced):.4f}；不符 {bad[:2]}')
    allsilent = [r for r in multi if r['silent'] == r['channels']]
    check('3、4、6 聲道全部是空的：輸出是 0', allsilent and all(r['peak'] == 0 for r in allsilent), f'{len(allsilent)} 種')
    check('前置／修改前的 StreamConverter 在 3 聲道以上真的是全 0（問題存在）', all(r['peakBefore'] == 0 for r in voiced),
          f'{sum(r["peakBefore"] == 0 for r in voiced)}/{len(voiced)}')
    check('失效對照：拿掉降聲道（disabled）時 3 聲道以上峰值回到 0', all(r['peakOff'] == 0 for r in voiced),
          f'{sum(r["peakOff"] == 0 for r in voiced)}/{len(voiced)}')

    sp = res['special']
    for kind, label in (('inverse', '等幅反相 [x, -x, 0]'), ('near', '接近反相 [x, -0.9x, 0]')):
        cases = {k: v for k, v in sp.items() if k.startswith(kind + '-')}
        check(f'{label}：改用一條有聲聲道、峰值在 0.45～0.55（Float32／Int32、interleaved／planar）',
              cases and all(0.45 <= v['peak'] <= 0.55 and v['mode'].startswith('channel') for v in cases.values()),
              '；'.join(f'{k} {v["peak"]:.4f} {v["mode"]}' for k, v in cases.items()))
    inv = {k: v for k, v in sp.items() if k.startswith('inverse-')}
    check('失效對照：拿掉抵消保護（nocancel）時等幅反相的峰值是 0', inv and all(v['peakNoGuard'] == 0 for v in inv.values()),
          '；'.join(f'{k} {v["peakNoGuard"]:.4f}' for k, v in inv.items()))
    fs = {k: v for k, v in sp.items() if k.startswith('firstSilent-')}
    check('第 0 聲道空的 [0, x, x]：照樣平均、峰值 0.45～0.55', fs and all(0.45 <= v['peak'] <= 0.55 and v['mode'] == 'mix' for v in fs.values()),
          '；'.join(f'{k} {v["peak"]:.4f} {v["mode"]}' for k, v in fs.items()))
    df = {k: v for k, v in sp.items() if k.startswith('different-')}
    check('兩個不同的聲音 [440 Hz, 660 Hz, 0]：照樣平均，輸出等於加權預期（平均先做成單聲道交給修改前的 StreamConverter）',
          df and all(v['mode'] == 'mix' and v['maxDiffFromExpected'] < 1e-4 for v in df.values()),
          '；'.join(f'{k} 差 {v["maxDiffFromExpected"]:.2e}' for k, v in df.items()))

    seq = res['sequence']
    check('同一個 converter 依序 2→3→2 聲道、48 kHz→44.1 kHz：每段都有聲音，2 聲道那幾段跟修改前逐位元組相同',
          all(0.45 <= r['peak'] <= 0.55 and r['count'] > 0 for r in seq) and all(r['sameAsFreshBefore'] for r in seq if r['channels'] <= 2),
          '；'.join(f'{r["channels"]}ch {int(r["rate"])}Hz 峰值 {r["peak"]:.4f}' for r in seq))

    c = res['continuous']
    check('連續 10 個反相的 buffer：只換一次模式（穩定）、峰值 0.45～0.55', c['steadySwitches'] == 1 and 0.45 <= c['steadyPeak'] <= 0.55,
          f'換 {c["steadySwitches"]} 次、峰值 {c["steadyPeak"]:.4f}')
    limit = c['maxJumpNormal'] * 1.5
    check('第 1 聲道漸強時：1.5 倍不換（穩定）、2.5 倍換到第 1 聲道，共換 2 次（一開始平均→第 0 聲道、第 0→第 1）',
          c['switchSwitches'] == 2, f'換 {c["switchSwitches"]} 次')
    check('換聲道（第 0 聲道 → 反相的第 1 聲道）時淡入、沒有爆音：相鄰樣本的跳動不超過較大那條波形的 1.5 倍',
          c['maxJumpFaded'] <= limit, f'淡入 {c["maxJumpFaded"]:.4f}、較大那條本身 {c["maxJumpNormal"]:.4f}、上限 {limit:.4f}')
    check('失效對照：不淡入（直接切）時跳動超過上限', c['maxJumpCut'] > limit, f'直接切 {c["maxJumpCut"]:.4f}、上限 {limit:.4f}')

    u = res['uncorrelated']
    for key, label in (('six', '6 條不相關（220～770 Hz）'), ('four', '4 條不相關（300～900 Hz）')):
        v = u[key]
        check(f'{label}：照樣平均，輸出等於加權預期（REV2-B1）', v['mode'] == 'mix' and v['maxDiffFromExpected'] < 1e-4,
              f'模式 {v["mode"]}、跟預期差 {v["maxDiffFromExpected"]:.2e}、峰值 {v["peak"]:.4f}')
    v = u['sixScaleOff']
    check('失效對照：拿掉 N 校正時 6 條不相關被當成抵消（只留一條、跟加權預期不同）',
          v['mode'] != 'mix' and v['maxDiffFromExpected'] > 1e-2, f'模式 {v["mode"]}、跟預期差 {v["maxDiffFromExpected"]:.2e}')
    tr = res['transition']
    for key, label in (('via2-44100', '單一聲道 → 2 聲道 → 4 聲道（44.1 kHz）'), ('direct-48000', '單一聲道 → 4 聲道（48 kHz）')):
        v = tr[key]
        check(f'前置／{label}：一開始真的進入單一聲道', v['entered'].startswith('channel'), v['entered'])
        check(f'{label}：重新判斷，4 聲道那段是平均、降聲道的輸出跟全新的狀態逐位元組相同（REV2-B1）',
              v['mode'] == 'mix' and v['sameAsFresh'], f'模式 {v["mode"]}、相同 {v["sameAsFresh"]}、峰值 {v["peak"]:.4f}')
        w = tr[key + '-resetOff']
        check(f'失效對照：拿掉格式重設時 {label} 沿用舊的聲道（不同於全新的狀態）',
              w['mode'].startswith('channel') and not w['sameAsFresh'], f'模式 {w["mode"]}、相同 {w["sameAsFresh"]}')

    t = res['timingMsPerBuffer']
    say('效能：每個 buffer（4096 樣本、48 kHz、Float32）的降聲道時間 ' + '、'.join(f'{k} {v:.3f} ms' for k, v in sorted(t.items()))
        + f'（一個 buffer 是 {4096 / 48:.1f} ms 的聲音）')
    check('效能：每個 buffer 的降聲道時間不到 buffer 長度的 5%（85 ms 的 5% ≈ 4.3 ms）', all(v < 4.3 for v in t.values()),
          '、'.join(f'{k} {v:.3f} ms' for k, v in sorted(t.items())))


def write_wav(path, channels, silent_last=False, inverse=False):
    rate = 48000
    frames = []
    for i in range(rate):   # 1 秒
        v = int(0.5 * 32767 * math.sin(2 * math.pi * 440 * i / rate))
        def value(c):
            if inverse:
                return v if c == 0 else -v if c == 1 else 0
            return 0 if (silent_last and c == channels - 1) else v
        frames.append(b''.join(struct.pack('<h', value(c)) for c in range(channels)))
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(channels); w.setsampwidth(2); w.setframerate(rate); w.writeframes(b''.join(frames))


def in_app():
    ctl = lambda *a: subprocess.run([str(args.ctl), *map(str, a)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def run(path, tag):
        out = OUT / f'app-{tag}.json'
        out.unlink(missing_ok=True)
        ctl('maaudio', 'downmix', path, out)
        end = time.monotonic() + 20
        while time.monotonic() < end and not (out.exists() and out.stat().st_size > 0):
            time.sleep(0.3)
        time.sleep(0.2)
        return json.loads(out.read_text()) if out.exists() else None

    ctl('maaudio', 'downmix', 'on')
    cases = [(3, False), (4, False), (6, False), (3, True)]
    inv = OUT / 'tone-3ch-inverse.wav'
    write_wav(inv, 3, inverse=True)
    r = run(inv, 'inverse')
    if check('前置／app 內 3 聲道反相：回報完成、讀到 3 聲道', r is not None and r.get('channels') == 3, f'{r}'):
        check('app 內 3 聲道反相 [x, -x, 0]：峰值 0.45～0.55（改用一條有聲聲道）', 0.45 <= r['peak'] <= 0.55, f'峰值 {r["peak"]:.4f}、換 {r.get("switches")} 次')
    for channels, silent in cases:
        wav = OUT / f'tone-{channels}ch{"-silentlast" if silent else ""}.wav'
        write_wav(wav, channels, silent)
        r = run(wav, f'{channels}-{silent}')
        if not check(f'前置／app 內 {channels} 聲道{"（最後一個聲道空的）" if silent else ""}：回報完成、讀到 {channels} 聲道',
                     r is not None and r.get('channels') == channels and not r.get('disabled'), f'{r}'):
            continue
        check(f'app 內 {channels} 聲道{"（最後一個聲道空的）" if silent else ""}：真的 StreamConverter 輸出約 16000 個樣本、峰值 0.45～0.55',
              15500 <= r['samples'] <= 16500 and 0.45 <= r['peak'] <= 0.55, f'樣本 {r["samples"]}、峰值 {r["peak"]:.4f}')
    if args.control:
        say('--- 失效對照：maaudio downmix off（回到修正前）3 聲道一定是全 0；nocancel（拿掉抵消保護）反相一定是 0')
        ctl('maaudio', 'downmix', 'off')
        r = run(OUT / 'tone-3ch.wav', 'control')
        ctl('maaudio', 'downmix', 'on')
        pre = check('對照／前置：回報完成、off 生效、讀到 3 聲道', r is not None and r.get('disabled') and r.get('channels') == 3, f'{r}')
        check('失效對照：拿掉降聲道時 app 內 3 聲道的峰值是 0', pre and r['peak'] == 0, f'{r}')
        ctl('maaudio', 'downmix', 'nocancel')
        r = run(OUT / 'tone-3ch-inverse.wav', 'control-nocancel')
        ctl('maaudio', 'downmix', 'cancel')
        pre = check('對照／前置：回報完成、nocancel 生效、讀到 3 聲道', r is not None and r.get('cancelGuardDisabled') and r.get('channels') == 3, f'{r}')
        check('失效對照：拿掉抵消保護時 app 內 3 聲道反相的峰值是 0', pre and r['peak'] == 0, f'{r}')


if args.offline:
    offline()
elif args.home and args.ctl:
    if not (args.home / 'shiyin.sqlite').exists():
        sys.exit('DEBUG 版要先用這個 SHIYIN_HOME 開著')
    offline()
    in_app()
else:
    ap.print_usage(); sys.exit(2)
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / 'summary.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
