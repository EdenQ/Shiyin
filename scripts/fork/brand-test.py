#!/usr/bin/env python3
"""brand.py 的回歸測試（fork design §F7.5）：python3 scripts/fork/brand-test.py [-v]

- 原始碼掃描：只認包住字串的那個查表呼叫（REVIEW-0b-brand P2-1 的 ReviewBrandProbe），真正跨行的查表呼叫要放過
- 整句特例：授權開場白、安裝說明的整句對不到時要失敗（P2-2 的標點漂移），對換過的產物重跑不變（冪等）
- F13：Credits 的贊助拿掉、上游贊助句漂移或換成別的贊助、作者介紹要失敗（REV-F13 P2-1）；LICENSE 空的、截斷要失敗（P2-2）；舊品牌鍵 compare 對得上（P2-3）；Credits 和授權檔有上游的 MIT 聲明，少了要失敗；更新說明拿掉「基於上游」
- 漏換、格式碼不同要失敗

只用標準函式庫；所有檔案放在暫存資料夾，不碰 repo 和使用者的 app。
"""
import html
import importlib.util
import json
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True   # import brand.py 時不要在 repo 留 __pycache__
ROOT = Path(__file__).resolve().parents[2]
BRAND = ROOT / "scripts/fork/brand.py"
spec = importlib.util.spec_from_file_location("brand", BRAND)
brand = importlib.util.module_from_spec(spec)
spec.loader.exec_module(brand)
KOFI = "https://ko-fi.com/weiwei_chang"


