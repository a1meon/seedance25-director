#!/usr/bin/env python3
"""交付前机器检查：把能用规则判断的自检项一次查完（字数、镜头号、时间段、台词、素材编号、诱因词）。

用法：
  python3 prompt_check.py prompt.txt                 # 文戏
  python3 prompt_check.py prompt.txt --wu            # 武戏（含打斗镜头的段落）
  可选：--duration 30       目标时长，检查台词总量装不装得下
        --script script.txt 用户台词（每行一句，只放台词原文），检查有没有漏字、改字
        --speed 4           语速上限（字/秒），默认 5
        --keep 通红,青筋    用户在对话里当面要的效果，放行；剧本里写着不算
        --names 甲,乙       角色名；省略时从【人物与站位】的括注和素材行里认
        --framed            已用 previz 核对过谁在画面里，这里不再按字面猜

输出两类结果：
  [必须改] 违反硬规则，退出码 1
  [请确认] 可能有意为之，看一眼再决定
查到会被做满的词时，附上 performance.md 0.2 表里对应的安全写法。
检查不了的（表演好不好、站位清不清楚、触发合不合理）仍按 SKILL.md 第七节自己看。
"""
import argparse
import os
import re
import sys

TRIGGERS = ("眼眶 含泪 泪光 水光 湿润 泛红 脸红 通红 红了眼 红着眼 抿嘴 抿唇 抿紧 抿成 咬唇 咬住下唇 皱眉 蹙眉 "
            "皱起眉 眉头 眼神有光 眼前一亮 眼睛发亮 眼里放光 灵光 目光如炬 瞳孔 颤抖 发抖 青筋 冷笑 哽咽 哭腔 "
            "沾满 满脸 满嘴 满身 浑身 布满 糊满 一身血 吐血").split()
EMPTY = "电影感 高级感 史诗级 震撼 炫酷 8K 超高清 行云流水 你来我往 交手数招 见招拆招".split()
CONTEXT = "上一段 上一刻 上一集 上一镜头组 同上 如前 接着上 承接上 刚才那场".split()
INNER = "内心 意识到 感到 仿佛 心里 为了不让".split()
NEG = re.compile(r"不要|不出现|禁止|避免|没有(?=任何|人|眼泪|流泪|血|吐血|特效|光斑|粒子|水印|畸形|多余|字幕|发光)")
EDIT_WORDS = "编辑视频 增加 加上 删除 去掉 修改 替换 改成 向前延长 向后延长 延续 续写".split()


# 一写就演到顶格的词。剧本里最常见，所以必须改，只有用户当面要才用 --keep 放行
BODY = r"(?:脸|面色|面颊|颊|耳|脖|颈|眼|眶|鼻|额|皮肤|肤色|嘴|唇|手|胸|身|衣|袖|头发)"
FULL = [re.compile(p) for p in (
    r"涨(?:得|的|了)?(?:满脸|脸)?(?:通|发|绯|紫|血)?红|(?:脸|面)[^，。；\n]{0,4}涨(?:得|的|成)[^，。；\n]{0,4}[红紫]|憋(?:得|的)?(?:满脸)?(?:通|发)?红|羞红|面红耳赤|脸红|红晕|潮红|酡红|红(?:了|着)(?:脸|眼|眶)",
    BODY + r"[^，。；\n]{0,8}(?:通红|发红|泛红|绯红|红透|血红|充血|(?:红|紫|白|青)得)|(?:通红|血红|泛红|发红|绯红)的?" + BODY,
    r"煞白|惨白|铁青|面无血色|面如死灰|面如土色|脸色(?:一|发|变|瞬间|刷地)?(?:发|变|唰地)?(?:白|青|紫|红|黑)(?!色)",
    r"青筋|咬牙切齿|目眦|怒目|圆睁|瞪(?:大|圆)|狰狞|(?:五官|面容|脸)[^，。；\n]{0,4}(?:扭曲|皱成)",
    r"满脸(?!笑)|满嘴|满身|一身(?:是)?(?:血|泥|汗|灰)|满头大汗|大汗淋漓|汗如雨下|泪流满面|泪如雨下",
    BODY + r"[^，。；\n]{0,6}(?:沾满|布满|糊满)|(?:沾满|布满|糊满)[^，。；\n]{0,8}的?" + BODY,
    r"眼睛(?:发亮|发光|一亮)|眼里放光|眼前一亮|两眼放光|目光如[炬刀]|(?:眼中|眼里|眼底)[^，。；\n]{0,6}(?:寒光|怒火|冒火|喷火)",
)]
# 剧本腔：结论、比喻、程度。模型演不出来，或者演成最典型的样子
LITERARY = re.compile(r"仿佛|宛如|宛若|犹如|如同|恍若|似的|怒不可遏|气急败坏|歇斯底里|撕心裂肺|痛不欲生|悲痛欲绝|惊慌失措|不可置信|难以置信|五味杂陈|万念俱灰|失魂落魄|悲愤|羞愤|绝望|崩溃|暴怒|震怒|惊恐|惊骇")
# 看得见的状态和动作。站、坐、听、看、闭嘴、手垂着不算：只写这些，人会定在那里
LIVE = re.compile(r"走|跑|跳|蹦|爬|蹭|钻|扎进|掉|跌|摔|瘫|塌|拢|掀|合上|出画|哆嗦|激灵|离开|溜达|踱|跟[在上]|紧跟|叼|睁|闭上|蹿|散开|愣|怔|撞|蹬|架|抵|压|勒|掐|砸|捶|挣|拽|拖|扯|冲|推|拉|伸|抬|放下|放[到进回]|转[过身头开向]|回头|扑|退|递|瞥|扫了?|打量|张望|探|眨|吞咽|咽|咬|嚼|吃|喝|抓|擦|拍|指[了着向]|挥|笑|收[紧回拢起]|松开|攥|捏|握|举|提[着起]|捧|端|拿|按|摸|摩挲|缩|吸|喘|呼吸|起伏|动|停[住下在]|说|喊|问|念|唱|哭|翻|写|整理|收拾|低头|低着头|点头|摇头|头[^，。]{0,4}[低偏歪]|偏[过着]|靠[过近上]|前倾|后仰|交谈|碰杯|倒[下在地]|睡|昏|闭着眼|冻住|冻在|定住|僵|搭|插|抱|扶|撑|数|敲|揉|扇|搓|跟着|绕|晃|踩|踢|打|砍|刺|劈|挡|躲|跪|蹲下|坐下|站起|起身|弯腰|俯身|飘|流|落|颤|抖|绷|扬|挑|皱|排队往前|忙")
EXTRA = re.compile(r"群演|众人|人群|群众|路人|行人|围观的?[\u4e00-\u9fff]{0,2}|宾客|百姓|侍卫|士兵|士卒|保镖|随从|丫鬟|侍女|太监|弟子|村民|学生|同学|同事|店员|服务员|顾客|客人|食客|乘客|护士们|护卫|黑衣人|旁人")
VOICE = re.compile(r"声|音|说|喊|问|喝|骂|叫|笑(?!意)|唱|念|答|接话|脚步")
CROWD = "众人 人群 群众 路人 围观者 宾客 宾客们 百姓 侍卫 士兵 同学们 旁人 其他人 所有人 大家".split()


