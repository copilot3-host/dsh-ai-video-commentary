"""面板「写作手法（结构）」与「文案风格（口吻）」的唯一真源。

职责分离：
- 写作手法只管「怎么组织剧情」（先讲什么、后讲什么、信息释放顺序），不掺入语气词。
- 文案风格只管「用什么语气和措辞说」（句式、称呼温度、情绪克制度），绝不改变剧情顺序、人物关系与事实。
- 「片头模式」（`openingMode`：关 / 高光原片开头 / 总结式开头）独立控制视频开场机制，与「写作手法」协同避免两次开头。

菜单取舍（按 DUAN-9 / DUAN-10 / DUAN-11 / DUAN-37）：
- 写作手法常驻菜单保留 4 套（`drama_viral` 升级版 + DUAN-37 对标抖音样本提炼的 3 套爆款结构母版）：
  `drama_viral`（短剧爆款解说（增强））、`highlight_flashback`（高光倒叙）、
  `anomaly_ladder`（阶梯推进）、`info_gap_roast`（吃瓜吐槽）；
  其余旧手法从可选入口移除，旧配置可读并显式回退至 `drama_viral`。
- DUAN-10 整理的候选新结构（顺叙追因、悬念揭底、人物抉择）仍沉淀在 `CANDIDATE_WRITING_STYLES`，
  默认不上架菜单，待用户明确选定后再开放。
- 文案风格保留原有 8 项，并按 DUAN-37 新增对标蓝胖子风格的「爆款说书（强钩子）」，共 9 项；
  旧口吻（如「第三人称剧情」「轻松口语化」等）均有明确回退映射，不破坏历史稿。
"""
from __future__ import annotations

DEFAULT_WRITING_STYLE = "drama_viral"
DEFAULT_COPY_STYLE = "简洁直接"

