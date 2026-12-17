#!/usr/bin/env python3
"""F25 開始錄音時先暫停麥克風（fork design §F25.5）。check.sh #28。

  離線（不開 app）：真的 ForkStartMicPaused.swift、LockedValue.swift 加上 AudioSource／MicrophoneInput／log 的替身，
    用 swiftc（-D DEBUG）編成小程式：條件成立時讀 UID 後送進去的樣本變成 0、release 後原樣；
    條件不成立（開始但不擋、錄音中、沒有 onInterruption、不在主執行緒）從頭原樣；同一個音源只判斷一次。
    debugEarlySamples（讀 UID 時立刻送 1600 個非零樣本）也被擋成 0。
    --control：holdDisabled = true 時擋不住，「擋成 0」那條判成不符，debugEarlySamples 的樣本原樣送出。
    合成 PCM 跑真的 judge_on：正常、讀回晚要過；繼續前 0.4～0.5、0.1～0.2 秒、開頭有聲音要判成不符。
  上游的先後：Recorder.begin 裡 `.onSamples =` 在 `.start()` 之前，`isRecording = true`、`onStarted?()` 在 `.start()` 之後；
    MicrophoneSource、FileSource 的 start() 在開始收音（installTap、engine.start()、送資料的工作）之前讀 deviceUID。--control 時改錯順序的副本都要判成不符。
  app 內（已經開著、用暫存 SHIYIN_HOME 的隔離 DEBUG 版，一次啟動）：mastartmic setting on|off 只在記憶體蓋過設定，
    record-sim 40 秒的測試音（兩個聲道都有聲音）；mastartmic early on：要擋時在 onStarted 之前固定先從麥克風送 0.1 秒非零樣本：
      開著、雙聲道：擋住攔到這段（zeroed ≥ 1600、錄音檔開頭 0.15 秒麥克風是 0）；一開始 micPaused；
        「繼續前」用 mic_pauses 的結束時間定位，查到結束前 RESUME_TOL（讀回的 elapsed 只另外檢查晚多少）；約 6 秒 micpause off；錄音檔麥克風聲道 0 秒～繼續前是 0、之後有聲音，電腦聲音一直有；
        mic_pauses 一筆、從 0 秒開始。
      關著、雙聲道：開頭兩個聲道都有聲音、沒有 mic_pauses。
      開著、只錄麥克風：開頭有聲音、沒有暫停、沒有 mic_pauses。
    --control：mastartmic hold off（只關擋住）＋設定開著：開頭 0.15 秒麥克風漏出那段非零樣本、zeroed 0，「開著、雙聲道」的判斷判成不符，
        但 micPaused 和從 0 秒起的 mic_pauses 仍在（onStarted 的交接照做）；
      mastartmic off（整個 F25 不做）＋設定開著：開頭麥克風有聲音，「開著、雙聲道」的判斷判成不符。
用法：python3 scripts/fork/f25-start-mic-paused-check.py [<SHIYIN_HOME> <shiyinctl>] [--out <資料夾>] [--control] [--offline-only]
只讀寫 <SHIYIN_HOME> 和輸出資料夾；不開麥克風。exit 0 通過、1 不符。
"""
import argparse
import json
import math
import re
import sqlite3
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
ap.add_argument('--control', action='store_true')
ap.add_argument('--offline-only', action='store_true')
args = ap.parse_args()
OUT = (args.out or Path(tempfile.mkdtemp(prefix='f25-'))).resolve()
OUT.mkdir(parents=True, exist_ok=True)
LOG = open(OUT / 'f25.log', 'w')
results = []
SILENT_PEAK = 4      # 暫停時麥克風聲道的峰值上限（AAC 解碼的雜訊是 0～1）
LOUD_PEAK = 1000     # 有聲音的峰值下限（測試音約 9800）
EARLY = 1600         # mastartmic early on：要擋時在 onStarted 之前先送的樣本數（0.1 秒）
# 「繼續前都是 0」的截止：DB 的 mic_pauses 結束時間（elapsed＝writer.recordedSeconds＝收到最多的聲道的樣本數，
# 0.05 秒一次的 tick 更新）。mastartmic early 讓麥克風聲道一直多 1600 個，所以那個值就是麥克風聲道的位置，
# 解除靜音後下一個音段才有聲音：麥克風開始有聲音的位置 ≥ DB 結束。2026-12-16、12-17 三場實測差 0 個樣本（WAV）。
# 容差留一個模擬音段（0.1 秒，聲道送達的先後）；錄音已經壓成 m4a 時再加一個 AAC 音框（1024／16000 ≈ 0.064 秒）
RESUME_TOL = 0.1
AAC_FRAME = 0.07
AFTER_GAP = 0.3      # 繼續之後這麼久起要有聲音（晚一個音段＋tick）
READBACK_MAX = 1.5   # 讀回的 elapsed（micpause off 後 0.5 秒＋輪詢）比 DB 結束晚的上限；實測 0.7～0.8 秒
MARGIN = 0.75        # 繼續的時間點前後不判斷（elapsed 和寫進檔的時間差）


