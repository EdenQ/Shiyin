#!/usr/bin/env python3
"""golden-compare.py 的品牌替換規則（fork design §F16.7，方案 A）：正例與負對照"""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('golden_compare', Path(__file__).with_name('golden-compare.py'))
gc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gc)
PATTERNS = gc.localized_patterns()
CRASH = '執行這個工作時拾音意外結束了 2 次，已經停止自動重試。可以按「重試」再試一次。'


class Brand(unittest.TestCase):
    def test_localized_string_branded(self):
        got = gc._brand.brand(CRASH, 'zh-Hant')
        self.assertNotEqual(got, CRASH)
        self.assertTrue(gc.branded_equal({'error': CRASH, 'n': 2}, {'error': got, 'n': 2}, PATTERNS))

    def test_identical_passes(self):
        self.assertTrue(gc.branded_equal({'a': [CRASH, 1]}, {'a': [CRASH, 1]}, PATTERNS))

    def test_non_localized_string_must_stay(self):
        text = '逐字稿裡有人說拾音很好用'   # fixture 內容，不是翻譯表的字串
        self.assertFalse(gc.branded_equal({'t': text}, {'t': gc._brand.brand(text, 'zh-Hant')}, PATTERNS))

    def test_localized_string_changed_otherwise(self):
        self.assertFalse(gc.branded_equal({'error': CRASH}, {'error': CRASH.replace('2 次', '3 次')}, PATTERNS))

    def test_structure_must_match(self):
        got = gc._brand.brand(CRASH, 'zh-Hant')
        self.assertFalse(gc.branded_equal({'error': CRASH}, {'error': got, 'extra': 1}, PATTERNS))
        self.assertFalse(gc.branded_equal([CRASH], [got, got], PATTERNS))
        self.assertFalse(gc.branded_equal({'n': 1}, {'n': '1'}, PATTERNS))

    def test_format_specifier_key(self):
        keys = [p for p in PATTERNS if p.fullmatch(CRASH)]
        self.assertTrue(keys, '翻譯表要有這一句')


class Files(unittest.TestCase):
    """json_branded_equal：只放行實際發生的品牌替換（REV-F16impl P2-5）"""
    def run_pair(self, exp, got):
        import tempfile
        d = Path(tempfile.mkdtemp())
        (d / 'e.json').write_bytes(exp.encode('utf-8'))
        (d / 'g.json').write_bytes(got.encode('utf-8'))
        return gc.json_branded_equal(d / 'e.json', d / 'g.json', PATTERNS)

    def dump(self, obj):
        import json
        return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + '\n'

    def test_brand_only_passes(self):
        self.assertTrue(self.run_pair(self.dump({'error': CRASH, 'n': 2}), self.dump({'error': gc._brand.brand(CRASH, 'zh-Hant'), 'n': 2})))

    def test_format_only_fails(self):
        self.assertFalse(self.run_pair(self.dump({'a': 1}), '{"a": 1}\n'))

    def test_duplicate_key_fails(self):
        self.assertFalse(self.run_pair('{\n  "a": 1\n}\n', '{\n  "a": 0,\n  "a": 1\n}\n'))

    def test_brand_plus_other_diff_fails(self):
        self.assertFalse(self.run_pair(self.dump({'error': CRASH, 'n': 2}), self.dump({'error': gc._brand.brand(CRASH, 'zh-Hant'), 'n': 3})))

    def test_brand_plus_crlf_fails(self):
        got = self.dump({'error': gc._brand.brand(CRASH, 'zh-Hant'), 'n': 2})
        self.assertFalse(self.run_pair(self.dump({'error': CRASH, 'n': 2}), got.replace('\n', '\r\n')))

    def test_crlf_in_both_brand_passes(self):
        exp = self.dump({'error': CRASH, 'n': 2}).replace('\n', '\r\n')
        got = self.dump({'error': gc._brand.brand(CRASH, 'zh-Hant'), 'n': 2}).replace('\n', '\r\n')
        self.assertTrue(self.run_pair(exp, got))

    def test_no_brand_diff_fails(self):
        self.assertFalse(self.run_pair(self.dump({'n': 2}), self.dump({'n': 3})))


if __name__ == '__main__':
    unittest.main()