# ── 常驻上架的写作手法（UI 下拉唯一真源） ────────────────────────────────────
ACTIVE_WRITING_STYLES: dict[str, dict[str, str]] = {
    "drama_viral": {
        "id": "drama_viral",
        "name": "短剧爆款解说（增强）",
        "methodLabel": "剧情前置·白描递进",
        "fit": "通用短剧主力、强冲突与逆袭",
        "desc": (
            "在原有「剧情前置·白描递进」基础上升级：加入背景延迟投放（先给奇观/冲突再补苦情设定）、"
            "节奏强变速（次要冲突极速掠过、核心爆点放慢给细节）与张力卡点收尾（停在冲突爆发/出招/亮身份瞬间）。"
        ),
        "directive": (
            "先找出贯穿选集的核心矛盾。第一集开头用两到四句直切奇观、异变、强反差或最抓人的冲突现场，"
            "讲清主角想办什么、被谁拦住或遭遇了什么反常变化；首集尚未出招就留下一个具体疑问。别拿漫长前情哭穷或道具来历堵死开头。"
            "【背景延迟投放】家庭困境、隐忍动机、身世设定不要塞在开头平铺，等到观众产生“为什么/凭什么”的情绪缺口时，再用「原来……」「只因……」顺滑补出简短背景。"
            "可借后续证据点出风险（动机未经证实须用担心、怀疑或疑问，禁止虚构发现、罪名或计划），"
            "给观众留一个想验证的主线问题，别把结果提前讲完；概括计入第一集字数，短剧集可压成两句，不要把问题写成角色对白。"
            "【节奏强变速】按时间因果推进，但不平均摊字数：次要过场、铺垫回合和同类试探一两句极速掠过；"
            "核心反转、受辱转折、情感觉醒或强势反击放慢节奏，补足原片里最有冲击力的动作、微表情与原声切口。"
            "开头已讲过的情节直接往下接。把同一件事的几轮对答压成诉求、应对和后果，可用简洁概括词（如询问、表示、直言）一笔带过冗长对话。"
            "转折时点出谁因此改变了做法。换人或指代不明才重新点名，同一人连续行动可省主语或用代词，避免句句用姓名、身份起头。连读相邻句，删掉重复报人和重复描述。"
            "保留必要的因果与自然牵引词（如没想到、原来、只因、然而问题来了、说干就干）；跨集顺接前文不报集数、不复述上集、不重复铺设悬念。"
            "【张力卡点收尾】最后一集停在原片真实进展的张力最高点——冲突刚爆发、主角决定出手不再伪装、刚亮明身份或刚想到破局办法的瞬间，绝不平平交代流水尾声；未兑现或未揭晓的部分必须保留分寸。"
        ),
    },
    "highlight_flashback": {
        "id": "highlight_flashback",
        "name": "高光倒叙",
        "methodLabel": "高光倒叙",
        "fit": "打脸逆袭、隐藏大佬、踢馆对峙、强冲突",
        "desc": (
            "开头先放全片最抓人的高能片段（看似弱小、实则惊人），再倒叙交代前因，"
            "中间层层施压后反击，结尾再回扣开头那个高能瞬间。"
        ),
        "directive": (
            "【高光倒叙】"
            "① 开头两到三句先借后续证据抛出最强反差高光：弱势或低调表象与惊人手段/真实分量撞在一起，点出让对手脸色大变的瞬间，但不提前讲完胜负结果；"
            "② 随后用「原来……」极速交代隐忍或退让的动机（三四句讲清，绝不拖泥带水）；"
            "③ 进入「然而麻烦偏偏找上门」的阶梯施压段：前几轮次要试探、配角速败各用一两句极速掠过，把笔墨留给压倒性的羞辱、护短负伤或情感底线被触碰的那一刻，点明主角为何决定不再退让；"
            "④ 强势反击段放慢节奏，渲染关键动作细节、对手震惊反应与局面反转，给原声宣战/亮身份留足话筒；"
            "⑤ 结尾精准回扣片头那个最炸的反差画面或台词，停在气场拉满、身份呼之欲出的高张力瞬间（未完结则保留悬念，不编造后续结局）。"
        ),
    },
    "anomaly_ladder": {
        "id": "anomaly_ladder",
        "name": "阶梯推进",
        "methodLabel": "阶梯推进",
        "fit": "穿越年代、金手指经营、种田养家、连续升级",
        "desc": (
            "开局主角穿越或得到金手指直接入戏，再交代原来日子有多难；"
            "靠一个个小收获把日子过好、本事变大，结尾刚解决小问题又冒出更大的新难题。"
        ),
        "directive": (
            "【阶梯推进】"
            "① 开头一两句极短异变钩子直接入戏，点破改变主角命运的异常事件或发现，不先哭穷介绍家底；"
            "② 顺叙两三句坐实穿越/奇遇/新环境的第一眼反差；"
            "③ 【背景延迟投放】等人物面对新发现露出难以置信或渴望反应时，再用「只因……」顺滑补出困境背景与迫切需求，让观众带着情绪听前情；"
            "④ 进入核心小爽点循环：验证规则→动手试错→拿到第一波实打实的收获→家人或旁人震惊反应，节奏轻快紧凑，多用自然口语推进词（如说干就干、没想到、可紧接着）；"
            "⑤ 末尾在刚解决一个小问题时，立刻用「然而问题来了」抛出一级更大的新难题或价格/规则反差，停在主角刚灵机一动、找到新办法的悬念卡点处，保留追更钩子。"
        ),
    },
    "info_gap_roast": {
        "id": "info_gap_roast",
        "name": "吃瓜吐槽",
        "methodLabel": "吃瓜吐槽",
        "fit": "都市讽刺、误会喜剧、婆媳鉴渣、装穷试心",
        "desc": (
            "开头先让观众看到角色不知道的真相（上帝视角），再看对方自作聪明、戏精表演、露馅层层升级，"
            "结尾排比收紧，卡在翻脸摊牌的瞬间。"
        ),
        "directive": (
            "【吃瓜吐槽】"
            "① 开头一两句跳过平淡前情，直接从一处原片可见的关键细节（穿着、举止、物件或眼神）切入，点破某一方的自以为是或错位误判，让观众立刻站在上帝视角等看后续翻车；"
            "② 中段按「自我攻略→刻意表演→细节露馅」层层递进：用轻巧反差点破人物算盘与现实的反差，次要寒暄一笔带过，把戏精附体、强行圆场、心生疑窦的三级变化写活；"
            "③ 保持鲜活吃瓜说书感但不编造原片没有的台词或事实，关键内心戏吐槽和翻脸爆发点留给原声；"
            "④ 结尾用两三组简短排比或连环反差收紧情绪，停在误会彻底崩塌、翻脸摊牌或态度180度反转的最高张力瞬间，绝不平淡说教总结。"
        ),
    },
}