def say(text):
    print(text); LOG.write(text + '\n'); LOG.flush()


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    say(f'{"PASS" if ok else "FAIL"} {name}' + (f'：{detail}' if detail else ''))
    return bool(ok)


# ---------------- 離線：真的 ForkStartMicPaused.swift ----------------

STUBS = r"""
import Foundation
import os
let log = Logger(subsystem: "f25-check", category: "hold")
protocol AudioSource: AnyObject {
    var onSamples: (([Float]) -> Void)? { get set }
    var onInterruption: ((_ counted: Bool) -> Void)? { get set }
}
protocol MicrophoneInput: AudioSource { var deviceUID: String { get set } }
"""

MAIN = r"""
import Foundation
final class FakeMic: MicrophoneInput {
    var onSamples: (([Float]) -> Void)?
    var onInterruption: ((_ counted: Bool) -> Void)?
    let slot = ForkStartMicPaused.Slot()
    var deviceUID: String { get { slot.prepareOnce(self); return "" } set {} }   // 等於 @ForkMicUID 讀 UID 時
}
ForkStartMicPaused.holdDisabled.value = CommandLine.arguments.contains("--holdoff")
nonisolated(unsafe) var asked = 0
nonisolated(unsafe) var answer: Bool? = true
ForkStartMicPaused.decide.value = { asked += 1; return answer }

/// 一個音源：設好 onSamples（上游交給 writer）、onInterruption，讀 UID，送 [0.5, -0.5]；回傳收到的
func run(_ want: Bool?, interruption: Bool = true, offMain: Bool = false, releaseAfterFirst: Bool = false) -> [String: Any] {
    answer = want
    asked = 0
    ForkStartMicPaused.armed.value = nil
    let mic = FakeMic()
    var got: [[Float]] = []
    mic.onSamples = { got.append($0) }
    if interruption { mic.onInterruption = { _ in } }
    if offMain {
        let done = DispatchSemaphore(value: 0)
        DispatchQueue.global().async { _ = mic.deviceUID; done.signal() }
        done.wait()
    } else {
        _ = mic.deviceUID
    }
    _ = mic.deviceUID   // 第二次讀（restart 的 start()）：不再判斷
    let armed = ForkStartMicPaused.armed.value != nil
    mic.onSamples?([0.5, -0.5])
    if releaseAfterFirst { ForkStartMicPaused.armed.exchange(nil)?.release() }
    mic.onSamples?([0.5, -0.5])
    var late: [Float]? = nil
    if !interruption {   // 試錄聲音不設 onInterruption：之後設了再讀時才判斷
        mic.onInterruption = { _ in }
        answer = true
        _ = mic.deviceUID
        mic.onSamples?([0.5, -0.5])
        late = got.last
        ForkStartMicPaused.armed.exchange(nil)?.release()
    }
    return ["asked": asked, "armed": armed, "first": got[0], "second": got[1], "late": late as Any]
}
/// DEBUG 的 debugEarlySamples：判斷要擋後、開始收音前立刻送一段非零樣本；回傳收到的筆數、樣本數、峰值
func early() -> [String: Any] {
    answer = true
    ForkStartMicPaused.armed.value = nil
    ForkStartMicPaused.debugEarlySamples.value = true
    defer { ForkStartMicPaused.debugEarlySamples.value = false }
    let mic = FakeMic()
    var got: [[Float]] = []
    mic.onSamples = { got.append($0) }
    mic.onInterruption = { _ in }
    _ = mic.deviceUID
    let peak = got.flatMap { $0 }.map(abs).max() ?? -1
    ForkStartMicPaused.armed.exchange(nil)?.release()
    return ["buffers": got.count, "samples": got.map(\.count).reduce(0, +), "peak": peak,
            "zeroed": ForkStartMicPaused.debugLastHold.value?.zeroed.value ?? -1]
}
let result: [String: Any] = [
    "early": early(),
    "hold": run(true, releaseAfterFirst: true),
    "start-no-hold": run(false),
    "recording": run(nil),
    "off-main": run(true, offMain: true),
    "no-interruption": run(true, interruption: false),
]
print(String(data: try! JSONSerialization.data(withJSONObject: result, options: [.sortedKeys]), encoding: .utf8)!)
"""