def safer(words):
    """从 performance.md 的替换表里取出命中的那几行，不用整张表进上下文。"""
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "references", "performance.md")
    if not os.path.exists(p):
        return []
    rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in open(p, encoding="utf-8") if l.startswith("|")]
    out = []
    for r in rows:
        if len(r) == 3 and any(w in r[1] for w in words) and r not in out:
            out.append(r)
    return [f"    想要「{r[0]}」→ {r[2]}" for r in out[:6]]


def visible(text):
    return sum(1 for c in text if not c.isspace())


TONE = "āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜńňǹḿ"
PINYIN = re.compile(rf"[A-Za-zü]*[{TONE}][A-Za-zü{TONE}]*")       # 带声调符号的拼音，一个算一个字
LATIN = re.compile(rf"[A-Za-zü{TONE}]+[1-5]?")


def spoken(text):
    return len(re.findall(rf"[\u4e00-\u9fff0-9]|[A-Za-zü{TONE}]+", text))


def said(row, lines, token):
    """用户的一句台词有没有出现；token 匹配到的拼音可以顶替任意一个汉字。"""
    got = re.sub(r"\s", "", token.sub("\ue000", "".join(lines)))
    want = re.sub(r"\s", "", token.sub("\ue000", row) if token is PINYIN else row)
    return re.search("".join(f"(?:{re.escape(ch)}|\ue000)" if "\u4e00" <= ch <= "\u9fff" else re.escape(ch) for ch in want), got)