VIRAL_STYLE_IDS: tuple[str, ...] = tuple(ACTIVE_WRITING_STYLES.keys())

# 改名前的旧显示名（仅作输入兼容；配置里存的是 id，老项目不受影响）
PREVIOUS_WRITING_STYLE_NAMES: dict[str, str] = {
    "高光倒叙闭环": "highlight_flashback",
    "先高能后倒叙（打脸逆袭）": "highlight_flashback",
    "先高能后倒叙(打脸逆袭)": "highlight_flashback",
    "异变阶梯推进": "anomaly_ladder",
    "穿越发家致富": "anomaly_ladder",
    "奇遇升级": "anomaly_ladder",
    "开局奇遇·层层升级（穿越养成）": "anomaly_ladder",
    "开局奇遇·层层升级(穿越养成)": "anomaly_ladder",
    "信息差吐槽": "info_gap_roast",
    "上帝视角·吃瓜吐槽（都市误会）": "info_gap_roast",
    "上帝视角·吃瓜吐槽(都市误会)": "info_gap_roast",
}

# ── 候选新结构（DUAN-10 样稿沉淀：仅供用户选定后启用，默认不上架 UI 菜单） ────
CANDIDATE_WRITING_STYLES: dict[str, dict[str, str]] = {
    "chrono_cause": {
        "id": "chrono_cause",
        "name": "顺叙追因",
        "methodLabel": "顺叙追因",
        "fit": "年代、创业、现实、家庭成长",
        "desc": "从最早必要起因讲起，按时间顺序交代每一步怎么埋下后面的变化，收在最新已发生结果。",
        "directive": (
            "从导致本段变化的最早必要事件起笔，按故事发生顺序写。"
            "依次回答发生了什么、人物因此做了什么、带来什么变化。"
            "跨年或换地点用一句时间或地点提示；只知先后就用“随后”，不虚构因果；收在最后一个已发生的结果。"
        ),
    },
    "suspense_reveal": {
        "id": "suspense_reveal",
        "name": "悬念揭底",
        "methodLabel": "悬念揭底",
        "fit": "悬疑、探案、身世、家庭秘密",
        "desc": "只追一个具体疑问，按证据顺序逐步缩小范围，把定论留到最后揭晓。",
        "directive": (
            "从一处可验证的异常提出一个具体疑问。按观众能获得证据的顺序给线索，每条都缩小答案范围。"
            "把能定论的证据留到解释前，用它回答开头，再写答案带来的后果；若素材未揭晓，停在最新证据，明确仍未知。"
        ),
    },
    "choice_driven": {
        "id": "choice_driven",
        "name": "人物抉择",
        "methodLabel": "人物抉择",
        "fit": "婚姻、亲情、养老、伦理（适合 40+ 观众）",
        "desc": "按人物面临的关键取舍切段，写清他想保住什么、做了什么选择以及随之落地的代价或所得。",
        "directive": (
            "从人物面临的具体取舍起笔。用已有情节说明他想保住什么、选择会付出什么。"
            "先写他做了什么，再写谁受到影响；若有后续选择，指出行动变化；结尾留在代价或所得上。"
        ),
    },
}

