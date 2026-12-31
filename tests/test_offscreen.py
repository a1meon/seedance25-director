"""画外的人、照抄剧本的形容：该拦的拦，正常写法不误报。python3 -B tests/test_offscreen.py"""
import os, subprocess, sys, tempfile
H = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
BASE = """【生成目标】
全程无BGM，无字幕。
仓库里，甲方逼问乙木。
写实影像，顶灯从上方照下来。

【参考素材职责】
@图片1用于甲方的五官、发型和服装。
@图片2用于乙木的五官、发型和服装。
@音频1为甲方的音色参考。

【人物与站位】
铁桌在中间。
甲方（三十岁，债主）站在左边。乙木（二十岁，欠债的人）坐在右边。

【镜头脚本】
镜头1｜全景，镜头在铁桌前方平视，固定：
左边是甲方，站着，脸朝右；右边是乙木，坐着，脸朝左。乙木闭口听着，手指抠着桌沿，甲方低声说：{钱呢？}
镜头2｜近景，镜头在甲方斜前方平视，固定：
%s
"""
def run(line, *args, script="prompt_check.py"):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8", delete=False) as f:
        f.write(BASE % line)
    r = subprocess.run([sys.executable, "-B", os.path.join(H, script), f.name, *args], capture_output=True, text=True)
    os.unlink(f.name); assert not r.stderr, r.stderr
    return r.stdout
G = "甲方在中间，胸口以上入画，脸朝右。"
BAD = ["甲方看向右边画外的乙木。", "甲方盯着乙木，手停在桌面上。", "乙木闭口听着。甲方放下手。", "乙木低下头，肩膀绷起。",
       "铁桌在画框下方，甲方放下手。", "甲方看向右边画外的铁桌。", "甲方的脸涨得通红。", "甲方的脸涨的通红。", "甲方憋红了脸。",
       "甲方额头青筋暴起。", "甲方瞪大眼睛。", "甲方脸色铁青。", "甲方脸色一白。", "甲方满脸怒容。", "甲方的耳根通红。", "甲方眼睛发红。"]
OK = ["甲方看向右边画外，手停在桌面上。", "右边画外传来乙木的声音，很低地说：{没有。}甲方的手停住。", "甲方向右冲出画面。",
      "乙木从右边走进画面，停在甲方面前，脸朝左。", "甲方右手伸向右边画外，停在半空。", "炭火烧得通红，映在墙上。甲方搓了搓手。",
      "甲方穿着红色外套，拉上拉链。", "甲方满脸笑意，拍了拍桌子。", "甲方视线落到画框下方，停了一秒。", "队伍一直延伸到画外。甲方转过头。",
      "墙上布满裂纹。甲方靠上去。", "甲方嘴角一侧提了一下，很快放平。"]
bad = 0
def need(ok, what):
    global bad
    bad += not ok; print("通过" if ok else "失败", what)
for x in BAD: need("[必须改]" in run(G + x), "该拦：" + x)
for x in OK:
    o = run(G + x); need("[必须改]" not in o and "剧本腔" not in o, "不误报：" + x + ("" if "[必须改]" not in o else o))
o = run(G + "甲方的脸涨得通红，手指收紧。", "--keep", "通红"); need("[必须改]" not in o and "--keep" in o, "--keep 放行并提醒" + o)
need("[必须改]" not in run(G + "右边乙木在画外补一句：{没有。}甲方的手停住。"), "画外的人说话只提示写法")
need("剧本腔" in run(G + "甲方仿佛被抽空了力气。"), "剧本腔提示")
need("没带 --plan" in run(G + "甲方放下手。", script="deliver.py"), "两个角色没带平面图")
import json
plan = {"aspect": "16:9", "set": [{"name": "铁桌", "pos": [0, 0], "size": [1.2, 0.6, 0.8]}], "shots": [
    {"n": 1, "size": "全景", "cam": {"pos": [0, -6], "look": [0, 0]}, "people": {"甲方": {"pos": [-1.2, 0], "face": "乙木", "act": "右手按着桌面"}, "乙木": {"pos": [1.2, 0], "face": "甲方", "pose": "坐", "act": "手指抠着桌沿"}}},
    {"n": 2, "size": "近景", "cam": {"on": "甲方", "angle": 40}, "main": "甲方", "people": {"甲方": {}}}]}
with tempfile.TemporaryDirectory() as t:
    p = os.path.join(t, "plan.json"); json.dump(plan, open(p, "w"))
    a = ("--plan", p)
    side = "右" if "[对不上]" not in run("甲方在中间，脸朝右。甲方看向右边画外。", *a, script="deliver.py") else "左"
    other = "左" if side == "右" else "右"
    G2 = f"甲方在中间，脸朝{side}。"
    o = run(G2 + f"甲方收回右手，看向{side}边画外。", *a, script="deliver.py"); need("可以交付" in o and "确认他看的" not in o, "平面图：方向对，放行" + o)
    need("确认他看的是不是" in run(G2 + f"甲方看向{other}边画外。", *a, script="deliver.py"), "平面图：看反了提示")
    need("拍不到乙木" in run(G2 + "乙木低下头。", *a, script="deliver.py"), "平面图：拍不到的人")
    need("拍不到乙木" not in run(G2 + f"{side}边画外传来乙木的声音，低声说：{{没有。}}", *a, script="deliver.py"), "平面图：画外的声音放行")
print("失败", bad); sys.exit(bool(bad))