def offline():
    say('--- 離線：真的 ForkStartMicPaused.swift')
    work = OUT / 'harness'
    work.mkdir(exist_ok=True)
    (work / 'stubs.swift').write_text(STUBS)
    (work / 'main.swift').write_text(MAIN)
    exe = work / 'f25-hold'
    srcs = [ROOT / 'Sources/Shiyin/Fork/Capture/ForkStartMicPaused.swift', ROOT / 'Sources/Shiyin/Fork/DF5/LockedValue.swift',
            work / 'stubs.swift', work / 'main.swift']
    r = subprocess.run(['xcrun', 'swiftc', '-D', 'DEBUG', '-swift-version', '5', '-o', str(exe), *map(str, srcs)], capture_output=True, text=True)
    (work / 'build.log').write_text(r.stdout + r.stderr)
    if not check('離線／前置：swiftc 編成小程式', r.returncode == 0, f'{work / "build.log"}'):
        return

    def runs(*extra):
        p = subprocess.run([str(exe), *extra], capture_output=True, text=True, timeout=60)
        return json.loads(p.stdout)

    def judge(d, label):
        zero, tone = [0.0, 0.0], [0.5, -0.5]
        h = d['hold']
        held = check(f'{label}條件成立：讀 UID 後擋成同樣長度的 0、只判斷一次、記成這場擋住的', h['first'] == zero and h['asked'] == 1 and h['armed'], f'{h}')
        check(f'{label}放開之後原樣送', h['second'] == tone, f'{h["second"]}')
        s = d['start-no-hold']
        check(f'{label}開始但不擋（設定關、不是雙音源）：從頭原樣、不記', s['first'] == tone and s['second'] == tone and not s['armed'], f'{s}')
        r = d['recording']
        check(f'{label}錄音中（換麥克風、重新連接）：不擋', r['first'] == tone and not r['armed'], f'{r}')
        o = d['off-main']
        check(f'{label}不在主執行緒（背景佇列的重新連接）：不判斷、不擋', o['first'] == tone and o['asked'] == 0 and not o['armed'], f'{o}')
        n = d['no-interruption']
        check(f'{label}沒有 onInterruption（試錄聲音）：不擋；之後設了再讀才判斷', n['first'] == tone and n['late'] == zero, f'{n}')
        e = d['early']
        check(f'{label}debugEarlySamples：讀 UID 時立刻送的 1600 個非零樣本被擋成 0', e['buffers'] == 1 and e['samples'] == 1600
              and e['peak'] == 0 and e['zeroed'] == 1600, f'{e}')
        return held

    judge(runs(), '離線：')
    judge_selftest()
    if args.control:
        d = runs('--holdoff')
        h = d['hold']
        check('離線失效對照：holdDisabled 時擋不住（「擋成 0」那條判成不符）', h['first'] == [0.5, -0.5] and h['armed'], f'{h}')
        e = d['early']
        check('離線失效對照：holdDisabled 時 debugEarlySamples 的樣本原樣送出（峰值約 0.25、沒擋）', e['samples'] == 1600
              and e['peak'] > 0.2 and e['zeroed'] == 0, f'{e}')


# ---------------- 上游的先後 ----------------

def strip_code(text):
    """註解、字串的內容換成空白（位置不變）"""
    out, i, n = list(text), 0, len(text)
    def blank(a, b):
        for k in range(a, b):
            if out[k] != '\n':
                out[k] = ' '
    while i < n:
        if text.startswith('//', i):
            j = text.find('\n', i); j = n if j < 0 else j
            blank(i, j); i = j
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2); j = n if j < 0 else j + 2
            blank(i, j); i = j
        elif text.startswith('"""', i):
            j = text.find('"""', i + 3); j = n if j < 0 else j + 3
            blank(i + 3, j - 3); i = j
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] not in '"\n':
                j += 2 if text[j] == '\\' else 1
            blank(i + 1, j); i = j + 1
        else:
            i += 1
    return ''.join(out)