# ── 已移除旧写作手法的显式回退映射（旧项目可读、不报错、不改历史稿） ──────────
LEGACY_WRITING_STYLE_NAMES: dict[str, str] = {
    "short": "短剧解说式",
    "movie": "影视解说式",
    "narrative": "叙事解说式",
    "creative": "创意解说式",
    "meme_narrative": "梗叙事解说式",
    "topic_introduction": "话题引入式",
    "role_perspective": "角色视角式",
    "time_line_disorder": "时间线打乱式",
    "shortdrama_v2": "短剧解说式v2",
    "shortdrama_v1": "短剧解说式v1",
    "movie_fast": "影视快剪式",
    "movie_deep": "影视深度式",
    "doc_nature": "纪录片旁白式",
    "knowledge": "科普讲解式",
    "suspense": "悬疑推理式",
    "emotion": "情感共鸣式",
    "humor": "幽默吐槽式",
    "commentary": "观点评论式",
    "story": "故事讲述式",
    "ad_short": "带货种草式",
    "speech": "旧口语写法",
    "serious": "旧严肃写法",
    "emotional": "旧情感写法",
    "analysis": "旧评论写法",
    "钩子-反转-留扣": "旧流程默认标签",
}

# ── 实用文案风格 / 口吻（9 项：保留 8 项 + DUAN-37 新增爆款说书强钩子） ──
ACTIVE_TONES: list[dict[str, str]] = [
    {
        "id": "viral_storyteller",
        "name": "爆款说书（强钩子）",
        "fit": "抖音短剧爆款主力、逆袭打脸、穿越年代、吃瓜反转",
        "desc": "对标蓝胖子等高收藏短剧解说：强反差点破潜台词，克制外化直观反应，高频口语转折推进，严禁编造剧情与油腻喊麦。",
        "directive": (
            "采用「爆款说书（强钩子）」口吻：像懂节奏的抖音说书人把剧情讲得抓人、爽快、零理解门槛。"
            "允许克制的反差对比、点破人物潜台词，并基于原片画面与台词合理外化人物的直观情绪与反应"
            "（如脸色大变、难以置信、瞳孔骤缩、咬牙接下、灵机一动、幡然醒悟、瞬间戏精附体、惊掉了下巴），但不得每句堆砌成语或浮夸形容词。"
            "善用自然口语牵引词串起节奏（如没想到、原来、只因、然而问题来了、说干就干、此话一出、紧接着），让上句抛出的疑问或期待立刻被下句接住；"
            "过渡对话允许用简洁意图词（询问、表示、直言、解释）一笔带过，为原声高光留白；"
            "句式短促利落、长短错落，关键反差处可适度收紧节奏。"
            "底线：严禁凭空编造原片不存在的剧情事实、数字、罪名或结局；严禁直播腔喊麦（如家人们、老铁、点击左下角、你猜怎么着）和无依据狗血脑补。"
        ),
        "avoid": "不编造未发生的剧情事实，不喊麦、不堆烂梗、不用空洞鸡汤总结。",
    },
    {
        "id": "simple",
        "name": "简洁直接",
        "fit": "通用、信息密集、日常主力",
        "desc": "一句讲清一个事实和动作，不铺情绪、不加点评，时间金额人物关系明确。",
        "directive": (
            "采用「简洁直接」口吻：先写主语和动作，再给结果；一句只承担一个主要事实，换人就点明身份或姓名；"
            "删去空泛评价、形容词堆叠、比喻、感叹号和重复解释；保留必要的时间、数额与人物关系，结尾落在具体动作或结果上。"
        ),
        "avoid": "不铺陈抒情，不替人物下道德结论。",
    },
    {
        "id": "humor",
        "name": "幽默诙谐",
        "fit": "喜剧、轻喜日常、荒诞反转",
        "desc": "从身份与行动反差里找轻巧笑点，笑点后立刻推进剧情，不拿苦难开玩笑。",
        "directive": (
            "采用「幽默诙谐」口吻：抓住人物身份、话术和实际动作之间的反差做轻巧调侃或生活化类比，句式轻快有反差感；"
            "每三四句至多一个笑点，笑点之后必须紧接剧情推进；不编造对白或弹幕词，不堆过时网络烂梗；"
            "笑点落在荒诞处境上，遇到重病、丧亲、伤害等严肃段落立即恢复平实表达，不嘲讽受害者。"
        ),
        "avoid": "不拿疾病、伤亡、家暴或弱者苦难开玩笑，不偏离原片事实。",
    },
    {
        "id": "warm_family",
        "name": "家常共情",
        "fit": "家庭、婆媳、婚姻、年代（40+ 主号首选）",
        "desc": "像给熟人讲家里的实在事，亲属称呼自然、用生活物件和细节带出情绪，不喊口号不逼站队。",
        "directive": (
            "采用「家常共情」口吻：像给身边熟人平实讲一件家里的实在事，语气温和接地气；"
            "人物关系明确后用自然亲属称呼（如公婆、儿媳、丈夫、娘家妈、闺女，不用“女主/男主”剧本腔），重名或同辈多人补清姓名；"
            "抓住原片里的生活物件与日常动作传达委屈、体面或惦记，用“又、还、可”串起前因后果；"
            "少用抽象大道理，不用直播腔（禁止家人们、老铁），不替人喊冤、不煽动站队。"
        ),
        "avoid": "不用第一/第二人称喊话，不虚构心理独白。",
    },
    {
        "id": "calm_documentary",
        "name": "冷静纪实",
        "fit": "悬疑、职场、现实复盘、财产纠纷",
        "desc": "像复盘实录一样交代准确人物、时间、地点与可核查经过，区分亲见与声称，不感叹不定性。",
        "directive": (
            "采用「冷静纪实」口吻：用准确的人名、关系、地点、数额与可见动作交代经过，句式克制稳重（14–22字为主）；"
            "明确区分原片中亲眼所见的事实、角色口头声称的说法和尚未证实的猜测；"
            "全程零感叹号、少主观形容词，不推测未交代的内心动机，不替人物定性或下法律/道德判决。"
        ),
        "avoid": "不包装成真实新闻播报，不编造未出现的时间数字。",
    },
    {
        "id": "tense_crisp",
        "name": "紧张利落",
        "fit": "强冲突、追赶、对峙、快节奏反转",
        "desc": "动作靠前、短句压紧节奏，三两短句后用完整句落清局势，不虚构险情。",
        "directive": (
            "采用「紧张利落」口吻：动词靠前、压缩铺垫，多用 6–14 字短句紧贴相邻动作，连续两三个短句后用一个完整句交代局势变化；"
            "可用原片支撑的时间推进词（如“刚进门、转头、紧接着、当场”）提速；"
            "转场必补主语避免分不清谁动的手，关键数字或物件单独落稳，不虚构不存在的危险、倒计时或连续感叹号。"
        ),
        "avoid": "不丢失人物主语和因果关系，不凭空制造危险。",
    },
    {
        "id": "gentle_restrained",
        "name": "温柔克制",
        "fit": "治愈、亲情、甜宠、重逢离别",
        "desc": "用朴素生活词写细微动作与回应，留出情绪余味，不煽情、不讲大道理。",
        "directive": (
            "采用「温柔克制」口吻：用朴素干净的日常词句写细微反应与相处细节，句尾留白有呼吸感；"
            "每段挑一个原片里真实出现的动作或物件承载情绪，避免尖锐词和过度拔高；"
            "删去煽情鸡汤、格言总结和无依据的心理独白。"
        ),
        "avoid": "不强行抒情，不凭空脑补内心戏。",
    },
    {
        "id": "punchy_decisive",
        "name": "爽快有力",
        "fit": "逆袭、翻盘、立规矩、职场反击",
        "desc": "用有力度的动词写清谁做了什么、局面怎样翻转，对照利落、落到具体得失，不辱骂不夸大。",
        "directive": (
            "采用「爽快有力」口吻：选用干脆有分量的动词写清人物反制动作和局面变化，已有前后反差处可用工整短句形成对照；"
            "把结果落到具体的输赢、归属或态度反转上，节奏干脆利落；"
            "禁止辱骂、脑补围观人群反应，也禁止把局部表态夸大成彻底翻盘。"
        ),
        "avoid": "没有胜负结果时不强行写打脸或庆祝。",
    },
    {
        "id": "classical_plain",
        "name": "古风白话",
        "fit": "宫廷、宅斗、古装权谋、武侠仙侠",
        "desc": "沿用原片称谓与礼数，用现代口语句法讲清人物关系，少文言虚词、不造诗。",
        "directive": (
            "采用「古风白话」口吻：沿用原片已有的身份称谓与礼数词汇，用顺畅自然的现代白话句法讲清脉络；"
            "生僻称谓首次出现时结合已知关系点明，之后保持统一简称；"
            "少用晦涩文言虚词，不造诗词，不凭空补充朝代制度或现代网络流行语。"
        ),
        "avoid": "现代剧场景不要硬套古称。",
    },
]

