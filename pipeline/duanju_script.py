"""短剧解说口播稿写法（取自 workbuddy skill duanju-jieshuo-script，精简为可注入 prompt 的规则）。

核心目标：**不要读台词**——一句一个画面、短句、每 8–12 秒一个信息增量。
"""
import re

ROUTE_RECAP = "recap"      # 前若干集复述式：句长 2–8 字
ROUTE_HIGHLIGHT = "highlight"  # 高光式：句长 8–20 字

LIMITS = {
    ROUTE_RECAP: (16, 26),
    ROUTE_HIGHLIGHT: (16, 26),
}

PROMPT_BLOCK = """【写法：短剧解说口播稿（硬规则，违反就要重写）】
0. **你是在「讲解这部剧」，不是「念台词」**（最高优先级）：
   - 一段写一件事的**来龙去脉**：4–6 句、100–160 字，讲清起因→经过→结果→这说明什么；
   - **禁止对话转述**：不要写「她问」「母亲说」「男友回」「他答」，也不要引号台词。
     把台词的内容改写成**事情本身或她的判断**：
     ✗ 母亲问她不上学干什么，她说要跟男友过。
     ✓ 母亲的担心很实在：不上学、没工作、连房租都没有，这段感情拿什么撑。
   - 每段要有**你的理解**：这件事说明什么、她真正在意什么、这家人的问题出在哪。
     ✗ 女孩撕了通知书。母亲很生气。        ← 复述动作
     ✓ 撕通知书不是为了赌气，是想把"我的人生我自己定"这句话摆到桌上。
0.4 **全片句数控制在 45–55 句**（幻剪 54 句）。句数少、句子长，才像讲解；
   句子越多越碎，读起来就是简写。
0.42 **开头两句就是钩子**（幻剪式）：第一句可以是时间+冲突（"报道前一天，女孩直接把通知书甩在桌上"），
   但必须带动作或冲突，不能只是环境描写；第二句把矛盾摆开。
   ✓ 报到前一天，女孩把录取通知书甩在桌上，冲着母亲喊不去了！
0.45 **动作要有力度、情绪要摆出来**（这条决定好不好看）：
   - 动作用带力度的词：**甩 / 摔 / 砸 / 撕 / 拽 / 拍 / 戳 / 抡 / 掀 / 攥 / 吼 / 瞪 / 指**，
     不要用中性动词（推、放、拿、说、问、走、看）裸写；
   - 写出**朝向和对象**：朝谁甩、对谁吼、把什么推到谁面前；
   - 情绪要显性：急、怒、委屈、发狠、脸白、发抖、咬牙、冷笑、僵住；
   - 情绪高点用感叹号或短句砸下去，但一段里最多一次。
   ✗ 平：报到前一天，女孩把录取通知书推回桌上，说不去了，语气还特别平。
   ✓ 有劲：报到前一天，女孩直接把录取通知书甩在桌上，冲着她妈喊了一句：我不去了！
   ✗ 平：母亲端着刚出锅的菜，半天没把碗放下。
   ✓ 有劲：母亲端着刚出锅的菜僵在那儿，碗沿的热气一直往上冒，她一个字都没接。
0.5 **每句 18–30 字，可以用两个逗号**：主语 + 动作 + 修饰（时间/地点/状态/结果），
   不要写成「谁做了什么」的裸句。宁可多写几个字把情境铺开，也不要压缩成电报体。
   ✗ 简写：女孩拒绝大学报到。母亲愣在原地。
   ✓ 完整：报到前一天，女孩把录取通知书从桌上推了回去，说自己不去了。
   ✓ 完整：母亲端着刚出锅的菜站在那儿，半天没把碗放下，也一句话没接。
   ✓ 母亲拿出录取通知书，质问她为何放弃。
   ✓ 女孩抱着通知书，控诉母亲从小事事都管。
   ✓ 房子刚卖掉，她又要转让公司四成股份。
   ✗ 郑女士拿出通知书。郑女士质问她。   ← 单句报事实，没有两段式
1. **至少 45% 的句子要带转折词**：却 / 还 / 也 / 才 / 就 / 当场 / 立刻 / 直接 / 反而 / 刚 / 正。
   - 一句话里**不许出现两个以上不同的人**；换了人就必须换句。
   - 不许把三个镜头压成三个名词短语（那是在写分镜表，不是在讲故事）。
   ✗ 错例：味道不重，太子眼神闪躲，女人皱鼻。   ← 三个主语、三个镜头、没有动作
   ✓ 对例：味道很淡，太子却已经往后缩了半步。   ← 一个主语 + 动作 + 程度
   ✓ 对例：女人先闻到不对，鼻子皱了一下。       ← 一个主语 + 因果 + 细节
2. **每句 10–16 字**，最多一个逗号；逗号两边必须是同一个人的连续动作，不许用逗号切换人物。
3. **只用角色关系称谓，全文不用人名**（对标幻剪）：
   写「母亲」「女孩」「男友」「中介」「买家」「婆婆」「老板」这类关系词，**不要写「郑小言」「志鹏」这种人名**。
   理由：人名对第一次看的观众是负担，关系词一眼就懂。全文称谓必须统一，同一个角色不许换叫法。
   古装剧同理：写「皇帝」「贤妃」「太子」，不写具体名讳。
4. **每句必须带一个具体信息**：哪样东西、多少个、几年、什么称呼、什么后果。
   ✗ 空话：男人压回质疑。        ✓ 具体：男人一句「君无戏言」压回去。
   ✗ 空话：贤妃当场质疑。        ✓ 具体：贤妃当场顶了一句「一个孩子定不了后位」。
4. **连续 3–6 句讲同一个人/同一个场景**，形成一段「动作链」，不要一句一换人；
   换人要另起一段，用「另一边」「就在这时」「与此同时」过渡。
3. 句长：复述式 **8–10 字/句**（最多 16 字），高光式 8–20 字。句内用逗号连读，句间靠画面切；超了就拆。
4. **严禁复述台词**：不许写「他说」「她问」「对方答」「婆婆喊」这类转述，也不许照抄台词原句；
   台词只用来判断"发生了什么事"，你写的是**屏幕上看到什么、结果是什么**。
   ✗ 错例：他问她金子哪来的，她说卖了。
   ✓ 对例：金子没了。她攥着两万二。婆家人堵在门口。
5. 每 8–12 秒必须有一个信息增量（新事实 / 反转 / 打脸 / 关系变化）；连续 15 秒没新信息必掉人。
6. 首句即冲突：第一句就是冲突、结论、反差或动作，不交代背景，不出现「今天」「这部剧」「故事发生在」。
7. 过渡能压就压：铺垫一句话带过，反转和打脸全部保留。
8. 用具体数字：「二十万」「三天」「三下五除二」，不写「很多钱」「很快」。
9. 结尾停在未完成处：抬手没落下、话没说完、门没推开；不要「关注我」式收尾。
10. **动作之外必须有判断和心理**：每 3 句动作，插 1 句解释或心理——
    他为什么这么做、这件事说明什么、她在怕什么。**禁止连续两句「X 把 Y + 动词」**。
    ✗ 全是动作：郑姐把房产证翻到最后一页。小赵把两个价格写在纸上。郑姐拿起笔划掉。
    ✓ 有判断：房产证翻到最后一页，只剩这一处能变现。小赵报了价，她没应声——
      这个数比她想的还低。她把笔递过去，手停在半空。
11. **密度指标（对标爆款实测）**：每 100 字至少 0.7 个连接词（于是/但/却/此时/刚一/没想到），
    每 100 字至少 2.6 个具体信息（数字、物件、年份、称呼），主语切换不超过 22%（一段跟住一个人）。
"""