def block(code, start):
    o = code.find('{', start)
    if o < 0:
        return None
    d = 0
    for k in range(o, len(code)):
        if code[k] == '{': d += 1
        elif code[k] == '}':
            d -= 1
            if d == 0:
                return o, k + 1
    return None


def region(code, pattern, within=(0, None)):
    a, b = within[0], within[1] if within[1] is not None else len(code)
    m = re.compile(pattern).search(code, a, b)
    return block(code, m.start()) if m else None


def order_problems(audio, recorder):
    a, r, bad = strip_code(audio), strip_code(recorder), []
    begin = region(r, r'\bprivate\s+func\s+begin\s*\(')
    if not begin:
        return ['找不到 Recorder.begin']
    o, e = begin

    def first(rx):
        m = re.compile(rx).search(r, o, e)
        return m.start() if m else None
    samples, start = first(r'\.onSamples\s*='), first(r'\.start\s*\(\s*\)')
    recording, started = first(r'\bisRecording\s*=\s*true\b'), first(r'\bonStarted\s*\?\s*\(\s*\)')
    if None in (samples, start, recording, started):
        bad.append(f'begin 裡找不到 onSamples／start()／isRecording = true／onStarted?()（{samples}、{start}、{recording}、{started}）')
    else:
        if not samples < start:
            bad.append('begin 的 onSamples 在 start() 之後（F25 換 onSamples 時引擎可能已經在跑）')
        if not start < recording:
            bad.append('begin 的 isRecording = true 在 start() 之前（F25 分不出是不是一場錄音開始的那一次）')
        if not start < started:
            bad.append('begin 的 onStarted 在 start() 之前')
    for cls in ('MicrophoneSource', 'FileSource'):
        c = region(a, rf'\bfinal\s+class\s+{cls}\b')
        s = c and region(a, r'\bfunc\s+start\s*\(\s*\)\s*throws', c)
        if not s:
            bad.append(f'找不到 {cls}.start()')
            continue
        read = re.compile(r'\blet\s+\w+\s*=\s*deviceUID\b').search(a, s[0], s[1])
        feed = re.compile(r'\binstallTap\s*\(|\bengine\.start\s*\(|\bTask\.detached\b|\bonSamples\s*\?\s*\(').search(a, s[0], s[1])
        if not read or not feed or not read.start() < feed.start():
            bad.append(f'{cls}.start() 沒有在開始收音（installTap、engine.start()、送資料的工作）之前讀 deviceUID')
    return bad


def order():
    say('--- 上游的先後（§F25.2 依賴的）')
    audio = (ROOT / 'Sources/Shiyin/Capture/AudioSources.swift').read_text()
    recorder = (ROOT / 'Sources/Shiyin/Capture/Recorder.swift').read_text()
    bad = order_problems(audio, recorder)
    check('上游的先後：begin 先設 onSamples 再 start()、之後才 isRecording／onStarted；麥克風 start() 開始收音前讀 UID', not bad, '；'.join(bad))
    if not args.control:
        return
    mutants = []
    m = recorder.replace('            isRecording = true\n', '', 1)
    m = m.replace('            for (channel, audioSource) in makeSources() {', '            isRecording = true\n            for (channel, audioSource) in makeSources() {', 1)
    mutants.append(('isRecording = true 搬到開音源之前', audio, m))
    m = recorder.replace('            onStarted?()\n', '', 1)
    m = m.replace('            for (channel, audioSource) in makeSources() {', '            onStarted?()\n            for (channel, audioSource) in makeSources() {', 1)
    mutants.append(('onStarted 搬到開音源之前', audio, m))
    line = '                audioSource.onSamples = { [weak writer] samples in writer?.append(channel: channel, samples) }\n'
    m = recorder.replace(line, '', 1).replace('                    started[channel] = audioSource\n', '                    started[channel] = audioSource\n' + line.replace('                ', '                    ', 1), 1)
    mutants.append(('onSamples 搬到 start() 之後', audio, m))
    m = audio.replace('        self.engine = engine\n        let uid = deviceUID\n', '        self.engine = engine\n        engine.inputNode.installTap(onBus: 0, bufferSize: 4096, format: nil) { _, _ in }\n        let uid = deviceUID\n', 1)
    mutants.append(('麥克風 start() 先 installTap 才讀 UID', m, recorder))
    m = audio.replace('    func start() throws {\n        let uid = deviceUID\n', '    func start() throws {\n        task = Task.detached { }\n        let uid = deviceUID\n', 1)
    mutants.append(('FileSource.start() 先開送資料的工作才讀 UID', m, recorder))
    caught, detail = 0, []
    for name, au, rec in mutants:
        changed = (au, rec) != (audio, recorder)
        bad = order_problems(au, rec)
        caught += bool(changed and bad)
        detail.append(f'{name}：{"不符" if bad else "沒抓到"}{"" if changed else "（副本沒改到）"}')
    check(f'上游的先後失效對照：改錯順序的 {len(mutants)} 份副本都判成不符', caught == len(mutants), '；'.join(detail))