def run(*args):
    p = subprocess.run([sys.executable, str(BRAND), *map(str, args)], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


class SourceScan(unittest.TestCase):
    def scan(self, swift, allow=""):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Sources/Shiyin/Views").mkdir(parents=True)
            (root / "Sources/Shiyin/Views/Probe.swift").write_text(swift, encoding="utf-8")
            (root / "allow.txt").write_text(allow, encoding="utf-8")
            return brand.check_sources(root=root, allow_file=root / "allow.txt")

    def test_review_probe_nearby_text_does_not_excuse(self):
        """P2-1：前一行有 Text("…")，下一個不查表的字串照樣要報"""
        problems = self.scan('''import SwiftUI
struct ReviewBrandProbe: View {
    var body: some View {
        let _ = Text("Nearby localized text")
        let message = "Shiyin unlocalized brand probe"
        return Text(verbatim: message)
    }
}
''')
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("Shiyin unlocalized brand probe", problems[0])

    def test_real_multiline_lookup_passes(self):
        """跨行的查表呼叫（三元運算、修飾元、插值）不算違規"""
        problems = self.scan('''import SwiftUI
struct Probe: View {
    let tagged = true
    let count = 2
    var body: some View {
        Text(tagged
             ? "拾音標記的名字"
             : "拾音認出的名字")
            .help(tagged ? "Shiyin 1" : "Shiyin 2")
        Button("結束拾音") { }
        Text(Brand.short(String(localized: "打開拾音")))
        Window("拾音", id: "main")
    }
    func message() -> String {
        String(localized: "拾音試了 \\(count) 次，\\(tagged ? "a" : "b")")
    }
    func multiline() -> String {
        String(
            localized: "拾音跨行的參數"
        )
    }
    // 註解裡的 "拾音" 不算
    /* "Shiyin" 也不算 */
    /* 巢狀 /* "拾音 inner" */ "Shiyin outer" */
}
''')
        self.assertEqual(problems, [])

    def test_unlocalized_forms_are_reported(self):
        problems = self.scan('''import SwiftUI
struct Probe: View {
    let suffix = ""
    let name: String? = nil
    var body: some View {
        Text("拾音" + suffix)
        Text(verbatim: "拾音 verbatim")
        Text(name ?? "拾音 fallback")
        Text(["拾音 陣列"].joined())
        Text(MeetingLanguage.ui(zh: "拾音 ui", en: "Shiyin ui"))
    }
    func a() -> String { String(format: "拾音 %@", suffix) }
    func b() -> String { String(localized: "x \\(MeetingLanguage.ui(zh: "拾音 插值", en: "a"))") }
    func c() -> String { #"拾音 raw"# }
    func d() -> String {
        """
        拾音 多行
        """
    }
    func e() -> String { String(localized: "拾音 skip") }  // l10n-skip
}
''')
        found = "\n".join(problems)
        for text in ["拾音\"", "拾音 verbatim", "拾音 fallback", "拾音 陣列", "拾音 ui", "Shiyin ui",
                     "拾音 %@", "拾音 插值", "拾音 raw", "拾音 多行", "拾音 skip"]:
            self.assertIn(text, found, f"沒抓到 {text}")
        self.assertEqual(len(problems), 11, found)

    def test_review2_string_expressions_are_reported(self):
        """複審 P2-3：呼叫是 Text，但參數其實是 String 運算式，不會查表，要報"""
        problems = self.scan('''import SwiftUI
struct Probe: View {
    let flag = true
    let supplied = ""
    var body: some View {
        Text(flag ? supplied : "Shiyin variable alternative")
        Text("Shiyin transform".uppercased())
        Text("Shiyin comment concat" /* note */ + supplied)
        Text("Shiyin cast" as String)
        Text(flag ? "Shiyin both a" : supplied)
        Text(supplied.isEmpty ? "Shiyin opt" : "x" + supplied)
        Text("Shiyin line comment" // 註解
             + supplied)
    }
}
''')
        found = "\n".join(problems)
        for text in ["Shiyin variable alternative", "Shiyin transform", "Shiyin comment concat", "Shiyin cast",
                     "Shiyin both a", "Shiyin opt", "Shiyin line comment"]:
            self.assertIn(text, found, f"沒抓到 {text}")
        self.assertEqual(len(problems), 7, found)

    def test_supported_boundary(self):
        """fork design §F7.4 的語法邊界：放行的寫法"""
        problems = self.scan('''import SwiftUI
struct Probe: View {
    let flag = true
    var body: some View {
        Text(flag ? "Shiyin literal first" : "Shiyin literal second")
        Text(flag /* 註解 */ ? "Shiyin c1" : /* 註解 */ "Shiyin c2")
        Text("Shiyin modifier").font(.title)
        Button("Shiyin button", role: .destructive) { }
        Label("Shiyin label", systemImage: "star")
    }
    func s() -> String { String(localized: "Shiyin \\(flag ? 1 : 2) 次") }
}
''')
        self.assertEqual(problems, [])

    def test_conservative_boundary_reported(self):
        """fork design §F7.4 的語法邊界：編譯器其實會查表，但掃描器不認得、保守報錯的寫法（要用白名單或改寫）"""
        swift = '''import SwiftUI
struct CustomLookup: View {
    let key: LocalizedStringKey
    init(_ key: LocalizedStringKey) { self.key = key }
    var body: some View { Text(key) }
}
struct Probe: View {
    var body: some View {
        CustomLookup("Shiyin custom key")
        Text(("Shiyin parenthesized"))
        Text(String(localized: "opaque key", defaultValue: "Shiyin localized default"))
        Text(LocalizedStringKey(stringLiteral: "Shiyin literal key"))
    }
}
'''
        problems = self.scan(swift)
        found = "\n".join(problems)
        for text in ["Shiyin custom key", "Shiyin parenthesized", "Shiyin localized default", "Shiyin literal key"]:
            self.assertIn(text, found, f"沒抓到 {text}")
        self.assertEqual(len(problems), 4, found)
        allowed = self.scan(swift, "Sources/Shiyin/Views/Probe.swift | Shiyin custom key\n")
        self.assertEqual(len(allowed), 3, allowed)   # 白名單只放過自訂 View 那一個

    def test_allowlist_is_exact_per_literal(self):
        swift = '''func f() {
    let a = Path("Shiyin")
    let b = Path("Shiyin.app")
    let c = log("Reading meetings is turned off in Shiyin. Ask the user…")
}
'''
        allow = ("Sources/Shiyin/Views/Probe.swift | Shiyin\n"
                 "Sources/Shiyin/Views/Probe.swift | Reading meetings is turned off in Shiyin.…\n"
                 "Sources/Shiyin/Views/Probe.swift | Shiyin 不存在的字串\n")
        problems = self.scan(swift, allow)
        found = "\n".join(problems)
        self.assertIn('"Shiyin.app"', found)            # 白名單的 Shiyin 不會放過同一行之外的其他字串
        self.assertIn("用不到的白名單", found)
        self.assertEqual(len(problems), 2, found)

    def test_repo_sources_clean(self):
        self.assertEqual(brand.check_sources(), [])


class CompilerCrossCheck(unittest.TestCase):
    """掃描器放行的每個字串，Swift 編譯器（-emit-localized-strings）在同一個位置也要抽得出來：
    證明「放行＝真的查表」。編譯器沒有的話略過（CI 的 macOS runner 有）"""

    PROBE = '''import SwiftUI
struct CustomLookup: View {
    let key: LocalizedStringKey
    init(_ key: LocalizedStringKey) { self.key = key }
    var body: some View { Text(key) }
}
struct CompilerProbe: View {
    let flag: Bool
    let supplied: String
    @State private var wrapped = String(localized: "拾音 wrapped initial")
    var body: some View {
        VStack {
            Text(flag ? "Shiyin literal first" : "Shiyin literal second")
            Text(flag ? supplied : "Shiyin variable alternative")
            CustomLookup("Shiyin custom key")
            Text("Shiyin transform".uppercased())
            Text("Shiyin comment concat" /* note */ + supplied)
            Text("Shiyin cast" as String)
            Text(String(localized: "opaque key", defaultValue: "Shiyin localized default"))
            Text("拾音 plain")
            Text(verbatim: "拾音 verbatim")
            Text("拾音" + supplied)
            Text(flag /* c */ ? "拾音 c1" : "拾音 c2")
            Button("拾音 button") { }
            Label("拾音 label", systemImage: "star")
            Toggle("拾音 toggle", isOn: .constant(true))
            Text(("拾音 parenthesized"))
            Text(supplied ?? "拾音 fallback")
        }
        .help("拾音 help")
        .navigationTitle(flag ? "拾音 nav1" : "拾音 nav2")
    }
    func message(_ n: Int) -> String { String(localized: "拾音 \\(n) 次") }
    func other() -> String { MeetingLanguageStub.ui(zh: "拾音 ui", en: "Shiyin ui") }
}
enum MeetingLanguageStub { static func ui(zh: String, en: String) -> String { zh } }
'''

    def test_scanner_passes_only_what_compiler_extracts(self):
        import shutil as sh
        swiftc = sh.which("swiftc")
        if not swiftc:
            self.skipTest("沒有 swiftc")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "Sources").mkdir()
            src = tmp / "Sources/CompilerProbe.swift"
            src.write_text(self.PROBE.replace("supplied ?? ", "Optional(supplied) ?? "), encoding="utf-8")
            out = tmp / "strings"
            p = subprocess.run([swiftc, "-parse-as-library", "-emit-module", "-module-name", "CompilerProbe",
                                "-module-cache-path", str(tmp / "mc"), "-emit-localized-strings",
                                "-emit-localized-strings-path", str(out), "-emit-module-path", str(tmp / "P.swiftmodule"),
                                str(src)], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr[-2000:])
            data = json.loads(next(out.glob("*.stringsdata")).read_text(encoding="utf-8"))
            extracted = {(e["location"]["startingLine"], e["location"]["startingColumn"])
                         for entries in data["tables"].values() for e in entries}
            literals = [l for l in brand.swift_literals(src.read_text(encoding="utf-8")) if brand.UPSTREAM.search(l.body)]
            passed = [l for l in literals if l.localized]
            lines = src.read_text(encoding="utf-8").splitlines()
            for l in passed:
                self.assertTrue(brand.compiler_extracted(l, lines[l.line - 1], extracted), f"掃描器放行、編譯器卻沒抽出：{l.body}")
            # 編譯器沒抽出的品牌字串，掃描器一定要報
            for l in literals:
                if not brand.compiler_extracted(l, lines[l.line - 1], extracted):
                    self.assertFalse(l.localized, l.body)
            # 屬性包裝的初值：Swift 6.4 記在 `@` 那一欄（REV-UP55 P3-1），Swift 6.3 記在字串那一欄（FIX-CI551）；
            # 兩種都要是編譯器真的抽到的位置，掃描器放行、crosscheck 認得（上面 problems == [] 已經涵蓋）
            wrapped = next(l for l in passed if l.body == "拾音 wrapped initial")
            self.assertTrue({(wrapped.line, wrapped.column), (wrapped.line, 5)} & extracted,
                            f"編譯器沒有在字串欄 {wrapped.column} 或 `@` 欄 5 記下屬性包裝的初值：{sorted(extracted)}")
            self.assertGreaterEqual(len(passed), 10)   # 正向的寫法真的有被放行（不是全部報錯）
            problems, conservative, count = brand.crosscheck(out, root=tmp)   # brand.py crosscheck 同一套
            self.assertEqual(problems, [])
            self.assertEqual(count, len(passed))
            # 編譯器會查表、掃描器保守報錯的：自訂 LocalizedStringKey 的 View、多一層括號（defaultValue 的位置不是鍵，編譯器抽的是鍵）
            self.assertEqual(len(conservative), 2, conservative)