FEWSHOT = """【范例：只学结构，不要抄内容和人名】
例 1（动作链：一人一句，每句一个具体动作，换人另起）
她把协议推回桌面。
手指在纸边压了一下。
对面的人伸手来拿。
她又往前推了一寸。
一句话都没说。

例 2（物件说话：不写情绪，写看得见的东西）
老人盯着她的手腕。
腕上有一圈浅色的印子。
那是戴了多年镯子留下的。
镯子三年前就当掉了。

例 3（结果先行：先给动作结果，再补一句原因）
她抬头看清来人的脸。
手里的碗直接掉在地上。
碎瓷溅到脚边。
她没躲。
"""

BANNED_OPENERS = ("今天", "大家好", "这部剧", "本剧", "故事发生在", "给大家讲")

SPEECH_PATTERN = re.compile(
    r"(?:他|她|对方|婆婆|公公|丈夫|妻子|男人|女人|老板|母亲|父亲|儿子|女儿|众人|大家)*"
    r"(?:说|问|答|喊|骂|吼道|回道|念叨|嘟囔|嚷|开口|回了句)"
    r"[^。！？]{0,12}[「“\"]"
)
QUOTE_PATTERN = re.compile(r"[「“\"]([^」”\"]{2,40})[」”\"]")


SPEECH_VERB = r"(?:说|问|答|喊|骂|嚷|回|念叨|解释|反驳|质问|追问|反问|劝|嘱咐|警告|称|宣告)"
REPORTED_Q = re.compile(
    r"(?:问|追问|反问|质问|打听|问起)[^。！？]{0,12}(?:哪|谁|什么|怎么|为什么|多少|几|是否|要不要)|"
    r"(?:问|追问|反问|质问)[^。！？]{0,24}[？?]"
)
REPORTED_A = re.compile(
    r"(?:说|答|回|嚷|骂|道)[^。！？]{1,8}[。！？]|"
    r"(?:说|答|回)[：:「“\"]"
)