# ---------------- app 內 ----------------

def ctl(*a):
    subprocess.run([str(args.ctl), *map(str, a)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait(pred, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if pred():
                return True
        except (KeyError, TypeError, IndexError, ValueError, FileNotFoundError, json.JSONDecodeError):
            pass
        time.sleep(0.2)
    return False


def read_json(cmd, name):
    path = OUT / f'{name}.json'
    path.unlink(missing_ok=True)
    ctl(*cmd, path)
    if not wait(lambda: path.exists() and path.stat().st_size > 0, 10):
        return {}
    time.sleep(0.1)
    return json.loads(path.read_text())


def query(sql, a=()):
    with sqlite3.connect(args.home / 'shiyin.sqlite') as c:
        return c.execute(sql, a).fetchall()


def tone(path, seconds=40, rate=16000):
    frames = b''.join(struct.pack('<h', int(9800 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(seconds * rate))
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(frames)


def read_pcm(path):
    data = path.read_bytes()
    assert data[:4] == b'RIFF' and data[8:12] == b'WAVE', 'not a WAV'
    pos, fmt, pcm = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack('<I', data[pos + 4:pos + 8])[0]
        body = data[pos + 8:pos + 8 + size]
        if cid == b'fmt ':
            tag, ch, rate = struct.unpack('<HHI', body[:8])
            bits = struct.unpack('<H', body[14:16])[0]
            if tag == 0xFFFE:
                tag = struct.unpack('<H', body[24:26])[0]
            assert tag == 1 and bits == 16, (tag, bits)
            fmt = (ch, rate)
        elif cid == b'data':
            pcm = body
        pos += 8 + size + (size & 1)
    ch, rate = fmt
    samples = struct.unpack(f'<{len(pcm) // 2}h', pcm[:len(pcm) // 2 * 2])
    return ch, rate, [samples[c::ch] for c in range(ch)]


def peak(chan, rate, start, end):
    a, b = max(0, int(start * rate)), min(len(chan), int(end * rate))
    return max((abs(x) for x in chan[a:b]), default=0)


def first_sound(chan, rate, level=LOUD_PEAK):
    return next((i / rate for i, x in enumerate(chan) if abs(x) >= level), None)


def recorder():
    return read_json(['state'], 'state').get('recorder', {})


def record(sim, name, both, seconds, resume_at=None):
    """模擬錄音 seconds 秒（resume_at：那時 micpause off）；回傳 (開始時的狀態, 繼續時的 elapsed, mastartmic state, 聲道, mic_pauses)"""
    if not wait(lambda: not recorder().get('recording'), 30):
        return None
    ctl('record-sim', sim, 1, 1 if both else 0)
    if not wait(lambda: recorder().get('recording'), 30):
        return None
    first = recorder()
    mid = first.get('meetingId', 0)
    hold = read_json(['mastartmic', 'state'], f'{name}-hold-state')
    resumed = None
    if resume_at is not None:
        wait(lambda: recorder().get('elapsed', 0) >= resume_at, resume_at + 30)
        ctl('micpause', 'off')
        time.sleep(0.5)
        r = recorder()
        resumed = r.get('elapsed')
        first['afterResume'] = r.get('micPaused')
    wait(lambda: recorder().get('elapsed', 0) >= seconds, seconds + 30)
    ctl('record', 'stop')

    def audio():
        rows = query('SELECT audio_file FROM meetings WHERE id=?', (mid,))
        return rows[0][0] if rows and rows[0][0] else ''
    copy = OUT / f'{name}-recording'
    ok = False
    for _ in range(3):   # 錄完是 WAV，之後會壓成 M4A（換檔名）；複製時剛好被換掉就再找一次
        if not wait(lambda: audio() and (args.home / 'audio' / audio()).exists(), 120):
            break
        path = args.home / 'audio' / audio()
        try:
            copy = copy.with_suffix(path.suffix)
            copy.write_bytes(path.read_bytes())
            ok = True
            break
        except FileNotFoundError:
            time.sleep(1)
    if not ok:
        return None
    decoded = OUT / f'{name}-decoded.wav'
    decoded.unlink(missing_ok=True)
    subprocess.run(['/usr/bin/afconvert', '-f', 'WAVE', '-d', 'LEI16', str(copy), str(decoded)], check=True)
    ch, rate, chans = read_pcm(decoded)
    pauses = query('SELECT start, "end" FROM mic_pauses WHERE meeting_id=? ORDER BY start', (mid,))
    first['file'] = copy.name
    info = {'meeting': mid, 'file': copy.name, 'channels': ch, 'seconds': round(len(chans[0]) / rate, 2), 'first': first,
            'resumedAt': resumed, 'hold': hold, 'micPauses': pauses,
            'micFirstSound': first_sound(chans[0], rate), 'systemFirstSound': first_sound(chans[1], rate) if ch > 1 else None}
    (OUT / f'{name}.json').write_text(json.dumps(info, ensure_ascii=False, indent=1))
    say(f'{name}：{info}')
    return first, resumed, hold, (ch, rate, chans), pauses


def resume_point(first, resumed, pauses):
    """WAV 上麥克風開始有聲音的位置：DB 的 mic_pauses 結束時間（setMicPaused(false) 時的 elapsed）。
    只在「一筆、從 0 秒、有結束、而且在讀回的 elapsed 之前 READBACK_MAX 秒內」時算有效，否則回 None"""
    if resumed and len(pauses) == 1 and abs(pauses[0][0]) < 0.05 and pauses[0][1] is not None \
            and -0.05 <= resumed - pauses[0][1] <= READBACK_MAX:
        return pauses[0][1]
    return None


def judge_on(r, label):
    """開著、雙聲道的判斷；回傳是否全部符合（失效對照要看到不符）。
    「繼續前都是 0」：有效的 DB 結束時間時查 0～(結束 − RESUME_TOL)（m4a 再減一個 AAC 音框），
    沒有時退回 0～(讀回的 elapsed − MARGIN)（只有失效對照會走到，那時 mic_pauses 那條已經不符）"""
    first, resumed, hold, (ch, rate, chans), pauses = r
    dur = len(chans[0]) / rate
    sys_start = first_sound(chans[1], rate) if ch > 1 else None
    db_end = resume_point(first, resumed, pauses)
    tol = RESUME_TOL + (AAC_FRAME if str(first.get('file', '')).endswith('.m4a') else 0)
    cut = db_end - tol if db_end is not None else ((resumed or 0) - MARGIN)
    after = (db_end if db_end is not None else (resumed or 0)) + AFTER_GAP
    mic_before = peak(chans[0], rate, 0, cut) if resumed else None
    mic_after = peak(chans[0], rate, after, dur - 0.5) if resumed else None
    oks = [
        check(f'{label}一開始就是暫停（micPaused），繼續之後不是', first.get('micPaused') is True and first.get('afterResume') is False,
              f'開始 {first.get("micPaused")}、繼續後 {first.get("afterResume")}'),
        check(f'{label}錄音檔麥克風聲道從 0 秒到繼續前都是 0、電腦聲音照常', ch == 2 and resumed and mic_before is not None and mic_before <= SILENT_PEAK
              and sys_start is not None and peak(chans[1], rate, sys_start, dur - 0.5) >= LOUD_PEAK,
              f'{ch} 聲道；0～{cut:.2f} 秒麥克風峰值 {mic_before}（{"DB 結束" if db_end is not None else "讀回 elapsed"}）；電腦聲音從 {sys_start} 秒'),
        check(f'{label}繼續之後麥克風有聲音', mic_after is not None and mic_after >= LOUD_PEAK, f'{after:.2f} 秒起峰值 {mic_after}'),
        check(f'{label}mic_pauses 一筆、從 0 秒開始、有結束', len(pauses) == 1 and abs(pauses[0][0]) < 0.05 and pauses[0][1] is not None,
              f'{pauses}'),
        check(f'{label}DB 的結束時間在讀回的 elapsed 之前 {READBACK_MAX} 秒內', db_end is not None,
              f'結束 {pauses[0][1] if pauses else None}；讀回 {resumed}'),
    ]
    return all(oks)


def judge_selftest():
    """合成 PCM 跑真的 judge_on（不開 app）：正常、讀回晚要過；繼續前 0.4～0.5 秒、開頭有聲音要不符"""
    rate, dur = 16000, 10.0
    n = int(rate * dur)
    tone = [int(9800 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(n)]

    def make(db_end, resumed, bursts=(), onset=None):
        onset = db_end if onset is None else onset
        mic = [0] * n
        for i in range(int(onset * rate), n):
            mic[i] = tone[i]
        for a, b in bursts:
            for i in range(int(a * rate), int(b * rate)):
                mic[i] = tone[i] or 9800
        first = {'micPaused': True, 'afterResume': False, 'file': 'synthetic.wav'}
        return (first, resumed, {}, (2, rate, [mic, list(tone)]), [(0.0, db_end)])

    cases = [
        ('正常、讀回晚 0.7 秒（DB 6.7、elapsed 7.4）', make(6.7, 7.4), True),
        ('正常、讀回晚 0.8 秒（DB 6.3、elapsed 7.1，舊版誤報的那場）', make(6.3, 7.1), True),
        ('正常、麥克風晚一個模擬音段才有聲音（DB 6.7、6.8 起）', make(6.7, 7.4, onset=6.8), True),
        ('繼續前 0.4～0.5 秒有聲音（6.2～6.3、DB 6.7）', make(6.7, 7.4, bursts=[(6.2, 6.3)]), False),
        ('繼續前 0.1～0.2 秒有聲音（6.5～6.6、DB 6.7，容差邊上）', make(6.7, 7.4, bursts=[(6.5, 6.6)]), False),
        ('開頭 0.01～0.05 秒有聲音', make(6.7, 7.4, bursts=[(0.01, 0.05)]), False),
    ]
    say('（以下是 judge_on 自我測試，每個案例先印中間判斷，只看「離線 judge_on」那條）')
    for name, r, want in cases:
        k = len(results)
        got = judge_on(r, '')
        detail = '；'.join(f'{"PASS" if ok else "FAIL"} {nm}{"：" + d if d else ""}' for nm, ok, d in results[k:] if not ok) or '全部符合'
        del results[k:]
        check(f'離線 judge_on（合成 PCM）：{name} → {"通過" if want else "判成不符"}', got == want, detail)


def app():
    if not (args.home and args.ctl and (args.home / 'shiyin.sqlite').exists()):
        check('app／前置：DEBUG 版要先用這個 SHIYIN_HOME 開著', False, f'{args.home}')
        return
    if (args.home.resolve() == (Path.home() / 'Library/Application Support/Shiyin').resolve()):
        sys.exit('不能對正式的資料夾跑')
    sim = OUT / 'tone.wav'
    tone(sim)
    ctl('mastartmic', 'on')
    ctl('mastartmic', 'hold', 'on')
    ctl('mastartmic', 'early', 'on')   # 要擋時固定在 onStarted 之前先送 0.1 秒非零樣本（不靠解碼快慢）

    say('--- app：開著、雙聲道')
    ctl('mastartmic', 'setting', 'on')
    r = record(sim, 'on-both', True, 10, resume_at=6)
    if check('app／前置：模擬錄音（開著、雙聲道）', r is not None):
        judge_on(r, 'app：')
        hold = r[2]
        check('app：開始時擋住了、onStarted 後放開', hold.get('enabled') is True and hold.get('last', {}).get('active') is False
              and hold.get('armed') is False, f'{hold}')
        check('app：擋住真的攔到 onStarted 之前的樣本（zeroed ≥ 1600），錄音檔開頭 0.15 秒麥克風是 0',
              hold.get('early') is True and hold.get('last', {}).get('zeroed', 0) >= EARLY
              and peak(r[3][2][0], r[3][1], 0, 0.15) <= SILENT_PEAK,
              f'zeroed {hold.get("last", {}).get("zeroed")}；0～0.15 秒峰值 {peak(r[3][2][0], r[3][1], 0, 0.15)}')

    say('--- app：關著、雙聲道')
    ctl('mastartmic', 'setting', 'off')
    r = record(sim, 'off-both', True, 5)
    if check('app／前置：模擬錄音（關著、雙聲道）', r is not None):
        first, _, hold, (ch, rate, chans), pauses = r
        start = first_sound(chans[1], rate) if ch > 1 else None
        check('app：關著時跟現在一樣（沒暫停、開頭兩個聲道都有聲音、沒有 mic_pauses）', first.get('micPaused') is False and ch == 2
              and start is not None and peak(chans[0], rate, start, start + 1) >= LOUD_PEAK and not pauses,
              f'micPaused {first.get("micPaused")}；電腦聲音從 {start} 秒，麥克風那 1 秒峰值 {peak(chans[0], rate, start or 0, (start or 0) + 1)}；{pauses}')

    say('--- app：開著、只錄麥克風')
    ctl('mastartmic', 'setting', 'on')
    r = record(sim, 'on-mic', False, 5)
    if check('app／前置：模擬錄音（開著、只錄麥克風）', r is not None):
        first, _, hold, (ch, rate, chans), pauses = r
        start = first_sound(chans[0], rate)
        check('app：只錄麥克風時不套用（沒暫停、從頭有聲音、沒有 mic_pauses）', first.get('micPaused') is False and ch == 1
              and start is not None and start < 2 and not pauses and hold.get('armed') is False,
              f'micPaused {first.get("micPaused")}、{ch} 聲道、麥克風從 {start} 秒；{pauses}；{hold}')

    if args.control:
        say('--- app 失效對照：mastartmic hold off（只關擋住，onStarted 的暫停照做）＋設定開著')
        ctl('mastartmic', 'setting', 'on')
        ctl('mastartmic', 'hold', 'off')
        n = len(results)
        r = record(sim, 'control-hold', True, 10, resume_at=6)
        ctl('mastartmic', 'hold', 'on')
        if check('app 對照／前置：模擬錄音（hold off）', r is not None):
            say('（以下幾條是失效對照的中間判斷，預期有不符；只看最後一條）')
            ok = judge_on(r, 'app 對照（預期不符）：')
            del results[n + 1:]
            first, _, hold, (ch, rate, chans), pauses = r
            early = peak(chans[0], rate, 0, 0.15)
            check('app 失效對照：只關擋住時開頭漏出 onStarted 之前的樣本（判成不符），但仍從 0 秒暫停',
                  not ok and early >= LOUD_PEAK and first.get('micPaused') is True and hold.get('last', {}).get('zeroed', -1) == 0
                  and len(pauses) == 1 and abs(pauses[0][0]) < 0.05,
                  f'0～0.15 秒麥克風峰值 {early}；micPaused {first.get("micPaused")}；zeroed {hold.get("last", {}).get("zeroed")}；{pauses}')

        say('--- app 失效對照：mastartmic off（上游的行為）＋設定開著')
        ctl('mastartmic', 'off')
        n = len(results)
        r = record(sim, 'control', True, 10, resume_at=6)
        ctl('mastartmic', 'on')
        if check('app 對照／前置：模擬錄音', r is not None):
            say('（以下幾條是失效對照的中間判斷，預期有不符；只看最後一條）')
            ok = judge_on(r, 'app 對照（預期不符）：')
            del results[n + 1:]
            check('app 失效對照：關掉 F25 時「開著、雙聲道」的判斷判成不符（開頭麥克風有聲音）', not ok,
                  f'麥克風從 {first_sound(r[3][2][0], r[3][1])} 秒有聲音、micPaused {r[0].get("micPaused")}')
    ctl('mastartmic', 'early', 'off')
    ctl('mastartmic', 'setting', 'default')


try:
    order()
    offline()
    if not args.offline_only:
        app()
finally:
    if args.ctl and not args.offline_only:
        try:
            ctl('mastartmic', 'on')
            ctl('mastartmic', 'hold', 'on')
            ctl('mastartmic', 'early', 'off')
            ctl('mastartmic', 'setting', 'default')
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass
failed = [n for n, ok, _ in results if not ok]
say(f'結果：{len(results) - len(failed)}/{len(results)} PASS' + (f'；FAIL：{failed}' if failed else ''))
(OUT / 'summary.json').write_text(json.dumps([{'name': n, 'pass': ok, 'detail': d} for n, ok, d in results], ensure_ascii=False, indent=2))
sys.exit(1 if failed else 0)