def offscreen(h, body, who, place, a, must, look):
    """画外的人和东西写了名字，模型会把它画进这一镜。只有画外的声音可以写是谁的。"""
    tag, seg = f"镜头{h.group(1)}", re.sub(r"\{.*?\}", "{}", body[len(h.group(0)):], flags=re.S)
    parts = [c.strip() for c in re.split(r"[，。；：\n]", seg) if c.strip()]
    sents = [x for x in re.split(r"[。；\n]", seg) if x.strip()]
    names = sorted(who, key=len, reverse=True)
    told = set()
    for c in parts:
        m = re.search(r"画外的(?!声|音|一声|那声)([^，。；]{1,8})|(?<!从)画外(" + ("|".join(map(re.escape, names)) or r"\0") + ")", c)
        if m and not VOICE.search(c[m.start():]):
            told |= {x for x in names if x in c[m.start():]}
            must.append(f"{tag} “{c[:20]}”写了画外是谁或是什么，会被画进这一镜：只写方向，如“看向右边画外”")
            continue
        m = re.search(r"[^，。；]{1,12}(?:都|仍|还)?(?:在|位于|留在|处于)(?:[左右]边)?(?:画外|画框(?:以?外|[上下左右]方|[左右]边)|镜头外|镜头背后)", c)
        if m and any(x in m.group(0) for x in names) and any(c in x and "{}" in x for x in re.split(r"[。；\n]", seg)):
            told |= {x for x in names if x in m.group(0)}
            look.append(f"{tag} “{c[:20]}”：画外的人说话，写成“画外传来某某的声音，<语气>说：”，不写他的动作和样子")
        elif m and not VOICE.search(c) and not re.search(r"视线|目光|看|望", c):
            must.append(f"{tag} “{c[:20]}”写了拍不到的东西，会被画进来：整句删掉")
    if a.framed or not sents:
        return
    # 没有平面图时按字面看：构图句交代了谁，后面就只该写谁
    seen = set()
    for k, x in enumerate(sents):
        if k == 0 or (place.search(x) and not re.search(r"画外", x)) or re.search(r"进入?画面|入画|走进|跑进|冲进|闯进|进来|出现|露出|从[^，。]{0,8}[左右前后上下侧][^，。]{0,8}(?:跑|走|冲|扑|钻|探|伸)", x):
            seen |= {n for n in names if n in re.sub(r"画外[^，。]*", "", x)}
    if not seen:
        return
    for n in names:
        if n in seen or n in told:
            continue
        c = next((c for c in parts if n in c and not (VOICE.search(c) and "画外" in seg)), None)
        if c:
            (look if a.wu else must).append(f"{tag} 构图句里没有{n}，后面却写了“{c[:20]}”，{n}会被画进来：看向他只写方向，他的反应放进拍得到他的镜头；他真在画面里，就在构图句写明在哪边")
    for n in CROWD:
        c = next((c for c in parts if n in c and not VOICE.search(c)), None)
        if c and n not in sents[0]:
            look.append(f"{tag} 写到了“{n}”，构图句里没有：拍不到就删掉，拍得到就写明在哪边")
            break


def idle(h, body, who, a, must, look):
    """画面里的每个人都要有状态；只写了位置、闭嘴、听着、看着的，成片里会呆住。"""
    tag, seg = f"镜头{h.group(1)}", re.sub(r"\{.*?\}", "{}", body[len(h.group(0)):], flags=re.S)
    if "控位镜头" in h.group(0) or "控位镜头" in seg:
        return
    seg = re.sub(r"（[^）\n]*）", "", seg)
    names, own, now, here = sorted(who, key=len, reverse=True), {}, None, set()
    name = re.compile("|".join(map(re.escape, names))) if names else re.compile(r"(?!)")
    extras, crowd = "", False
    for k, sent in enumerate(x for x in re.split(r"[。；\n]", seg) if x.strip()):
        if k == 0:
            here |= {n for c in re.split(r"[，：]", sent) if re.search(r"[左右](?:半?边|侧)|中间|中央|前景|后景|近处|深处|身后", c)
                     for n in name.findall(re.sub(r"画外.*|(?:看着?|望着?|盯着?|面?朝|向).*", "", c))}
        crowd = bool(EXTRA.search(sent)) or crowd and not name.search(sent)      # 后面没提别人的句子还在说群演
        if crowd:
            extras += sent + "。"
        for c in re.split(r"[，：]", sent):
            at = [] if "画外" in c and VOICE.search(c) else name.findall(c)
            if re.search(r"[两三四几]人|他们|她们|众人|所有人|彼此", c) and not at:
                at = list(own)
            elif at and re.fullmatch(r"\s*(?:同时|随后|接着|这时|只有|而)?(?:[^，]*[是有])?(?:主体)?", c[:c.index(at[0])]):
                now = at[0]                                     # 小句的主语；“看着某某”里的某某不算
                here.add(now)
            elif now and now not in at:
                at = [now, *at]
            for n in at or [now] * bool(now):
                own[n] = own.get(n, "") + "，" + c
        if not name.search(sent) and not re.match(r"\s*[他她它]", sent):
            now = now if len(own) == 1 else None
    for n, t in own.items():
        if n not in here:                                       # 只是被看、被提到，没写他在画面里
            continue
        t = re.sub(r"(?:闭着?[嘴口]|[双两]手(?:自然)?(?:垂|放)在(?:身侧|身体两侧|身前)|被[^，]{0,8}挡住[^，]*|没有[^，]{0,4}挡住[^，]*|露出[^，]*|[背面侧]对镜头|(?:视线|目光|眼睛)?(?:看|望|盯)(?:着|向)[^，]*)", "", t)
        # 动词列不全：写了身体哪个部位在做什么，也算有状态
        if not LIVE.search(t) and not re.search(r"(?:手|指|(?<!镜)头|肩膀?|嘴角|视线|目光|眼睛|下巴|腿|脚|膝盖?|腰)[^，]{0,3}(?!以上|以下|入画|靠近)[^，左右上下中在]{2,}", t):
            (look if a.wu else must).append(f"{tag} {n}在画面里，只写了位置，没写在做什么，会呆住：给一件手上的事或一个小反应（performance.md 第 8.1 节）；不需要他就收紧景别或换机位。按字面认，已经写了动作的换个常见动词")
    if extras and not LIVE.search(re.sub(r"被[^，]{0,8}挡住[^，]*", "", extras)):
        m = EXTRA.search(extras).group(0)
        (look if a.wu else must).append(f"{tag} “{m}”在画面里没有状态，会呆站着：写成两三种不同的事（“有人……，有人……”）；虚化的写一句整体的走动或忙碌")


