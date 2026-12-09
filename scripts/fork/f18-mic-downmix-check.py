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

let sine = { (i: Int, rate: Double) -> Float in 0.5 * sin(Float(i) * 2 * .pi * 440 / Float(rate)) }

func makeBuffer(channels: Int, layout: AudioChannelLayoutTag?, interleaved: Bool, int16: Bool, silent: Set<Int>) -> AVAudioPCMBuffer? {
    let rate = 48000.0
    let common: AVAudioCommonFormat = int16 ? .pcmFormatInt16 : .pcmFormatFloat32
    let format: AVAudioFormat?
    if let layout {
        format = AVAudioFormat(commonFormat: common, sampleRate: rate, interleaved: interleaved, channelLayout: AVAudioChannelLayout(layoutTag: layout)!)
    } else {
        format = AVAudioFormat(commonFormat: common, sampleRate: rate, channels: AVAudioChannelCount(channels), interleaved: interleaved)
    }
    guard let format, let b = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4800) else { return nil }
    b.frameLength = 4800
    for f in 0..<4800 {
        for c in 0..<channels {
            let v = silent.contains(c) ? 0 : sine(f, rate)
            if int16 {
                let s = Int16(v * 32767)
                if interleaved { b.int16ChannelData![0][f * channels + c] = s } else { b.int16ChannelData![c][f] = s }
            } else {
                if interleaved { b.floatChannelData![0][f * channels + c] = v } else { b.floatChannelData![c][f] = v }
            }
        }
    }
    return b
}

var rows: [[String: Any]] = []
for channels in [1, 2, 3, 4, 6] {
    var layouts: [AudioChannelLayoutTag?] = [nil]
    if channels > 2 { layouts = [kAudioChannelLayoutTag_DiscreteInOrder | AudioChannelLayoutTag(channels), kAudioChannelLayoutTag_Unknown | AudioChannelLayoutTag(channels), nil] }
    for layout in layouts {
        for interleaved in [false, true] {
            for int16 in [false, true] {
                let silentSets: [Set<Int>] = channels > 2 ? [[], [channels - 1], Set(0..<channels)] : [[]]
                for silent in silentSets {
                    var row: [String: Any] = ["channels": channels, "layout": layout.map { Int($0) } ?? -1, "interleaved": interleaved,
                                              "int16": int16, "silent": silent.count]
                    guard let b = makeBuffer(channels: channels, layout: layout, interleaved: interleaved, int16: int16, silent: silent) else {
                        row["unbuildable"] = true; rows.append(row); continue
                    }
                    ForkMicDownmix.disabled.value = false
                    let now = StreamConverter().convert(b)
                    let before = OldStreamConverter().convert(b)
                    ForkMicDownmix.disabled.value = true
                    let off = StreamConverter().convert(b)
                    ForkMicDownmix.disabled.value = false
                    row["count"] = now.count
                    row["peak"] = now.map { abs($0) }.max() ?? 0
                    row["peakBefore"] = before.map { abs($0) }.max() ?? 0
                    row["peakOff"] = off.map { abs($0) }.max() ?? 0
                    row["sameAsBefore"] = now.withUnsafeBufferPointer { a in before.withUnsafeBufferPointer { b in a.count == b.count && memcmp(a.baseAddress, b.baseAddress, a.count * 4) == 0 } }
                    rows.append(row)
                }
            }
        }
    }
}
let data = try! JSONSerialization.data(withJSONObject: rows, options: [.sortedKeys])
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
    if not check('前置／離線小程式編得過（真的 StreamConverter、ForkMicDownmix）', r.returncode == 0, r.stderr[-300:]):
        return
    out = work / 'rows.json'
    subprocess.run([str(exe), str(out)], check=True)
    rows = json.loads(out.read_text())
    (OUT / 'offline-rows.json').write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    built = [r for r in rows if not r.get('unbuildable')]
    say(f'離線：{len(rows)} 種格式，建得出來的 {len(built)} 種（3 聲道以上沒有 layout 的建不出來，AVAudioEngine 也不會給這種 buffer）')
    low = [r for r in built if r['channels'] <= 2]
    check('1、2 聲道：輸出跟修改前的 StreamConverter 逐位元組相同（F18.2）', low and all(r['sameAsBefore'] for r in low),
          f'{len(low)} 種，峰值 {sorted({round(r["peak"], 4) for r in low})}')
    multi = [r for r in built if r['channels'] > 2]
    voiced = [r for r in multi if r['silent'] < r['channels']]
    bad = [r for r in voiced if not (0.45 <= r['peak'] <= 0.55)]
    check('3、4、6 聲道（有聲音）：峰值在 0.45～0.55，含 layout 兩種、interleaved／non-interleaved、Float32／Int16、一個聲道是空的（F18.1）',
          voiced and not bad, f'{len(voiced)} 種，峰值 {min(r["peak"] for r in voiced):.4f}～{max(r["peak"] for r in voiced):.4f}；不符 {bad[:2]}')
    allsilent = [r for r in multi if r['silent'] == r['channels']]
    check('3、4、6 聲道全部是空的：輸出是 0', allsilent and all(r['peak'] == 0 for r in allsilent), f'{len(allsilent)} 種')
    zero_before = [r for r in voiced if r['peakBefore'] == 0]
    check('前置／修改前的 StreamConverter 在 3 聲道以上真的是全 0（問題存在）', len(zero_before) == len(voiced),
          f'{len(zero_before)}/{len(voiced)}')
    off_zero = [r for r in voiced if r['peakOff'] == 0]
    check('失效對照：拿掉降聲道（disabled）時 3 聲道以上峰值回到 0', len(off_zero) == len(voiced), f'{len(off_zero)}/{len(voiced)}')


def write_wav(path, channels, silent_last=False):
    rate = 48000
    frames = []
    for i in range(rate):   # 1 秒
        v = int(0.5 * 32767 * math.sin(2 * math.pi * 440 * i / rate))
        frames.append(b''.join(struct.pack('<h', 0 if (silent_last and c == channels - 1) else v) for c in range(channels)))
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
        say('--- 失效對照：maaudio downmix off（回到修正前），3 聲道一定是全 0')
        ctl('maaudio', 'downmix', 'off')
        r = run(OUT / 'tone-3ch.wav', 'control')
        ctl('maaudio', 'downmix', 'on')
        pre = check('對照／前置：回報完成、off 生效、讀到 3 聲道', r is not None and r.get('disabled') and r.get('channels') == 3, f'{r}')
        check('失效對照：拿掉降聲道時 app 內 3 聲道的峰值是 0', pre and r['peak'] == 0, f'{r}')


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