class WrappedInitialCrossCheck(unittest.TestCase):
    """crosscheck 的屬性包裝例外要窄（REV-UP55 P3-1）：只認同一行、`@` 那一欄、字串前面整段是那個宣告"""

    def run_case(self, line, locations_for):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "Sources").mkdir()
            src = tmp / "Sources/W.swift"
            src.write_text("import SwiftUI\nstruct W: View {\n" + line + "\n    var body: some View { EmptyView() }\n}\n", encoding="utf-8")
            lit = next(l for l in brand.swift_literals(src.read_text(encoding="utf-8")) if brand.UPSTREAM.search(l.body))
            out = tmp / "strings"
            out.mkdir()
            locs = [{"location": {"startingLine": ln, "startingColumn": col}} for ln, col in locations_for(lit)]
            (out / "W.stringsdata").write_text(json.dumps({"source": str(src), "tables": {"Localizable": locs}}), encoding="utf-8")
            return lit, brand.crosscheck(out, root=tmp)

    def test_wrapper_column_passes(self):
        lit, (problems, _, count) = self.run_case('    @State private var label = String(localized: "整場會議（.shiyin，對方有拾音才能匯入）")',
                                                  lambda l: [(l.line, 5)])
        self.assertTrue(lit.localized)
        self.assertEqual((problems, count), ([], 1))

    def test_exact_string_column_passes(self):
        # Swift 6.3.3（CI）把屬性包裝的初值記在字串那一欄：走一般的精確比對（FIX-CI551）
        lit, (problems, _, count) = self.run_case('    @State private var wrapped = String(localized: "拾音 wrapped initial")',
                                                  lambda l: [(l.line, l.column)])
        self.assertEqual(lit.column, 52)
        self.assertEqual((problems, count), ([], 1))

    def test_other_line_same_file_fails(self):
        _, (problems, _, _) = self.run_case('    @State private var label = String(localized: "拾音 x")', lambda l: [(l.line + 1, 5), (l.line - 1, 5)])
        self.assertEqual(len(problems), 1, problems)

    def test_wrong_column_fails(self):
        _, (problems, _, _) = self.run_case('    @State private var label = String(localized: "拾音 x")', lambda l: [(l.line, 6), (l.line, 1)])
        self.assertEqual(len(problems), 1, problems)

    def test_not_a_wrapper_declaration_fails(self):
        # 同一行開頭有 `@`，但字串前面不只是宣告（另一個查表的字串在前面）：不認
        _, (problems, _, _) = self.run_case('    @State private var label = String(localized: "a") + String(localized: "拾音 x")',
                                            lambda l: [(l.line, 5)])
        self.assertEqual(len(problems), 1, problems)
        _, (problems, _, _) = self.run_case('    let label = String(localized: "拾音 x")', lambda l: [(l.line, 5)])
        self.assertEqual(len(problems), 1, problems)