SUBJECTS = re.compile(
    r"他|她|太子|殿下|贤妃|舒妃|德妃|皇后|皇上|陛下|男人|女人|婆家|婆婆|太后|大臣|宫女|太医|众人|妹妹|姐姐|母亲|父亲|儿子|女儿"
)

def multi_subject(text: str) -> list[str]:
    """找出「一句话里换了人」的句子（分镜表式写法）。"""
    out = []
    for sentence in split_sentences(text):
        clauses = [c for c in re.split(r"[，,；;]", sentence) if c.strip()]
        if len(clauses) < 2:
            continue
        heads = []
        for clause in clauses:
            match = SUBJECTS.search(clause)
            if match:
                heads.append(match.group(0))
        if len(set(heads)) >= 2:
            out.append(sentence)
    return out


def _looks_like_shot_list(sentence: str) -> bool:
    """逗号分句都很短且没有动作动词 → 像分镜卡，不像叙述。"""
    clauses = [c.strip() for c in re.split(r"[，,；;]", sentence) if c.strip()]
    if len(clauses) < 3:
        return False
    short = sum(1 for c in clauses if len(c) <= 4)
    has_verb = any(re.search(r"了|着|过|把|被|走|站|看|抬|转|伸|缩|推|拉|抓|攥|扔|举|抱|递|接|按|敲|翻|退|躲|皱|抿|咬|盯|垂|捂|擦|端|放|收|摸|指|拍|挥", c)
                   for c in clauses)
    return short >= 2 and not has_verb


def split_sentences(text: str) -> list[str]:
    return [item.strip() for item in re.split(r"(?<=[。！？!?])\s*", str(text or "")) if item.strip()]


CONNECT_WORDS = r"于是|但|却|此时|此刻|瞬间|随后|紧跟着|刚一|就在这时|没想到|结果|反而|偏偏|居然|原来|这才|还没"
CONCRETE_WORDS = r"\d|一|二|三|四|五|六|七|八|九|十|百|千|万|年|月|天|小时|分钟|块|元|斤|把|枚|只|根|张|件|条|层|步|寸|口|碗|袋|盒|面|杯"