TONE_BY_NAME: dict[str, dict[str, str]] = {item["name"]: item for item in ACTIVE_TONES}
TONE_BY_ID: dict[str, dict[str, str]] = {item["id"]: item for item in ACTIVE_TONES}

# ── 旧文案风格的显式回退映射 ─────────────────────────────────────────────────
LEGACY_TONE_FALLBACK: dict[str, str] = {
    "第三人称剧情": "简洁直接",
    "轻松口语化": "家常共情",
    "感性抒情": "家常共情",
    "严肃叙事": "冷静纪实",
    "冷静理智": "冷静纪实",
    "夸张戏剧": "紧张利落",
    "故事化叙述": "简洁直接",
    "富有画面感": "简洁直接",
    "讽刺批判": "简洁直接",
    "悬疑神秘": "冷静纪实",
    "专业分析": "冷静纪实",
    "插件默认": "简洁直接",
    "默认": "简洁直接",
    # 旧英文 ID 兼容
    "speech": "家常共情",
    "simple": "简洁直接",
    "humor": "幽默诙谐",
    "tragedy": "紧张利落",
    "serious": "冷静纪实",
    "story": "简洁直接",
    "emotional": "家常共情",
    "rational": "冷静纪实",
    "criticism": "简洁直接",
    "mystery": "冷静纪实",
    "analysis": "冷静纪实",
    "visual": "简洁直接",
}