class Phrases(unittest.TestCase):
    """用最小的假 app（照 build-app.sh 的 Credits 寫法、repo 的翻譯和授權）跑 apply"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.app = self.tmp / "T.app"
        res = self.app / "Contents/Resources"
        for lang in ("en", "zh-Hant", "zh-Hans"):
            (res / f"{lang}.lproj").mkdir(parents=True)
        shutil.copy(ROOT / "Resources/Info.plist", self.app / "Contents/Info.plist")
        licenses = (ROOT / "Resources/ThirdPartyLicenses.txt").read_text(encoding="utf-8")
        (res / "ThirdPartyLicenses.txt").write_text(licenses, encoding="utf-8")
        sponsor = {"zh-Hant": f'覺得拾音好用的話，可以<a href="{KOFI}">請我喝杯咖啡</a>。',
                   "zh-Hans": f'觉得拾音好用的话，可以<a href="{KOFI}">请我喝杯咖啡</a>。',
                   "en": f'Enjoying Shiyin? <a href="{KOFI}">Buy me a coffee</a>.'}
        for lang, line in sponsor.items():
            (res / f"{lang}.lproj/Credits.html").write_text(
                f'<!doctype html><html lang="{lang}"><meta charset="utf-8"><p>{line}</p><pre>{html.escape(licenses)}</pre>',
                encoding="utf-8")
        catalog = json.loads((ROOT / "Resources/Localizable.xcstrings").read_text(encoding="utf-8"))["strings"]
        key = next(k for k in catalog if "「拾音」選單" in k)
        en = catalog[key]["localizations"]["en"]["stringUnit"]["value"]
        hans = catalog[key]["localizations"]["zh-Hans"]["stringUnit"]["value"]
        more = "……還有 %lld 項，完整說明在官網。"   # F13.6：更新視窗沒列完時的說明（沒有品牌字，也要換）
        more_l = {lang: catalog[more]["localizations"][lang]["stringUnit"]["value"] for lang in ("en", "zh-Hans")}
        (res / "zh-Hant.lproj/Localizable.strings").write_bytes(plistlib.dumps({key: key, "結束拾音": "結束拾音", "打開拾音": "打開拾音", more: more}))
        (res / "en.lproj/Localizable.strings").write_bytes(plistlib.dumps({key: en, "結束拾音": "Quit Shiyin", "打開拾音": "Open Shiyin", more: more_l["en"]}))
        (res / "zh-Hans.lproj/Localizable.strings").write_bytes(plistlib.dumps({key: hans, "結束拾音": "退出拾音", "打開拾音": "打开拾音", more: more_l["zh-Hans"]}))
        self.res = res

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def edit(self, rel, old, new):
        p = self.res / rel
        text = p.read_text(encoding="utf-8")
        self.assertIn(old, text)
        p.write_text(text.replace(old, new), encoding="utf-8")

    def test_apply_then_rerun_is_idempotent(self):
        code, out = run("apply", self.app)
        self.assertEqual(code, 0, out)
        credits = (self.res / "en.lproj/Credits.html").read_text(encoding="utf-8")
        self.assertIn("Meeting Assistant uses the following open-source software", credits)
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8").strip("\n")
        for lang in ("en", "zh-Hant", "zh-Hans"):
            text = (self.res / f"{lang}.lproj/Credits.html").read_text(encoding="utf-8")
            for gone in ("ko-fi", "咖啡", "coffee", "改自", "based on Shiyin", "<p></p>"):
                self.assertNotIn(gone, text, lang)
            plain = html.unescape(text)
            self.assertIn(license_text, plain)
            self.assertIn("- 拾音 Shiyin (MIT) https://github.com/juinwei7/Shiyin\n- whisper.cpp", plain)
            self.assertLess(plain.index("拾音 Shiyin: LICENSE"), plain.index("whisper.cpp b5454: LICENSE"))
        licenses = (self.res / "ThirdPartyLicenses.txt").read_text(encoding="utf-8")
        self.assertIn("Copyright (c) 2026 juinwei7", licenses)
        self.assertEqual(licenses.count("拾音 Shiyin: LICENSE"), 1)
        more = {lang: plistlib.loads((self.res / f"{lang}.lproj/Localizable.strings").read_bytes())["……還有 %lld 項，完整說明在官網。"]
                for lang in ("zh-Hant", "zh-Hans", "en")}
        self.assertEqual(more, {"zh-Hant": "……還有 %lld 項，完整說明在 GitHub 的 Releases 頁面。",
                                "zh-Hans": "……还有 %lld 项，完整说明在 GitHub 的 Releases 页面。",
                                "en": "…and %lld more. The full notes are on the GitHub Releases page."})
        zh = plistlib.loads((self.res / "zh-Hant.lproj/Localizable.strings").read_bytes())
        self.assertIn("結束會議助手", zh.values())
        before = {p: p.read_bytes() for p in self.res.rglob("*") if p.is_file()}
        code, out = run("apply", self.app)
        self.assertEqual(code, 0, out)
        after = {p: p.read_bytes() for p in self.res.rglob("*") if p.is_file()}
        self.assertEqual(before, after, "重跑 apply 改了檔案")

    def test_review_en_credits_punctuation_drift_fails(self):
        """P2-2：上游贊助句的句點改成驚嘆號，不能默默變成「Enjoying Meeting Assistant?」"""
        self.edit("en.lproj/Credits.html", "Buy me a coffee</a>.", "Buy me a coffee</a>!")
        code, out = run("apply", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("en.lproj/Credits.html：還有「ko-fi.com」（贊助或原作者署名", out)

    def test_zh_credits_drift_fails(self):
        self.edit("zh-Hant.lproj/Credits.html", "請我喝杯咖啡</a>。", "請我喝杯咖啡</a>！")
        code, out = run("apply", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("zh-Hant.lproj/Credits.html：還有「ko-fi.com」（贊助或原作者署名", out)

    def test_island_short_name_only_at_runtime(self):
        """F7.7：錄音島的「打開 MA」在執行時由 Brand.short 換；翻譯表裡同一條鍵（選單列也在用）照舊是完整名稱，
        簡稱寫進 Info.plist 的 MABrand"""
        code, out = run("apply", self.app)
        self.assertEqual(code, 0, out)
        values = {lang: plistlib.loads((self.res / f"{lang}.lproj/Localizable.strings").read_bytes())["打開拾音"]
                  for lang in ("zh-Hant", "zh-Hans", "en")}
        self.assertEqual(values, {"zh-Hant": "打開會議助手", "zh-Hans": "打开会议助手", "en": "Open Meeting Assistant"})
        info = plistlib.loads((self.app / "Contents/Info.plist").read_bytes())
        self.assertEqual(info["MABrand"]["shortName"], "MA")

    def test_zh_hans_credits_drift_fails(self):
        """上游 4.8 起有簡體的 Credits：贊助句漂移也要失敗"""
        self.edit("zh-Hans.lproj/Credits.html", "请我喝杯咖啡</a>。", "请我喝杯咖啡</a>！")
        code, out = run("apply", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("zh-Hans.lproj/Credits.html：還有「ko-fi.com」（贊助或原作者署名", out)

    def test_missing_upstream_license_fails_check(self):
        """F13.2：MIT 那一節被拿掉（或 brand.py 沒插入）時 check 要失敗"""
        code, out = run("apply", self.app)
        self.assertEqual(code, 0, out)
        p = self.res / "ThirdPartyLicenses.txt"
        p.write_text(p.read_text(encoding="utf-8").replace("Copyright (c) 2026 juinwei7", ""), encoding="utf-8")
        p = self.res / "en.lproj/Credits.html"
        p.write_text(p.read_text(encoding="utf-8").replace("拾音 Shiyin (MIT)", "Shiyin"), encoding="utf-8")
        code, out = run("check", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("ThirdPartyLicenses.txt：缺少上游 LICENSE 全文", out)
        self.assertIn("en.lproj/Credits.html：缺少上游 MIT 那一項", out)

    def replace_first_paragraph(self, lang, text):
        p = self.res / f"{lang}.lproj/Credits.html"
        old = p.read_text(encoding="utf-8")
        new = re.sub(r"(?s)(<p[^>]*>).*?(</p>)", lambda m: m[1] + text + m[2], old, count=1)
        self.assertNotEqual(old, new)
        p.write_text(new, encoding="utf-8")

    def test_unknown_sponsor_fails(self):
        """REV-F13 P2-1：上游換成別的贊助平台（不是 Ko-fi、沒有舊關鍵字），不能默默留下"""
        promo = 'Support development: <a href="https://github.com/sponsors/juinwei7">Sponsor this project</a>.'
        self.replace_first_paragraph("en", promo)
        code, out = run("apply", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("en.lproj/Credits.html：Credits 的結構跟上游 build-app.sh 的骨架不同", out)

    def test_unknown_author_intro_fails(self):
        """REV-F13 P2-1：上游加了作者介紹（沒有贊助關鍵字）也要失敗；juinwei7 本身不是禁字（LICENSE 裡要保留）"""
        self.replace_first_paragraph("zh-Hant", "Created by juinwei7. Thanks to our supporters.")
        code, out = run("apply", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("zh-Hant.lproj/Credits.html：Credits 的結構跟上游 build-app.sh 的骨架不同", out)

    def test_unknown_line_before_license_list_fails(self):
        """REV-F13 P2-1：授權檔開頭（清單前）多了不認得的一行（贊助寫在授權檔裡）也要失敗"""
        self.edit("ThirdPartyLicenses.txt", "verbatim.\n", "verbatim.\nSponsor us at https://example.invalid/sponsor\n")
        code, out = run("apply", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("ThirdPartyLicenses.txt：授權開場白「Sponsor us at", out)

    def edit_all_licenses(self, old, new):
        """授權檔和三份 Credits（HTML 跳脫過的）同一處一起改，跟上游 build-app.sh 從同一份授權檔產生一樣"""
        self.edit("ThirdPartyLicenses.txt", old, new)
        for lang in ("en", "zh-Hant", "zh-Hans"):
            self.edit(f"{lang}.lproj/Credits.html", html.escape(old), html.escape(new))

    def test_intro_same_line_additions_fail(self):
        """REV2-F13 P2-5：上游在開場白同一行接上作者、贊助或兩者，白名單是 brand.json 的完整句子，不會跟著變"""
        opener = "Their license terms follow, verbatim."
        for i, (name, extra) in enumerate((("author", " Created by juinwei7."),
                            ("sponsor", " Support development at https://github.com/sponsors/juinwei7."),
                            ("both", " Created by juinwei7. Support development at https://github.com/sponsors/juinwei7."))):
            with self.subTest(name):
                if i:
                    self.tearDown()
                    self.setUp()
                self.edit_all_licenses(opener, opener + extra)
                code, out = run("apply", self.app)
                self.assertEqual(code, 1, out)
                self.assertIn("授權開場白「Meeting Assistant uses the following open-source software.", out)
                self.assertIn("licenseIntro.lines", out)
                for rel in ("ThirdPartyLicenses.txt", "en.lproj/Credits.html", "zh-Hant.lproj/Credits.html", "zh-Hans.lproj/Credits.html"):
                    self.assertIn(f"{rel}：授權開場白", out)

    def test_fake_list_items_fail(self):
        """REV2-F13 P2-5：套件清單裡的假項目（不是「- 名稱 (授權) 網址」，或網址是贊助網站）要失敗"""
        first = "- whisper.cpp b5454 (MIT) https://github.com/ggml-org/whisper.cpp\n"
        for i, (name, fake) in enumerate((("text", "- Support development at https://github.com/sponsors/juinwei7"),
                                          ("formatted-sponsor", "- Sponsor this project (MIT) https://github.com/sponsors/juinwei7"),
                                          ("continuation", "  Created by juinwei7, thanks to our supporters"))):
            with self.subTest(name):
                if i:
                    self.tearDown()
                    self.setUp()
                self.edit_all_licenses(first, first + fake + "\n")   # 放在清單中間（第一個項目後面）
                code, out = run("apply", self.app)
                self.assertEqual(code, 1, out)
                self.assertIn(f"ThirdPartyLicenses.txt：套件清單有不認得的行「{fake.strip()[:20]}", out)
                self.assertIn("en.lproj/Credits.html：套件清單有不認得的行", out)

    def test_new_package_passes_and_is_idempotent(self):
        """REV2-F13 P2-5 的正對照：上游合法新增一個套件（清單一項＋一節條款）照常通過，重跑不變"""
        item = "- ReviewExample 1.0 (MIT) https://example.com/review-example"
        block = "=" * 80 + "\nReviewExample 1.0: LICENSE\n" + "=" * 80 + "\n\nMIT License\n\nCopyright (c) 2026 Example\n\n\n"
        self.edit_all_licenses("- whisper.cpp", item + "\n- whisper.cpp")
        p = self.res / "ThirdPartyLicenses.txt"
        text = p.read_text(encoding="utf-8")
        cut = text.rindex("=" * 80 + "\n", 0, text.index("whisper.cpp b5454: LICENSE"))
        p.write_text(text[:cut] + block + text[cut:], encoding="utf-8")
        for lang in ("en", "zh-Hant", "zh-Hans"):
            c = self.res / f"{lang}.lproj/Credits.html"
            ct = c.read_text(encoding="utf-8")
            cc = ct.rindex("=" * 80 + "\n", 0, ct.index("whisper.cpp b5454: LICENSE"))
            c.write_text(ct[:cc] + html.escape(block) + ct[cc:], encoding="utf-8")
        code, out = run("apply", self.app)
        self.assertEqual(code, 0, out)
        self.assertIn(item, (self.res / "ThirdPartyLicenses.txt").read_text(encoding="utf-8"))
        before = {q: q.read_bytes() for q in self.res.rglob("*") if q.is_file()}
        code, out = run("apply", self.app)
        self.assertEqual(code, 0, out)
        self.assertEqual(before, {q: q.read_bytes() for q in self.res.rglob("*") if q.is_file()}, "重跑 apply 改了檔案")

    def test_bad_source_license_fails(self):
        """REV-F13 P2-2：repo 的 LICENSE 空檔、只有空白、被截斷時，apply 要失敗（用一份匯出的 brand.py，不改 repo）"""
        full = (ROOT / "LICENSE").read_text(encoding="utf-8")
        cut = full[:full.index("THE SOFTWARE IS PROVIDED")]
        for name, text, expect in (("empty", "", "是空的"), ("blank", " \n\t\n", "是空的"),
                                   ("truncated", cut, "缺少免責段")):
            with self.subTest(name):
                root = self.tmp / f"root-{name}"
                (root / "scripts/fork").mkdir(parents=True)
                (root / "fork").mkdir()
                (root / "Resources").mkdir()
                shutil.copy(BRAND, root / "scripts/fork/brand.py")
                for f in ("brand.json", "brand-allow.txt"):
                    shutil.copy(ROOT / "fork" / f, root / "fork" / f)
                shutil.copy(ROOT / "Resources/ThirdPartyLicenses.txt", root / "Resources/ThirdPartyLicenses.txt")
                shutil.copytree(ROOT / "Sources", root / "Sources")
                (root / "LICENSE").write_text(text, encoding="utf-8")
                app = self.tmp / f"{name}.app"
                shutil.copytree(self.app, app)
                p = subprocess.run([sys.executable, str(root / "scripts/fork/brand.py"), "apply", str(app)],
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn(expect, p.stdout + p.stderr)
                self.assertNotIn("拾音 Shiyin: LICENSE", (app / "Contents/Resources/ThirdPartyLicenses.txt").read_text(encoding="utf-8"))

    def test_validate_license_accepts_repo_license(self):
        brand.validate_license((ROOT / "LICENSE").read_text(encoding="utf-8"), "LICENSE")   # 不丟例外

    def test_license_format_change_fails(self):
        """F13.2：上游改了授權檔的格式、找不到插入的位置時要失敗，不能默默沒附"""
        p = self.res / "ThirdPartyLicenses.txt"
        p.write_text(p.read_text(encoding="utf-8").replace("=" * 80, "-" * 80), encoding="utf-8")
        code, out = run("apply", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("找不到授權條款的分隔線", out)

    def test_license_header_drift_fails(self):
        self.edit("ThirdPartyLicenses.txt", "Shiyin uses the following open-source software", "Shiyin uses these open-source packages")
        code, out = run("apply", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("ThirdPartyLicenses.txt：缺少必要的整句", out)

    def test_missing_required_file_fails_check(self):
        run("apply", self.app)
        (self.res / "en.lproj/Credits.html").unlink()
        code, out = run("check", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("en.lproj/Credits.html：建置結果裡沒有這個檔案", out)

    def test_leftover_brand_fails(self):
        run("apply", self.app)
        p = self.res / "zh-Hant.lproj/Localizable.strings"
        data = plistlib.loads(p.read_bytes())
        data["測試鍵"] = "拾音漏換的字串"
        p.write_bytes(plistlib.dumps(data))
        code, out = run("check", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("拾音漏換的字串", out)

    def add_f15_strings(self, zh_site="還沒有拾音：%@"):
        """F15.4、F15.5：上游 5.5 的雲端、官網句子（照 repo 翻譯表的值）放進假 app"""
        catalog = json.loads((ROOT / "Resources/Localizable.xcstrings").read_text(encoding="utf-8"))["strings"]
        keys = ["還沒有拾音：%@", ".shiyin 用拾音打開可以匯入整場會議（逐字稿、錄音、說話者）。還沒有拾音：%@",
                "可以登入公司架好的拾音伺服器；拾音雲端即將推出。不登入也照舊能用所有本機的功能。",
                next(k for k in catalog if "（拾音雲端即將推出）" in k)]
        for lang in ("zh-Hant", "zh-Hans", "en"):
            p = self.res / f"{lang}.lproj/Localizable.strings"
            data = plistlib.loads(p.read_bytes())
            for key in keys:
                value = key if lang == "zh-Hant" else catalog[key]["localizations"][lang]["stringUnit"]["value"]
                data[key] = value.replace("還沒有拾音：%@", zh_site) if lang == "zh-Hant" else value
            p.write_bytes(plistlib.dumps(data))
        return keys

    def test_f15_site_and_cloud_sentences_removed(self):
        keys = self.add_f15_strings()
        code, out = run("apply", self.app)
        self.assertEqual(code, 0, out)
        code, out = run("check", self.app)
        self.assertEqual(code, 0, out)
        zh = plistlib.loads((self.res / "zh-Hant.lproj/Localizable.strings").read_bytes())
        en = plistlib.loads((self.res / "en.lproj/Localizable.strings").read_bytes())
        hans = plistlib.loads((self.res / "zh-Hans.lproj/Localizable.strings").read_bytes())
        self.assertEqual(zh[keys[0]], "")
        self.assertEqual(zh[keys[1]], ".shiyin 用會議助手打開可以匯入整場會議（逐字稿、錄音、說話者）。")
        self.assertEqual(zh[keys[2]], "可以登入公司架好的會議助手伺服器。不登入也照舊能用所有本機的功能。")
        self.assertNotIn("雲端", zh[keys[3]])
        self.assertEqual(en[keys[0]], "")
        self.assertTrue(en[keys[1]].endswith("(transcript, audio, speakers)."), en[keys[1]])
        self.assertNotIn("Cloud", en[keys[2]] + en[keys[3]])
        self.assertEqual(hans[keys[0]], "")
        self.assertNotIn("云端", hans[keys[2]] + hans[keys[3]])

    def test_f15_site_sentence_drift_fails(self):
        self.add_f15_strings(zh_site="還沒有拾音:%@")   # 上游把全形冒號改成半形：phrase 對不到
        run("apply", self.app)
        code, out = run("check", self.app)
        self.assertEqual(code, 1, out)
        self.assertIn("還有「還沒有會議助手」", out)

    def test_drops_format_only_for_flagged_phrase(self):
        self.assertEqual(brand.checked("還沒有拾音：%@", "", "test"), "")
        with self.assertRaises(brand.FormatMismatch):
            brand.checked("要結束拾音嗎？%@", "要結束會議助手嗎？", "test")
        with self.assertRaises(brand.FormatMismatch):
            brand.checked("還沒有拾音：%@", "%lld", "test")

    def test_drops_format_only_what_the_phrase_drops(self):
        # REV-UP55 P3-2：額度是命中的 phrase 自己的格式碼差額；句子裡其他必留的插值少了要失敗
        with self.assertRaises(brand.FormatMismatch):
            brand.checked("寄給 %@。還沒有拾音：%@", "", "test")
        with self.assertRaises(brand.FormatMismatch):
            brand.checked("寄給 %lld 人。還沒有拾音：%@", "寄給 人。", "test")
        self.assertEqual(brand.checked("寄給 %@。還沒有拾音：%@", "寄給 %@。", "test"), "寄給 %@。")
        self.assertEqual(brand.brand("寄給 %@。還沒有拾音：%@", "zh-Hant"), "寄給 %@。")
        # 同一個 phrase 出現兩次：額度兩個
        self.assertEqual(brand.checked("還沒有拾音：%@ 還沒有拾音：%@", " ", "test"), " ")
        with self.assertRaises(brand.FormatMismatch):
            brand.checked("還沒有拾音：%@ %@", "", "test")

    def test_format_mismatch_raises(self):
        saved = brand.CONFIG["names"]["zh-Hant"]
        try:
            brand.CONFIG["names"]["zh-Hant"] = {"拾音": "%@"}
            with self.assertRaises(brand.FormatMismatch):
                brand.checked("要結束拾音嗎？", brand.brand("要結束拾音嗎？", "zh-Hant"), "test")
        finally:
            brand.CONFIG["names"]["zh-Hant"] = saved


class Compare(unittest.TestCase):
    """brand.py compare 的 exit code（fork design §F0.4）：0 相同、1 有差異、2 工具或輸入錯誤"""

    def make(self, name, strings):
        app = self.tmp / name
        (app / "Contents/Resources/en.lproj").mkdir(parents=True)
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleName": "MA"}))
        (app / "Contents/Resources/en.lproj/Localizable.strings").write_bytes(plistlib.dumps(strings))
        return app

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_same_is_0(self):
        code, out = run("compare", self.make("A.app", {"a": "A"}), self.make("B.app", {"a": "A"}))
        self.assertEqual(code, 0, out)

    def test_difference_is_1(self):
        code, out = run("compare", self.make("A.app", {"a": "A"}), self.make("B.app", {"a": "B"}))
        self.assertEqual(code, 1, out)

    def test_missing_info_plist_is_2(self):
        bad = self.tmp / "Bad.app"
        bad.mkdir()
        code, out = run("compare", bad, self.make("B.app", {"a": "A"}))
        self.assertEqual(code, 2, out)
        self.assertIn("Info.plist", out)

    def test_no_strings_is_2(self):
        bad = self.make("Bad.app", {"a": "A"})
        (bad / "Contents/Resources/en.lproj/Localizable.strings").unlink()
        code, out = run("compare", self.make("A.app", {"a": "A"}), bad)
        self.assertEqual(code, 2, out)

    def test_legacy_branded_key_still_matches(self):
        """REV-F13 P2-3：舊版的鍵是 fork 寫死的「結束會議助手」、新版是上游的「結束拾音」，值相同 → 對得上、沒有差異；
        拿掉型的 phrase（to 是空的）不能讓 unbrand_key 膨脹"""
        old = self.make("Old.app", {"結束會議助手": "Quit Meeting Assistant", "a": "A"})
        new = self.make("New.app", {"結束拾音": "Quit Meeting Assistant", "a": "A"})
        code, out = run("compare", old, new)
        self.assertEqual(code, 0, out)
        self.assertIn("差異 0 條", out)
        self.assertEqual(brand.unbrand_key("打開會議助手"), "打開拾音")
        self.assertTrue(any(p["to"] == "" for p in brand.CONFIG["phrases"]), "這個測試要有拿掉型的 phrase 才有意義")

    def test_unreadable_strings_is_2(self):
        bad = self.make("Bad.app", {"a": "A"})
        (bad / "Contents/Resources/en.lproj/Localizable.strings").write_bytes(b"\x00 not a plist")
        code, out = run("compare", self.make("A.app", {"a": "A"}), bad)
        self.assertEqual(code, 2, out)


class Guides(unittest.TestCase):
    def guides(self, edit=None):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            srcs = []
            for name in ("install-guide.html", "install-guide.en.html"):
                text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
                if edit and edit[0] == name:
                    self.assertIn(edit[1], text)
                    text = text.replace(edit[1], edit[2])
                (tmp / "src").mkdir(exist_ok=True)
                (tmp / "src" / name).write_text(text, encoding="utf-8")
                srcs.append(tmp / "src" / name)
            code, out = run("guides", tmp / "out", *srcs)
            again = run("guides", tmp / "out2", *[tmp / "out" / s.name for s in srcs]) if code == 0 else None
            same = again and all((tmp / "out" / s.name).read_bytes() == (tmp / "out2" / s.name).read_bytes() for s in srcs)
            return code, out, again, same

    def test_guides_ok_and_idempotent(self):
        code, out, again, same = self.guides()
        self.assertEqual(code, 0, out)
        self.assertEqual(again[0], 0, again[1])
        self.assertTrue(same)

    def test_menu_name_drift_fails(self):
        code, out, _, _ = self.guides(("install-guide.html", "也可以從「拾音」選單選", "也可以從『拾音』選單選"))
        self.assertEqual(code, 1, out)
        self.assertIn("guide:install-guide.html：缺少必要的整句", out)

    def test_quarantine_command_drift_fails(self):
        code, out, _, _ = self.guides(("install-guide.en.html", "/Applications/Shiyin.app", "/Applications/Shiyin*.app"))
        self.assertEqual(code, 1, out)
        self.assertIn("guide:install-guide.en.html：缺少必要的整句", out)



class ReleaseNotesForApp(unittest.TestCase):
    """F13.3：shiyin-update.json 的 notes 拿掉「基於上游」，其他行不變"""

    def run_notes(self, notes):
        p = subprocess.run([sys.executable, str(ROOT / "scripts/fork/release-notes.py"), "app"], input=notes,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def test_drops_only_upstream_lines(self):
        notes = ("會議助手 5.0.4：副標\n- 基於上游 拾音 5.0.0\n- 第一項\n- 基於上游的設計（不是那一行）\n\n"
                 "Meeting Assistant 5.0.4: Sub\n- Based on upstream Shiyin 5.0.0\n- First\n")
        self.assertEqual(self.run_notes(notes),
                         "會議助手 5.0.4：副標\n- 第一項\n- 基於上游的設計（不是那一行）\n\nMeeting Assistant 5.0.4: Sub\n- First\n")

    def test_empty_and_crlf(self):
        self.assertEqual(self.run_notes(""), "")
        self.assertEqual(self.run_notes("會議助手 5.0.5\r\n- 基於上游 拾音 5.0.0\r\n- 改了\r\n"), "會議助手 5.0.5\n- 改了\n")


if __name__ == "__main__":
    unittest.main()