TARGET_CONNECT_PER_100 = 0.7
TARGET_CONCRETE_PER_100 = 2.6
MAX_SUBJECT_SWITCH_RATE = 0.22


JUDGE_WORDS = r"因为|所以|原来|其实|等于|说明|意味着|才知道|这才|分明|说白了|明明是|反而|居然|偏偏|怪不得|意思是|看来|显然|注定"
FEELING_WORDS = r"想|怕|慌|惦记|舍不得|心疼|不敢|担心|指望|难受|着急|后悔|盼|恨|怨|忍|撑|算|觉得|以为|发现"
BA_PATTERN = re.compile(r"把[^。！？，]{1,10}[，。！？]")
# 对话转述：「母亲问…」「她说…」「男友回…」——这是"读台词"，不是解说
DIALOGUE_PATTERN = re.compile(
    r"(?:母亲|女孩|女儿|男友|父亲|丈夫|妻子|婆婆|公公|老板|中介|买家|医生|他|她)"
    r"\s*(?:说|问|答|回|应|喊|嚷|解释|反驳|追问|反问|告诉|表示|承认|否认)"
)

MODIFIER_WORDS = r"已|正|刚|才|又|仍|还|一直|当时|后来|这时|那晚|次日|隔天|当天|屋里|桌上|门口|楼下|客厅|厨房|医院|公司|街上|手里|肩上|脸|眼|声音|脸色|表情|语气|门外|窗边|[0-9０-９一二三四五六七八九十百千万]"

VIVID_VERBS = r"甩|摔|砸|拽|扯|撕|拍|戳|砸|吼|喊|骂|哭|瞪|咬牙|发抖|攥|捏|掐|踹|踢|扑|冲|推搡|掀|扔|抡|指|点头|摇头|低头|抬头"
EMOTION_WORDS = r"怒|气|急|慌|怕|委屈|狠|冷|僵|白|红|抖|颤|咬牙|瞪|哭|喊|吼|骂|冷笑|发火|火大|炸|崩|难受|心疼|慌"
NEUTRAL_VERBS = r"说|问道|答|表示|告诉|放下|拿|走|站|看|坐"

TURN_WORDS = r"却|但|可|还|也|才|就|立刻|当场|直接|反而|竟然|居然|随即|随后|马上|刚|正"
TURN_RATE_MIN = 0.45          # 含转折词的句子占比（幻剪实测 48%）
MIN_SENTENCE_LEN = 12         # 幻剪中位 16、最短 13
MAX_SENTENCE_LEN = 30         # 幻剪最长 19

TARGET_JUDGE_PER_100 = 1.2     # 判断/解释句密度（每百字）
MAX_BA_RATE = 0.35             # 把字句占比上限