# ── 向后兼容导出 ─────────────────────────────────────────────────────────────
STYLES: dict[str, dict[str, str]] = {
    key: {"name": item["name"], "directive": item["directive"], "desc": item["desc"]}
    for key, item in ACTIVE_WRITING_STYLES.items()
}
DIRECTIVES: dict[str, str] = {key: item["directive"] for key, item in ACTIVE_WRITING_STYLES.items()}
NAMES: dict[str, str] = {key: item["name"] for key, item in ACTIVE_WRITING_STYLES.items()}


def resolve_writing_style(value: str | None, *, allow_candidates: bool = False) -> dict[str, str | bool]:
    """把任意写作手法 id/中文名/旧值解析为规范结构配置，并返回明确回退来源。"""
    raw = str(value or "").strip()
    if not raw:
        item = ACTIVE_WRITING_STYLES[DEFAULT_WRITING_STYLE]
        return {**item, "fallbackFrom": "", "isCandidate": False}

    # 匹配常驻项（id 或中英文括号变体）
    normalized_raw = raw.replace("(", "（").replace(")", "）")
    for key, item in ACTIVE_WRITING_STYLES.items():
        if raw == key or normalized_raw == item["name"] or raw == item["name"].replace("（", "(").replace("）", ")"):
            return {**item, "fallbackFrom": "", "isCandidate": False}
    old_name_id = PREVIOUS_WRITING_STYLE_NAMES.get(raw) or PREVIOUS_WRITING_STYLE_NAMES.get(normalized_raw)
    if old_name_id and old_name_id in ACTIVE_WRITING_STYLES:
        return {**ACTIVE_WRITING_STYLES[old_name_id], "fallbackFrom": "", "isCandidate": False}

    # 匹配候选结构（仅在显式允许候选时生效；否则按未上架项回退到默认并标明来源）
    for key, item in CANDIDATE_WRITING_STYLES.items():
        if raw == key or normalized_raw == item["name"]:
            if allow_candidates:
                return {**item, "fallbackFrom": "", "isCandidate": True}
            base = ACTIVE_WRITING_STYLES[DEFAULT_WRITING_STYLE]
            return {**base, "fallbackFrom": f"{item['name']}({key})[未上架候选]", "isCandidate": False}

    # 旧手法显式回退到默认增强档
    base = ACTIVE_WRITING_STYLES[DEFAULT_WRITING_STYLE]
    legacy_label = LEGACY_WRITING_STYLE_NAMES.get(raw)
    if not legacy_label:
        for k, v in LEGACY_WRITING_STYLE_NAMES.items():
            if raw == v:
                legacy_label = f"{v}({k})"
                break
    return {
        **base,
        "fallbackFrom": legacy_label or raw,
        "isCandidate": False,
    }


