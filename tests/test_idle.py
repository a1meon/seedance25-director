"""画面里的人都要有状态：只写位置、闭嘴、听着的要拦，写了事的不误报。python3 -B tests/test_idle.py"""
import json, os, subprocess, sys, tempfile
sys.dont_write_bytecode = True
H = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
BASE = """【生成目标】
全程无BGM，无字幕。
面馆里，甲方向乙木要账，丙叔在旁边。
写实影像，顶灯从上方照下来。

【参考素材职责】
@图片1用于甲方的五官、发型和服装。
@音频1为甲方的音色参考。

【人物与站位】
方桌在中间。
甲方（三十岁，债主）站在左边。乙木（二十岁，欠债的人）坐在右边。丙叔（六十岁，面馆老板）站在中间的后方。

【镜头脚本】
镜头1｜中景，镜头在方桌前方平视，固定：
%s
"""
def run(x, *a):
    r = subprocess.run([sys.executable, "-B", os.path.join(H, "prompt_check.py"), *a], input=BASE % x, capture_output=True, text=True)
    assert not r.stderr, r.stderr
    return r.stdout
AB = "左边是甲方，站着，脸朝右；右边是乙木，坐着，脸朝左%s。甲方把账本推过去，低声说：{钱呢？}乙木的手指停在碗边。"
C = AB % "；中间的后方是丙叔，离镜头最远"
BAD = {"丙叔": [C, C + "丙叔闭口听着。", C + "丙叔站在柜台后面，看着两人。", C + "丙叔双手垂在身侧。"],
       "乙木": ["左边是甲方，站着；右边近处是乙木，背对镜头，露出虚化的后肩。甲方低声说：{钱呢？}", "左边是甲方，站着；右边是乙木，坐着，脸朝左，闭着嘴。甲方看着乙木，低声说：{钱呢？}"],
       "客人": [AB % "；后景是几位客人，虚化"], "士兵": [AB % "" + "士兵们站在后景的门口。"]}
OK = [C + "丙叔的拇指蹭着围裙边。", C + "丙叔右手抠着桌沿。", C + "丙叔低着头擦一只碗，听到这里手停了一下，又接着擦。", C + "丙叔翻着账页，没有抬头。", C + "丙叔屏住呼吸，眼睛跟着账本移过去，手指收紧。",
      AB % "", AB % "；后景是几位客人，虚化，低头吃面，有人端着碗找座", AB % "；后景的客人虚化成来回走动的人影",
      "左边是甲方，站着；右边近处是乙木，背对镜头，露出虚化的后肩，头慢慢低下去。甲方低声说：{钱呢？}",
      "甲方在中间，脸朝右，胸口以上入画。甲方看向右边画外，低声说：{钱呢？}",
      "甲方在中间，脸朝右。甲方把账本合上。右边画外传来乙木的声音，很低地说：{没有。}",
      "左边是甲方，右边是乙木，两人隔着方桌坐下，同时伸手去拿账本。"]
bad = 0
def need(ok, what):
    global bad
    bad += not ok; print("通过" if ok else "失败", what)
hit = lambda o, lv="[必须改]": [l for l in o.split("\n") if l.startswith(lv) and ("会呆住" in l or "会呆站着" in l)]
for who, xs in BAD.items():
    for x in xs:
        h = hit(run(x)); need(len(h) == 1 and who in h[0], f"该拦 {who}：{x[-40:]} {h if len(h) != 1 else ''}")
for x in OK:
    h = hit(run(x)); need(not h, f"不误报：{x[-40:]} {h or ''}")
need(not hit(run(C, "--wu")) and hit(run(C, "--wu"), "[请确认]"), "武戏只提示")
plan = {"shots": [{"n": 1, "size": "全景", "cam": {"pos": [0, -6], "look": [0, 0]}, "people": {
    "甲方": {"pos": [-1.2, 0], "face": 90, "act": "右手按着账本"}, "丙叔": {"pos": [0, 2], "face": 0}}}]}
def previz(p):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(p, f)
    r = subprocess.run([sys.executable, "-B", os.path.join(H, "previz.py"), f.name], capture_output=True, text=True); os.unlink(f.name)
    assert not r.stderr, r.stderr
    return r.stdout
need("画面里有丙叔，没写 act" in previz(plan), "预演：配角没写 act")
plan["shots"][0]["people"]["丙叔"]["act"] = "擦碗"; need("没写 act" not in previz(plan), "预演：写了就放行")
print("失败", bad); sys.exit(bool(bad))