def metrics(text: str) -> dict:
    """量化写法（区间取自两条样片实测）。"""
    body = str(text or "")
    chars = len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", body)) or 1
    sentences = split_sentences(body)
    connect = len(re.findall(CONNECT_WORDS, body))
    concrete = len(re.findall(CONCRETE_WORDS, body))
    switches = len(multi_subject(body))
    lens = sorted(len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", s)) for s in sentences)
    lens = [n for n in lens if n]
    return {
        "chars": chars,
        "sentences": len(sentences),
        "avgLength": round(sum(lens) / len(lens), 1) if lens else 0,
        "p75Length": lens[int(len(lens) * 0.75)] if lens else 0,
        "connectPer100": round(connect / chars * 100, 2),
        "concretePer100": round(concrete / chars * 100, 2),
        "subjectSwitchRate": round(switches / max(1, len(sentences)), 2),
        "judgePer100": round(len(re.findall(JUDGE_WORDS, body)) / chars * 100, 2),
        "feelingPer100": round(len(re.findall(FEELING_WORDS, body)) / chars * 100, 2),
        "baRate": round(len(BA_PATTERN.findall(body)) / max(1, len(sentences)), 2),
        "turnRate": round(sum(1 for s in sentences if re.search(TURN_WORDS, s)) / max(1, len(sentences)), 2),
        "commaRate": round(sum(1 for s in sentences if "，" in s) / max(1, len(sentences)), 2),
        "dialogueRate": round(len(DIALOGUE_PATTERN.findall(body)) / max(1, len(sentences)), 2),
        "paragraphChars": round(chars / max(1, len([p for p in re.split(r"\\n\\s*\\n", body) if p.strip()])), 1),
        "modifierRate": round(sum(1 for s in sentences if re.search(MODIFIER_WORDS, s)) / max(1, len(sentences)), 2),
        "vividRate": round(sum(1 for s in sentences if re.search(VIVID_VERBS, s)) / max(1, len(sentences)), 2),
        "emotionRate": round(sum(1 for s in sentences if re.search(EMOTION_WORDS, s)) / max(1, len(sentences)), 2),
    }


def check(text: str, route: str = ROUTE_RECAP) -> list[str]:
    """返回问题列表；空列表表示通过。"""
    body = str(text or "")
    issues: list[str] = []
    sentences = split_sentences(body)
    if not sentences:
        return ["空稿"]
    _stats_early = metrics(body)
    if _stats_early["vividRate"] < 0.55:
        issues.append(f"只有 {_stats_early['vividRate']*100:.0f}% 的句子有「力度动作」（甩/摔/喊/吼/瞪/攥/撕…），"
                      f"其余都是中性动词，画面没冲击力")
    if _stats_early["emotionRate"] < 0.35:
        issues.append(f"只有 {_stats_early['emotionRate']*100:.0f}% 的句子带情绪（怒/急/慌/抖/咬牙/冷/僵…），"
                      f"解说要有情绪，不然读着平")
    if _stats_early["modifierRate"] < 0.75:
        issues.append(f"只有 {_stats_early['modifierRate']*100:.0f}% 的句子带修饰（时间/地点/状态/程度），其余是裸句，像简写")
    if _stats_early["paragraphChars"] < 110:
        issues.append(f"每段只有 {_stats_early['paragraphChars']} 字，要写到 120–200 字把一件事说完整")

    low, high = LIMITS.get(route, LIMITS[ROUTE_RECAP])
    long_limit = high + 6
    lengths = [len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", s)) for s in sentences]
    lengths = [n for n in lengths if n > 0]
    if lengths:
        over = sum(1 for n in lengths if n > long_limit)
        avg = sum(lengths) / len(lengths)
        if over / len(lengths) > 0.25:
            issues.append(f"句长超标：{over}/{len(lengths)} 句超过 {long_limit} 字（平均 {avg:.1f}）")
        elif avg > high + 6:
            issues.append(f"平均句长 {avg:.1f} 字，超过 {route} 上限 {high} 字")

    if SPEECH_PATTERN.search(body):
        issues.append("出现台词转述（「他说/她问/婆婆喊…」）")
    if re.search(r"原话是|原话为|只回[一两三四五六七八九十几]{0,3}[个句字]|当场就问|当面就问|开口就", body):
        issues.append("台词直引（出现「原话是/只回四个字」这类念台词写法）")
    if REPORTED_Q.search(body) and REPORTED_A.search(body):
        issues.append("把对话改写成了转述（有问句 + 答句）")
    if sentences:
        speech_hits = len(re.findall(SPEECH_VERB, body))
        if speech_hits / len(sentences) >= 0.5:
            issues.append(f"{speech_hits} 处说话动词 / {len(sentences)} 句，通篇在复述对话")
    quotes = [q for q in QUOTE_PATTERN.findall(body) if len(q) >= 4]
    if len(quotes) >= 2:
        issues.append(f"引号台词 {len(quotes)} 处，像在读台词")
    elif len(quotes) == 1 and len(quotes[0]) >= 12:
        issues.append(f"整句台词被照抄（{quotes[0][:12]}…）")

    swap = multi_subject(body)
    if swap:
        issues.append(f"{len(swap)} 句里换了人（分镜表式写法），例：{swap[0][:18]}")
    shots = [s for s in sentences if _looks_like_shot_list(s)]
    if len(shots) >= 2:
        issues.append(f"{len(shots)} 句是名词短语罗列（无动作、像分镜卡）")

    stats = metrics(body)
    if stats["connectPer100"] < TARGET_CONNECT_PER_100:
        issues.append(f"连接词太少：{stats['connectPer100']}/百字（要求 ≥{TARGET_CONNECT_PER_100}）")
    if stats["concretePer100"] > 7.2:
        issues.append(f"物件堆砌：{stats['concretePer100']}/百字（样片是 2.9–3.7），"
                      f"动作和物件写太多、判断太少，要砍掉一半细节")
    if stats["concretePer100"] < TARGET_CONCRETE_PER_100:
        issues.append(f"具体信息太少：{stats['concretePer100']}/百字（要求 ≥{TARGET_CONCRETE_PER_100}）")
    if stats["subjectSwitchRate"] > MAX_SUBJECT_SWITCH_RATE:
        issues.append(f"主语切换太频繁：{stats['subjectSwitchRate']*100:.0f}%（要求 ≤{MAX_SUBJECT_SWITCH_RATE*100:.0f}%）")

    if stats["turnRate"] < TURN_RATE_MIN:
        issues.append(f"转折句只占 {stats['turnRate']*100:.0f}%（幻剪是 48%），"
                      f"每句都要有「却/还/也/才/当场/立刻」这类转折或结果")
    if stats["commaRate"] < 0.9:
        issues.append(f"只有 {stats['commaRate']*100:.0f}% 的句子有逗号（幻剪 100%），"
                      f"要写成「情境，转折」两段式，不许单句报事实")
    if stats["avgLength"] < MIN_SENTENCE_LEN:
        issues.append(f"平均句长 {stats['avgLength']} 字（幻剪 16.2），句子太碎，要写到 {MIN_SENTENCE_LEN}–{MAX_SENTENCE_LEN} 字")
    if stats["judgePer100"] < TARGET_JUDGE_PER_100:
        issues.append(f"判断/解释句太少：{stats['judgePer100']}/百字（要求 ≥{TARGET_JUDGE_PER_100}），"
                      f"要写出「因为/原来/其实/等于/说明/才发现」这类解释")
    if stats["baRate"] > MAX_BA_RATE:
        issues.append(f"把字句占 {stats['baRate']*100:.0f}%（要求 ≤{MAX_BA_RATE*100:.0f}%），"
                      f"全是「A把B怎么样」的动作清单")
    if stats["feelingPer100"] < 0.6:
        issues.append(f"心理/动机词太少：{stats['feelingPer100']}/百字（要求 ≥0.6），"
                      f"要写人物在想什么、怕什么、指望什么")

    head = sentences[0] if sentences else ""
    if head.startswith(BANNED_OPENERS):
        issues.append(f"开头是划走句：{head[:14]}")
    return issues


def rewrite_hint(issues: list[str]) -> str:
    if not issues:
        return ""
    lines = ["上一版被判定不合格，原因：" + "；".join(issues) + "。请重写，特别注意："]
    if any("台词" in item for item in issues):
        lines.append("- 把每一句台词都翻译成「画面 + 结果」：不写谁说了什么，只写看到什么、随后发生了什么。")
    if any("句长" in item for item in issues):
        lines.append("- 每句压到 8 字以内，一句一个动作，用短句推进。")
    if any("划走句" in item for item in issues):
        lines.append("- 第一句直接给冲突/反差/动作。")
    return "\n".join(lines)