def is_viral_style(style_id: str | None) -> bool:
    """判断是否为 DUAN-37 上架的四套短剧爆款结构之一。"""
    return str(style_id or "").strip() in VIRAL_STYLE_IDS


def resolve_tone(value: str | None) -> dict[str, str]:
    """把任意文案风格（口吻）名称/旧名/英文 ID 解析为 9 项实用口吻之一，带明确回退来源。"""
    raw = str(value or "").strip()
    if not raw:
        return {**TONE_BY_NAME[DEFAULT_COPY_STYLE], "fallbackFrom": ""}
    if raw in TONE_BY_NAME:
        return {**TONE_BY_NAME[raw], "fallbackFrom": ""}
    if raw in TONE_BY_ID:
        return {**TONE_BY_ID[raw], "fallbackFrom": ""}
    mapped = LEGACY_TONE_FALLBACK.get(raw)
    if mapped and mapped in TONE_BY_NAME:
        return {**TONE_BY_NAME[mapped], "fallbackFrom": raw}
    return {**TONE_BY_NAME[DEFAULT_COPY_STYLE], "fallbackFrom": raw}


def build_structure_block(writing_style: str | None, *, allow_candidates: bool = False) -> tuple[str, dict]:
    """构造独立的结构指令段（只管剧情组织，不混入语气指令）。"""
    info = resolve_writing_style(writing_style, allow_candidates=allow_candidates)
    block = (
        f"【结构手法：{info['name']}（{info['methodLabel']}）——只管剧情组织顺序】\n"
        f"{info['directive']}"
    )
    return block, info


def build_tone_block(copy_style: str | None) -> tuple[str, dict]:
    """构造独立的语气口吻指令段（只管措辞与句式节奏，绝不改剧情顺序与事实）。"""
    info = resolve_tone(copy_style)
    block = (
        f"【语气口吻：{info['name']}——只管措辞与语气，绝不改变结构顺序、人物关系与原片事实】\n"
        f"{info['directive']}\n"
        f"边界要求：{info['avoid']} 必须保持客观第三人称叙事，不凭空加剧情，不丢人物关系。"
    )
    return block, info


RELATION_PRIORITY_RULE = (
    "【称谓原则：关系称谓优先（零人名负担）】\n"
    "默认优先使用直白好懂的关系或身份称谓（如女孩、妹妹、哥哥、父亲、母亲、婆婆、儿媳、丈夫、老头、大叔、相亲对象、对手），"
    "避免在旁白中反复抛出生僻全名或同音易混姓名；仅在区分核心势力/家族（如沈家、谢家）或标志性外号（如“无名”）时保留极简姓氏或外号。"
    "同一角色全篇保持称谓统一、不串名；素材未交代的关系或职业严禁编造。"
)


def directve_of(value: str) -> str:
    """兼容旧调用：接受 id 或中文名，返回解析后的结构指令。"""
    return str(resolve_writing_style(value)["directive"])


def name_of(value: str) -> str:
    """兼容旧调用：接受 id 或中文名，返回解析后的规范手法名。"""
    return str(resolve_writing_style(value)["name"])