def section(text, name):
    m = re.search(rf"【{name}】\n?(.*?)(?=\n【(?:生成目标|参考素材职责|人物与站位|镜头脚本|保持一致)】|\Z)", text, re.S)
    return m.group(1).strip() if m else ""


def main():
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("prompt", nargs="?")
    ap.add_argument("--wu", action="store_true")
    ap.add_argument("--duration", type=int)
    ap.add_argument("--script")
    ap.add_argument("--speed", type=float, default=5)
    ap.add_argument("--keep", default="")
    ap.add_argument("--names", default="")
    ap.add_argument("--framed", action="store_true")
    a = ap.parse_args()
    t = open(a.prompt, encoding="utf-8").read() if a.prompt else sys.stdin.read()
    must, look = [], []

    n, limit = visible(t), 3500 if a.wu else 2500
    if n > limit:
        must.append(f"全文 {n} 字，超过硬上限 {limit}")

    goal, refs = section(t, "生成目标"), section(t, "参考素材职责")
    cast, shots, keep = section(t, "人物与站位"), section(t, "镜头脚本"), section(t, "保持一致")
    if not shots:
        must.append("没有找到【镜头脚本】")
    if goal and not re.match(r"全程.*(BGM|字幕|音乐)", goal, re.I):
        must.append("【生成目标】第一句不是“全程无BGM，无字幕。”（用户要配乐或字幕时可改写）")
    if visible(keep) > 60:
        look.append(f"【保持一致】{visible(keep)} 字，超过 60（白模的保持句除外）")

    # 镜头号
    heads = list(re.finditer(r"^镜头\s*(\d+)\s*｜(.*)$", shots, re.M))
    nums = [int(h.group(1)) for h in heads]
    if nums and nums != list(range(nums[0], nums[0] + len(nums))):
        must.append(f"镜头号不连续或重复：{nums}")

    # 时间段：连续、从 0 开始、整数秒、装得下台词
    spans = []
    for i, h in enumerate(heads):
        body = shots[h.start(): heads[i + 1].start() if i + 1 < len(heads) else len(shots)]
        if a.wu is False and visible(body) > (400 if i == 0 else 300):
            look.append(f"镜头{h.group(1)} 有 {visible(body)} 字，考虑拆镜或删次要细节")
        m = re.search(r"(\d+)\s*-\s*(\d+)\s*秒", h.group(2))
        if m:
            s, e = int(m.group(1)), int(m.group(2))
            spans.append((h.group(1), s, e))
            words = sum(spoken(x) for x in re.findall(r"\{(.*?)\}", body, re.S))
            if words and words / a.speed > e - s:
                must.append(f"镜头{h.group(1)} 台词 {words} 字，{e - s} 秒说不完（按 {a.speed:g} 字/秒至少 {words / a.speed:.1f} 秒）")
    if re.search(r"\d\.\d+\s*-\s*\d|\d\s*-\s*\d+\.\d+\s*秒", shots):
        must.append("时间段用了小数，只支持整数秒")
    if spans:
        if len(spans) != len(heads):
            must.append("有的镜头写了时间段、有的没写，要么都写要么都不写")
        if spans[0][1] != 0:
            must.append("第一个时间段不是从 0 秒开始")
        for p, q in zip(spans, spans[1:]):
            if p[2] != q[1]:
                must.append(f"时间段不连续：镜头{p[0]} 到 {p[2]} 秒，镜头{q[0]} 从 {q[1]} 秒开始")
        if spans[-1][2] > 30:
            must.append(f"时间段排到 {spans[-1][2]} 秒，单次最长 30 秒")
        if a.duration and spans[-1][2] != a.duration:
            must.append(f"时间段排到 {spans[-1][2]} 秒，目标是 {a.duration} 秒")

    else:
        total = sum(spoken(x) for x in re.findall(r"\{(.*?)\}", t, re.S))
        if a.duration and total / a.speed > a.duration:
            must.append(f"台词共 {total} 字，按 {a.speed:g} 字/秒要 {total / a.speed:.0f} 秒，超过目标 {a.duration} 秒")
    if spans:
        look.append("写了时间码：只有用户给了时间段或要求按秒控制时才写，否则去掉")

    # 构图：每一镜都要写位置。观众视角只用来推算左右，不写进提示词
    m = re.search(r"[^，。：；\n]{0,2}观众的?(?:视角|角度)[^，。：；\n]{0,4}|从观众", re.sub(r"\{.*?\}", "", t, flags=re.S))
    if m:
        must.append(f"写了“{m.group(0)}”：模型可能把左右反着拍；删掉这句，直接写左边是谁、右边是谁")
    place = re.compile(r"[左右](?:半?边|侧|端|前景|后景|前方|后方)|中间|中央|正中|居中|前景|后景|近处|深处|离镜头(?:最|较|很|更)?[近远]|占满|充满|画面(?:的)?[上下左右]|[上下]方")
    pron = re.compile(r"(?<![其吉])[他她它]们?(?!人)|对方|那人|此人")
    m = re.search(r"(?:(?<![其吉])[他她它]们?|对方|那人)(?:自己)?的?(?:对面|旁边|身旁|身边|身后|身前|背后|跟前|面前|[左右前后][边侧面方]|左右|前后)", cast)
    if m:
        must.append(f"【人物与站位】写了“{m.group(0)}”：指代不清，要先猜“{m.group(0)[0]}”是谁；换成角色名，再写挨着什么")
    elif pron.search(cast):
        look.append(f"【人物与站位】用了代词“{pron.search(cast).group(0)}”：只用角色名")
    for h, nxt in zip(heads, heads[1:] + [None]):
        seg = re.sub(r"\{.*?\}", "", shots[h.end(): nxt.start() if nxt else len(shots)], flags=re.S)
        if not place.search(seg):
            (look if a.wu else must).append(f"镜头{h.group(1)} 没写人物在画面哪里（左右、前后、远近）")
        sents = [x for x in re.split(r"[。\n]", seg) if x.strip()]
        comp = sents[:1]                             # 构图句：第一句，加上后面还在交代位置、没有开始动作的句子
        for x in sents[1:]:
            if not place.search(x) or re.search(r"走|跑|推|拉|伸|抬|放|转|扑|退|递|说|看|望|倾|握|按|举|提|捧|插|撑|画外", x):
                break
            comp.append(x)
        m = pron.search("。".join(comp))
        if m:
            near = "。".join(comp)[m.start():m.start() + 8]
            look.append(f"镜头{h.group(1)} 构图句里有代词（“{near}”）：指代不清，换成角色名")

    # 朝向：露后背的人要写“背对镜头”
    for h, nxt in zip(heads, heads[1:] + [None]):
        seg = re.sub(r"\{.*?\}", "", shots[h.start(): nxt.start() if nxt else len(shots)], flags=re.S)
        faced = "背对镜头" in seg
        behind = re.search(r"过肩|越过[^，。：\n]{0,10}肩|镜头[^，。：\n]{0,12}(?:身后|背后)|跟在[^，。：\n]{0,8}(?:身后|背后)", seg)
        if behind and not faced:
            must.append(f"镜头{h.group(1)} 从人物身后拍（{behind.group(0)}），没写谁“背对镜头”，会转成正脸")
        hint = re.search(r"背影|后脑|后肩|后背对|背对(?!镜头)|背过身|转过?身|没有回头|(?:面朝|望着|看向)窗外|(?:走向|走进|朝)[^，。\n]{0,6}(?:后景|深处)", seg)
        if hint and not faced and not behind:
            look.append(f"镜头{h.group(1)} 有“{hint.group(0)}”：如果这时后背朝着观众，要写“背对镜头”")
        for x in re.findall(r"[^。\n]*背对镜头[^。\n]*", seg):
            own = re.search(r"背对镜头[^。；\n]*?(?:他|她)?的?(表情|眼神|嘴角|眼泪|眼眶)", x)
            if own:
                look.append(f"镜头{h.group(1)} 背对镜头的句子里写了“{own.group(1)}”：如果是同一个人，脸会被转过来")

    # 角度：只写“侧面”分不清正侧面还是斜侧面
    for h, nxt in zip(heads, heads[1:] + [None]):
        seg = re.sub(r"\{.*?\}", "", shots[h.end(): nxt.start() if nxt else len(shots)], flags=re.S)
        if re.search(r"(?<![正斜])侧面", h.group(0)) or re.search(r"(?:镜头|机位)[^，。；\n]{0,10}(?<![正斜])侧面|(?<![正斜])侧面(?:对着?|朝着?|面向)镜头", seg):
            look.append(f"镜头{h.group(1)} 只写了“侧面”：写清是正侧面还是斜侧面，脸露出多少")

    # 分镜：全段是不是一条平线；快剪有没有喘气镜头；甩镜有没有落点
    size = [(re.search(r"大远景|远景|中全景|大全景|全景|中近景|中景|大特写|特写|近景", h.group(2)) or [""])[0] for h in heads]
    num = [h.group(1) for h in heads]
    if not a.wu:
        for k in range(len(size) - 3):
            if size[k] and len(set(size[k:k + 4])) == 1:
                look.append(f"镜头{num[k]}–{num[k + 3]} 连续四镜都是{size[k]}：景别没有变化，除非有意这样")
                break
        push = [no for no, h in zip(num, heads) if re.search(r"推近|推到|推进|缓推|快推|急推", h.group(2))]
        if len(push) > 2 and len(push) * 2 > len(heads):
            look.append(f"一多半镜头都在推近（{'、'.join(push)}）：推多了就不再是强调，留给峰值")
    else:
        run_ = []
        for no, z in zip(num, size):
            run_ = [] if z in ("中景", "中全景", "全景", "大全景", "远景", "大远景") else run_ + [no]
            if len(run_) == 7:
                look.append(f"镜头{run_[0]}–{run_[-1]} 连续七镜没有中景以上的镜头：插一个两人同框、镜头稳住的喘气镜头，重新交代左右")
                break
        for h, nxt in zip(heads, heads[1:] + [None]):
            seg = shots[h.start(): nxt.start() if nxt else len(shots)]
            m = re.search(r"甩镜|镜头[^，。\n]{0,8}甩", seg)
            if m and not re.search(r"[向往朝][^，。\n]{0,6}(?:左|右|上|下)|(?:左|右|上|下)[^，。\n]{0,2}甩|甩(?:向|到|停|出|进|至)|落在", seg):
                look.append(f"镜头{h.group(1)} 甩镜没写方向和落点：写往哪边甩、甩停时落在谁身上")

    # 谁在这一镜里
    who = set(re.findall(r"(?:^|[。；\n])\s*([\u4e00-\u9fffA-Za-z·]{1,8})（", cast)) | set(re.findall(r"@音频\d+为([^的，。\n]{1,8})的音色", refs)) | set(re.findall(r"用于([^的，。\n]{1,8})的五官", refs))
    who |= {x for x in re.split(r"[,，、]", a.names) if x.strip()}
    for h, nxt in zip(heads, heads[1:] + [None]):
        offscreen(h, shots[h.start(): nxt.start() if nxt else len(shots)], who, place, a, must, look)
        idle(h, shots[h.start(): nxt.start() if nxt else len(shots)], who, a, must, look)

    # 归属：一句里有两个以上角色时，代词、身体部位、道具、特效要看得出是谁的
    if len(who) > 1:
        name = re.compile("|".join(map(re.escape, sorted(who, key=len, reverse=True))))
        part = re.compile(r"(?:[左右双两]手|手[指腕臂掌]?|[左右双两]?[臂腿脚膝肘肩]|胳膊|额头|头|脸|嘴角|嘴唇|下巴|后背|背|腰|上身|身体|膝盖|视线|目光|眼睛|眼泪|衣[袖领角摆]|袖口|手里|怀里|身上|掌心|指尖|刀|剑|枪|杖|光|火|气浪|波纹|冲击波)(?!头|来|去|是)")
        for h, nxt in zip(heads, heads[1:] + [None]):
            seg = re.sub(r"\{.*?\}", "{}", shots[h.end(): nxt.start() if nxt else len(shots)], flags=re.S)
            prev = set()
            for sent in re.split(r"[。；\n]", seg):
                here = set()
                clauses = re.split(r"[，：]", sent)
                both = False
                for c in clauses:
                    at = [(m.start(), m.group(0)) for m in name.finditer(c) if not c[:m.start()].endswith(("画外的", "画外"))]
                    p = re.search(r"(?<![其吉])[他她](?!们|人)", c)
                    if p:
                        known = here | {x for i, x in at if i < p.start()} or prev
                        if len(known) > 1:
                            look.append(f"镜头{h.group(1)} “{c.strip()[:18]}”里的“{p.group(0)}”可能指{'或'.join(sorted(known))}：重复写角色名，或拆成单独的句子")
                    q = part.match(re.sub(r"^\s*(?:同时|随即|紧接着|然后|只是|一只|一条|一道|一团)?", "", c))
                    if q and both and not at:
                        look.append(f"镜头{h.group(1)} “{c.strip()[:18]}”没写是谁的，前面提到了{'和'.join(sorted(here))}：补上角色名")
                    here |= {x for _, x in at}
                    if at or not q:
                        both = len({x for _, x in at}) > 1
                if here:
                    prev = here
                elif re.search(r"\S", sent):
                    prev = prev if re.search(r"[他她]", sent) else set()

    # 左右：只用画面这一套，不混用角色自己的左右
    for h, nxt in zip(heads, heads[1:] + [None]):
        seg = re.sub(r"\{.*?\}", "", shots[h.start(): nxt.start() if nxt else len(shots)], flags=re.S)
        tag = f"镜头{h.group(1)}"
        m = re.search(r"越过[^，。：\n]{0,8}[左右]肩", seg)
        if m:
            must.append(f"{tag} 写了“{m.group(0)}”：这是角色自己的左右，容易和画面左右打架；改成“镜头在某某身后”，再写他在画面哪一侧前景")
        m = re.search(r"镜头[^，。：\n]{0,8}[左右][前后]方", h.group(0))
        if m:
            look.append(f"{tag} 机位写了“{m.group(0)}”：改成侧前方 / 侧后方，左右只写画面位置")
        m = re.search(r"(?<!画面)(?:左|右)(?:半边|侧|边)?(?:脸颊|脸|颊)(?!朝|向|靠)", seg)
        if m:
            look.append(f"{tag} 写了“{m.group(0)}”：分不清是角色的还是画面的左右；改写成从哪边打来、脸靠画面哪边")
        for sent in re.split(r"[。\n]", seg):
            hit = re.search(r"从(?:画面)?(左|右)[边侧][^。]{0,16}?(?:打|砸|扇|抽|劈|踹|踢|撞)[^。]*?(?:头|脸|身体)[^。，]{0,8}?(?:甩|偏|倒|歪)向(?:画面)?(左|右)", sent)
            if hit and hit.group(1) == hit.group(2):
                must.append(f"{tag} 受击方向反了：从{hit.group(1)}边打来，应该甩向另一侧")
        side = {}
        for part in re.split(r"[；。\n]", seg.split("\n", 2)[1] if seg.count("\n") else seg):
            m = re.match(r"\s*(?:画面)?([左右])[边侧]", part) or re.search(r"(?<![朝向往到从看望])([左右])[边侧]", part)
            if m:
                side.setdefault(m.group(1), part)
        if len(side) == 2:
            out = [k for k in "左右" if re.search(rf"朝(?:向|着)?(?:画面)?{k}(?![手脚肩臂腿])", side[k])]
            if out:
                look.append(f"{tag} {'、'.join(out)}边的人脸朝画外：对照预演里这一镜的朝向；确实看着画外才保留")

    # 台词
    lines = re.findall(r"\{(.*?)\}", t, re.S)
    if t.count("{") != t.count("}"):
        must.append("台词的 { } 不成对")
    outside = re.sub(r"\{.*?\}", "", t, flags=re.S)
    for q in set(re.findall(r"[“「\"]([^”」\"]{1,20})[”」\"]", outside)):
        core = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", q)
        if core and any(core in re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", x) for x in lines):
            must.append(f"花括号外复述了台词里的“{q}”，容易诱发字幕或重复念；删掉引用")
    clean = lambda s: re.sub(r"\s", "", s)
    if re.search(r"<[^<>\n]*[\u4e00-\u9fff][^<>\n]*>", outside):
        must.append("用了尖括号 <>，里面的字可能被念成台词；去掉符号，写成普通句子")
    rest = sorted({q for q in re.findall(r"[“「\"]([^”」\"\n]{1,40})[”」\"]", outside)})
    if rest:
        must.append(f"花括号外有引号：{rest}，里面的字可能被念出来；去掉引号或改写")
    back = re.findall(r"说到|说这话|说这句|这句话|那句话|前半句|后半句|(?<!一字)(?<!个字)[一二两三四五六]个字(?![一地])|说话时|说的时候|说话的时候|说的过程|说的同时|说完|话音|再开口|再次开口|又说了一遍|重复", shots)
    if lines and back:
        look.append(f"回头提到台词的说法：{sorted(set(back))}，容易让台词念两遍；直接写下一个动作")
    late = re.findall(r"[^，。；\n{}]*(?:的时候|同时|时)[，]?[^，。；\n{}]{0,10}[说喊问道][：:]?\{", shots)
    if late:
        must.append(f"用“做某动作时说”给台词定时机：{[x.rstrip('{') for x in late]}；把台词直接放到动作的开始和结束之间")
    digit = sorted({m for x in lines for m in re.findall(r"(?<![A-Za-z0-9])[a-zü]{1,6}[1-5](?![0-9A-Za-z])", x)})
    if digit:
        must.append(f"台词里的拼音用数字标了声调：{digit}，数字会被念出来；改成字母上的声调符号")
    stray = sorted({m.group(0) for m in PINYIN.finditer(outside)})
    if stray:
        look.append(f"花括号外有拼音：{stray}；拼音只用来替换台词里读错的字，别处写汉字")
    if any(re.search(r"[（(][^）)]*[" + TONE + r"][^）)]*[）)]", x) for x in lines):
        must.append("台词里用括号注音，括号里的也会被念出来；直接用拼音替换那个字")
    seen = [clean(x) for x in lines]
    dup = sorted({x for x in seen if seen.count(x) > 1})
    if dup:
        look.append(f"同一句台词写了不止一遍：{dup}（剧本里本来就重复才保留）")
    for h, nxt in zip(heads, heads[1:] + [None]):
        body = shots[h.start(): nxt.start() if nxt else len(shots)]
        for m in re.finditer(r"\}([^{}。\n]*)", body):
            if re.search(r"语气|语速|语调|音量|声音(?!传来)|句尾", m.group(1)):
                look.append(f"镜头{h.group(1)} 台词后面还在写语气：{m.group(1)[:20]}；语气只在台词前写一次")
        n_split = len(re.findall(r"\}[^{}]*?(?:才|又|接着|继续)[^{}]{0,6}[说道]?：\{", body))
        if n_split > 1:
            look.append(f"镜头{h.group(1)} 台词拆了 {n_split} 次，一句最多拆一次")
    if a.script:
        got = clean("".join(lines))
        for row in open(a.script, encoding="utf-8"):
            if not clean(row) or clean(row) in got or said(row, lines, PINYIN):
                continue
            if said(row, lines, LATIN):
                look.append(f"台词里有拼音没标声调：{row.strip()}（轻声字才不标）")
            else:
                must.append(f"用户台词没有逐字出现：{row.strip()}")
    if lines and not re.search(r"@音频\d+", refs):
        must.append("有台词但没有写说话人的音色参考 @音频N")

    # 素材编号
    for kind in ("图片", "视频", "音频"):
        ids = sorted({int(x) for x in re.findall(rf"@{kind}(\d+)", t)})
        if ids and ids != list(range(1, len(ids) + 1)):
            look.append(f"@{kind} 编号有空缺：{ids}（用户自己的编号里有没用到的素材时正常）")
        for i in ids:
            if not re.search(rf"@{kind}{i}(?!\d)", refs):
                must.append(f"@{kind}{i} 在正文里出现，但【参考素材职责】里没有它的职责")
        cap = 30 if kind == "图片" else 10
        if len(ids) > cap:
            must.append(f"@{kind} 用了 {len(ids)} 个，上限 {cap}")

    # 用词
    find = lambda ws, s: [w for w in ws if w in s]
    body = outside
    if find(CONTEXT, body):
        must.append(f"出现模型看不到的指代：{find(CONTEXT, body)}")
    if find(EMPTY, body):
        must.append(f"空词或套话：{find(EMPTY, body)}")
    keep_words = [x.strip() for x in re.split(r"[,，、]", a.keep) if x.strip()]
    kept = lambda x: any(k in x or x in k for k in keep_words)
    blocks = [("镜头" + h.group(1), re.sub(r"\{.*?\}", "", shots[h.start(): nxt.start() if nxt else len(shots)], flags=re.S))
              for h, nxt in zip(heads, heads[1:] + [None])] + [("【生成目标】", goal), ("【人物与站位】", cast), ("【保持一致】", keep)]
    full = set()
    for tag, s in blocks:
        for c in re.split(r"[，。；：\n]", s):
            hits = [m.group(0) for p in FULL for m in p.finditer(c)]
            full |= set(hits)
            bad = [x for x in hits if not kept(x)]
            if bad:
                must.append(f"{tag} “{max(bad, key=len)}”会演到顶格：换成一两个行为。剧本里这样写也要换；只有用户当面要这个效果才加 --keep" + "".join("\n" + x for x in safer([w for w in TRIGGERS + "涨红 青筋 瞪 煞白 满头大汗".split() if any(w in b or b in w for b in bad)])[:2]))
            elif hits:
                look.append(f"{tag} 按 --keep 保留了“{hits[0]}”：在提示词外告诉用户，这个词容易演过头")
        lit = sorted(set(LITERARY.findall(re.sub(r"（[^）\n]*）", "", s))))
        if lit:
            look.append(f"{tag} 剧本腔：{lit}，是比喻或结论，不是画面；换成看得见的动作（script-analysis.md 第 0.1 节）")
    hot = [w for w in find(TRIGGERS, body) if not any(w in f or f in w for f in full)]
    if hot:
        look.append(f"会被做满的诱因词：{hot}（剧情转折非要不可才保留，剧本里写着不算理由）" + "".join("\n" + x for x in safer(hot)))
    if find(INNER, body):
        look.append(f"拍不到的词：{find(INNER, body)}")
    neg = NEG.findall("\n".join([goal.split("\n", 1)[-1] if "\n" in goal else "", cast, shots, keep]))
    if len(neg) > 1:
        look.append(f"否定句约 {len(neg)} 处（{'、'.join(neg)}），除开头固定句外最多 1 句")
    if re.search(r"@视频\d+", t) and not re.match(r"\s*(编辑|向[前后]延长|续写)", t) and find(EDIT_WORDS, body):
        look.append(f"带参考视频的生成任务里出现编辑 / 延长触发词：{find(EDIT_WORDS, body)}，可能被判成编辑任务")
    if re.search(r"\d+\s*秒\s*(内)?[^，。]{0,4}\d+\s*[次下]", body):
        look.append("用秒数控制动作频率（如“一秒摇头三次”），模型做不准，只写总次数")

    print(f"字数 {n}/{limit}，镜头 {len(heads)} 个，台词 {sum(map(spoken, lines))} 字"
          + (f"，时间段 0-{spans[-1][2]} 秒" if spans else ""))
    for x in must:
        print("[必须改]", x)
    for x in look:
        print("[请确认]", x)
    if not must and not look:
        print("全部通过")
    return 1 if must else 0


if __name__ == "__main__":
    sys.exit(main())
