"""python3 -m unittest discover -s tests"""
import contextlib
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unicodedata
import unittest
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import assets  # noqa: E402


def png(path, w=1000, h=1000):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IEND", b""))


def wav(path, sec=5, fmt=1):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    size = {1: 2, 3: 4}[fmt]
    data = b"\0" * int(8000 * size * sec)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " +
                struct.pack("<IHHIIHH", 16, fmt, 1, 8000, 8000 * size, size, size * 8) + b"data" + struct.pack("<I", len(data)) + data)


class Case(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = t.name
        self.old, assets.CONFIG = assets.CONFIG, os.path.join(t.name, "config", "assets.json")
        self.addCleanup(setattr, assets, "CONFIG", self.old)
        self.home = os.path.join(t.name, "nas", "20261015_短剧_长街灯火", "资产")
        self.a("01_角色资产/沈知微/沈知微_礼服_v001.png")
        self.a("02_场景资产/婚房/婚房_正视图（夜）_v001.png")
        self.a("02_场景资产/沈知微客厅/沈知微客厅_正视图_v001.png")
        wav(os.path.join(self.home, "04_音色资产/女主沈知微音色/女主沈知微音色_v001.wav"))
        self.run_("root", "add", os.path.join(t.name, "nas"))

    def a(self, rel, w=1000, h=1000):
        png(os.path.join(self.home, *rel.split("/")), w, h)

    def index(self, files=None, **project):
        with open(os.path.join(self.home, "资产索引.json"), "w", encoding="utf-8") as f:
            json.dump({"schema": 1, "project": project, "files": files or {}}, f, ensure_ascii=False)

    def run_(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        old, sys.argv = sys.argv, ["assets.py", *argv]
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    self.code = assets.main()
                except SystemExit as e:
                    self.code = e.code
        finally:
            sys.argv = old
        return out.getvalue() + err.getvalue() + (self.code if isinstance(self.code, str) else "")

    # 项目
    def test_project_by_partial_name_alias_and_path(self):
        self.index(name="长街灯火", aliases=["旧城来信"])
        for name in ("长街", "《长街灯火》", "旧城", os.path.dirname(self.home), self.home):
            self.assertIn("婚房_正视图", self.run_("find", name, "婚房"), name)

    def test_similar_name_is_not_picked_silently(self):
        self.index(aliases=["旧城归人来信"])
        out = self.run_("find", "新-归人来信", "婚房")
        self.assertEqual(self.code, 2)
        self.assertIn("请用户确认", out)
        self.assertNotIn("婚房_正视图", out)

    def test_two_projects_with_same_word_ask(self):
        png(os.path.join(self.root, "nas", "长街番外", "资产", "角色资产", "甲", "甲.png"))
        self.assertIn("对上了 2 个项目", self.run_("list", "长街"))

    def test_no_root_and_lost_root(self):
        self.run_("root", "remove", os.path.join(self.root, "nas"))
        self.assertIn("还没登记", self.run_("list", "长街"))
        assets.save_roots([os.path.join(self.root, "没挂载")])
        self.assertIn("连不上", self.run_("list", "长街"))

    # 查找
    def test_role_finds_voice_but_not_room(self):
        out = self.run_("find", "长街", "沈知微")
        self.assertIn("沈知微_礼服_v001.png", out)
        self.assertIn("女主沈知微音色_v001.wav", out)
        self.assertNotIn("沈知微客厅_正视图", out)
        self.assertIn("名字里也有这个词：沈知微客厅", out)

    def test_variant_filter_and_missing(self):
        self.a("01_角色资产/沈知微/沈知微_西装_v001.png")
        self.assertNotIn("礼服", self.run_("find", "长街", "沈知微：西装"))
        self.assertIn("现有：", self.run_("find", "长街", "婚房:反视图"))
        self.assertEqual(self.code, 1)
        out = self.run_("find", "长街", "安全通道")
        self.assertIn("没找到", out)
        self.assertIn("场景（2）：婚房、沈知微客厅", out)

    def test_scene_name_longer_than_folder(self):
        self.assertIn("婚房_正视图", self.run_("find", "长街", "婚房客厅"))

    def test_latest_version_and_replaced(self):
        self.a("01_角色资产/沈知微/沈知微_礼服_v002.png")
        out = self.run_("find", "长街", "沈知微")
        self.assertIn("礼服_v002", out)
        self.assertNotIn("礼服_v001", out)
        base = "01_角色资产/沈知微/沈知微_礼服_v00"
        self.index({base + "1.png": {"status": "定稿"}})
        self.assertNotIn("礼服_v001", self.run_("find", "长街", "沈知微"), "放进目录的都是定稿，只看新旧")
        self.index({base + "2.png": {"status": "停用"}})
        self.assertNotIn("礼服_v002", self.run_("find", "长街", "沈知微"))
        self.assertIn("礼服_v002", self.run_("find", "长街", "沈知微", "--all"))

    def test_near_identical_variants_are_all_listed(self):
        self.a("01_角色资产/周敏敏/周敏敏_中学素颜_v001.png")
        self.a("01_角色资产/周敏敏/周敏敏_中学（素颜）_v001.png")
        self.assertIn("## 周敏敏（2）", self.run_("find", "长街", "周敏敏"))

    def test_episode_marks(self):
        with open(os.path.join(self.home, "导出清单.json"), "w", encoding="utf-8") as f:
            json.dump({"snapshot": {"project": {"name": "《旧城》"}, "items": [
                {"target": "01_角色资产/沈知微/沈知微_礼服_v001.png", "usage_note": "1-2、2-1前序"},
                {"target": "02_场景资产/婚房/婚房_正视图（夜）_v001.png", "usage_note": "第十二集"}]}}, f, ensure_ascii=False)
        self.assertIn("★ 角色", self.run_("find", "旧城", "沈知微", "--ep", "2-1"))
        self.assertIn("☆ 角色", self.run_("find", "旧城", "沈知微", "--ep", "1-1"))
        self.assertIn("★ 场景", self.run_("find", "旧城", "婚房", "--ep", "第12集"))
        self.assertNotIn("★", self.run_("find", "旧城", "婚房", "--ep", "第2集"))

    def test_index_matches_mac_decomposed_names(self):
        name = "01_角色资产/ガガ/ガガ_礼服_v001.png"
        self.a(unicodedata.normalize("NFD", name))
        self.index({name: {"note": "开场"}})
        self.assertIn("开场", self.run_("find", "长街", "ガガ"))

    def test_mark_adds_scenes_and_keeps_the_rest(self):
        role, room = "01_角色资产/沈知微/沈知微_礼服_v001.png", "02_场景资产/婚房/婚房_正视图（夜）_v001.png"
        with open(os.path.join(self.home, "导出清单.json"), "w", encoding="utf-8") as f:
            json.dump({"snapshot": {"items": [{"target": room, "usage_note": "2-1前序"}]}}, f, ensure_ascii=False)
        self.index({role: {"usage": ["1-1"], "note": "开场", "custom": 1}}, name="长街灯火")
        self.assertIn("2 个素材", self.run_("mark", "长街", "1-2", role, os.path.join(self.home, *room.split("/"))))
        with open(os.path.join(self.home, "资产索引.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["files"][role], {"usage": ["1-1", "1-2"], "note": "开场", "custom": 1})
        self.assertEqual(data["files"][room]["usage"], ["2-1前序", "1-2"])
        self.assertEqual(data["project"]["name"], "长街灯火")
        self.assertIn("之前都记过", self.run_("mark", "长街", "1-2", role))
        for bad in (("开头", role), ("1-3", "没有.png"), ("1-3",)):
            self.run_("mark", "长街", *bad)
            self.assertNotEqual(self.code, 0)
        plan = os.path.join(self.root, "p.json")
        with open(plan, "w", encoding="utf-8") as f:
            json.dump({"1-3": [role], "第2集": [role, room]}, f, ensure_ascii=False)
        self.run_("mark", "长街", plan)
        self.assertIn("用于 1-1 1-2 1-3 第2集", self.run_("find", "长街", "沈知微"))
        self.assertEqual([x for x in os.listdir(self.home) if x.startswith(".")], [])

    def test_mark_never_overwrites_a_broken_index(self):
        path = os.path.join(self.home, "资产索引.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{half")
        self.assertIn("没有记场次", self.run_("mark", "长街", "1-2", "01_角色资产/沈知微/沈知微_礼服_v001.png"))
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "{half")

    def test_deep_projects_episodes_and_scripts(self):
        deep = os.path.join(self.root, "nas", "账号组", "甲账号", "海边一日")
        png(os.path.join(deep, "人物", "阿珍", "图片 1.png"))
        png(os.path.join(deep, "场景", "家中", "图片 2.png"))
        series = os.path.join(self.root, "nas", "账号组", "茶馆")
        png(os.path.join(series, "资产", "人物图", "第三集", "掌柜.png"))
        png(os.path.join(series, "茶馆第五集", "资产", "道具", "早点铺_道具", "DJ-018_阿文新卷_99.5.png"))
        out = self.run_("projects")
        for name in ("海边一日", "茶馆", "茶馆第五集", "长街灯火"):
            self.assertIn(f"- {name}　", out)
        self.assertIn("用于 第3集", self.run_("find", series, "掌柜"))
        self.assertIn("道具　阿文新卷｜99.5", self.run_("find", "茶馆第五集", "阿文新卷"))
        loose = os.path.join(self.root, "散图")
        png(os.path.join(loose, "白露.png"))
        self.assertIn("白露", self.run_("list", loose))
        with open(os.path.join(os.path.dirname(self.home), "第一集剧本.docx"), "wb"):
            pass
        self.assertIn("第一集剧本.docx", self.run_("scripts", "长街"))

    def test_broken_index_is_ignored(self):
        for bad in ("{坏", "[]", '{"project":[],"files":[1]}', '{"files":{"a":3},"project":{"aliases":7}}'):
            with open(os.path.join(self.home, "资产索引.json"), "w", encoding="utf-8") as f:
                f.write(bad)
            self.assertIn("婚房_正视图", self.run_("find", "长街", "婚房"), bad)

    def test_cache_and_temp_files_skipped(self):
        self.a("05_缓存文件/原图/婚房_v001.png")
        self.a("02_场景资产/婚房/.婚房_v009.png")
        self.assertIn("## 婚房（1）", self.run_("find", "长街", "婚房"))

    # 旧目录
    def test_old_layouts(self):
        old = os.path.join(self.root, "nas", "20260901_短剧_旧同学", "资产库")
        png(os.path.join(old, "场景资产", "老周办公室 夜 场景.png"))
        png(os.path.join(old, "角色资产", "顾言", "白月光套装", "图.png"))
        out = self.run_("find", "旧同学", "老周办公室:夜", "顾言:白月光")
        self.assertEqual(self.code, 0, out)
        wall = os.path.join(self.root, "nas", "红门旧事", "资产库")
        for ep in ("10", "13"):
            png(os.path.join(wall, ep, "太后.png"))
        out = self.run_("find", "红门", "太后", "--ep", "第13集")
        self.assertIn("## 太后（1）", out)
        self.assertIn("用于 第10集 第13集", out)

    # 限制
    def test_limits(self):
        for w, h, ok in ((5999, 2400, True), (6000, 3000, False), (3000, 6000, False), (299, 400, False), (300, 750, True), (1000, 390, False), (390, 1000, False)):
            p = os.path.join(self.root, "x.png")
            png(p, w, h)
            self.assertEqual(not assets.limits(p)[1], ok, (w, h))
        with open(p, "ab") as f:
            f.truncate(30_000_000)
        self.assertTrue(assets.limits(p)[1])

    def test_rules_pack_covers_finding_marking_and_offline(self):
        out = subprocess.run([sys.executable, os.path.join(os.path.dirname(assets.__file__), "ref.py"), "资产"],
                             capture_output=True, encoding="utf-8").stdout
        for title in ("什么时候找", "怎么找", "怎么选", "写进提示词和交付", "自动记场次", "连不上、没登记"):
            self.assertRegex(out, rf"## \d\. {title}")

    def test_audio_length(self):
        p = os.path.join(self.root, "x.wav")
        for fmt in (1, 3):
            wav(p, 5, fmt)
            self.assertEqual(assets.limits(p), ("5.0 秒", []))
        wav(p, 1)
        self.assertTrue(assets.limits(p)[1])


if __name__ == "__main__":
    unittest.main()
