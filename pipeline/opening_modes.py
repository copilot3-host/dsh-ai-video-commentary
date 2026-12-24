# -*- coding: utf-8 -*-
"""片头模式统一真源（DUAN-40）：支持三种独立可辨识模式并兼容旧 hotOpening 配置。

三种模式：
  1. `off`                —— 关（不加额外片头，直接顺叙正文）
  2. `highlight_flashback`—— 高光原片开头（跨全部已选集多信号择优原声高光 + 1–2 句倒叙补前因 + 顺叙正文，不漏前情、不复播该段）
  3. `summary_hook`       —— 总结式开头（0 秒直接配音，第三人称短剧爽文 2–3 句开场留悬念 + 逐句精准画面绑定 + 无额外原声预告）

设计红线：
  - 绝不写死剧名、集号、秒点或角色名；全部从已选集真实字幕/画面/剧情拍点计算。
  - 缺一类信号（如无字幕、无画面描述、未抽帧、无模型复核）必须如实记录降级，严禁虚构画面或强插片头。
  - 保持旧项目 `hotOpening` / `videoBurstStart` 兼容，显式 `openingMode` 优先。
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

OPENING_MODE_OFF = "off"
OPENING_MODE_HIGHLIGHT = "highlight_flashback"
OPENING_MODE_SUMMARY = "summary_hook"

ALLOWED_OPENING_MODES = (OPENING_MODE_OFF, OPENING_MODE_HIGHLIGHT, OPENING_MODE_SUMMARY)

OPENING_MODE_LABELS = {
    OPENING_MODE_OFF: "关（不加额外片头）",
    OPENING_MODE_HIGHLIGHT: "高光原片开头（原声高光 + 倒叙补前因）",
    OPENING_MODE_SUMMARY: "总结式开头（第三人称爽文开场）",
}

_MODE_ALIASES = {
    "off": OPENING_MODE_OFF,
    "none": OPENING_MODE_OFF,
    "close": OPENING_MODE_OFF,
    "closed": OPENING_MODE_OFF,
    "false": OPENING_MODE_OFF,
    "0": OPENING_MODE_OFF,
    "关": OPENING_MODE_OFF,
    "highlight_flashback": OPENING_MODE_HIGHLIGHT,
    "highlight": OPENING_MODE_HIGHLIGHT,
    "original_highlight": OPENING_MODE_HIGHLIGHT,
    "original_opening": OPENING_MODE_HIGHLIGHT,
    "teaser_flashback": OPENING_MODE_HIGHLIGHT,
    "高光原片开头": OPENING_MODE_HIGHLIGHT,
    "高光原声开头": OPENING_MODE_HIGHLIGHT,
    "summary_hook": OPENING_MODE_SUMMARY,
    "summary": OPENING_MODE_SUMMARY,
    "summary_opening": OPENING_MODE_SUMMARY,
    "shuangwen_summary": OPENING_MODE_SUMMARY,
    "总结式开头": OPENING_MODE_SUMMARY,
}

_TRAD_PAIRS = (
    "兩兩說说這这來来點点備备個个為为還还麼么賣卖養养連连著着給给頭头沒没時时問问過过讓让誰谁開开門门電电話话錢钱買买聽听對对樣样覺觉體体從从親亲總总會会經经長长媽妈兒儿裡里妳你進进歡欢車车房房學学無无應应該该當当關关實实業业處处動动結结終终遊游條条載载選选換换氣气檢检測测獎奖勵励鄰邻變变鋁铝溝沟歐欧網网綁绑攤摊風风曬晒級级怪怪區区"
    "鎖锁亂乱別别張张糧粮資资鐵铁驢驴傳传達达標标記记認认識识觸触發发現现獲获擴扩裝装離离啟启滿满萬万億亿強强壞坏壓压聲声響响驚惊嚇吓罵骂搶抢護护衛卫險险難难雜杂錯错銀银銅铜鋼钢鏡镜針针鐘钟鍵键鎮镇間间閃闪閉闭鬧闹闖闯飛飞飲饮飯饭館馆飽饱餓饿餅饼馬马騎骑騙骗驅驱驗验魚鱼鳥鸟雞鸡鴨鸭龍龙黨党齊齐齒齿"
    "萬万與与專专叢丛東东絲丝丟丢嚴严喪丧豐丰臨临麗丽舉举義义烏乌樂乐喬乔習习鄉乡書书爭争虧亏雲云亞亚產产畝亩僅仅儀仪們们價价眾众優优夥伙傘伞偉伟傷伤倫伦偽伪餘余傭佣併并俠侠侶侣偵侦側侧僑侨傾倾傑杰備备債债億亿儘尽儲储兌兑黨党蘭兰興兴茲兹獸兽冊册寫写軍军農农沖冲決决況况凍冻淨净淒凄準准涼凉減减湊凑幾几鳳凤憑凭凱凯擊击劃划劉刘則则剛刚創创刪删判判別别劇剧劑剂勁劲勞劳勢势勳勋勸劝匯汇匱匮醫医協协單单衛卫卻却廠厂廳厅歷历厲厉厭厌廁厕廂厢廈厦廚厨參参雙双敘叙疊叠葉叶號号嘆叹後后嚇吓嗎吗啟启嗆呛嗚呜員员喚唤囉啰團团園园圍围國国圖图圓圆場场壞坏堅坚壇坛壩坝墜坠增增壓压壘垒聲声壺壶處处復复夠够夢梦夾夹奪夺奮奋妝妆婦妇媽妈娛娱婁娄嬌娇嫁嫁嫂嫂嫌嫌嫩嫩嬰婴嬸婶學学寧宁審审寬宽寶宝寵宠將将專专尋寻導导爾尔塵尘嘗尝屍尸層层屬属歲岁崗岗島岛嶺岭嶽岳峽峡峰峰幣币帥师師师帳帐帶带幫帮幹干廣广廟庙廢废開开異异棄弃張张強强彈弹彎弯歸归錄录從从復复徵征徹彻憶忆態态總总惡恶惱恼懸悬懼惧慘惨懲惩懶懒懷怀戰战戲戏擴扩掃扫揚扬擾扰護护報报擔担擬拟攏拢揀拣擁拥攔拦擰拧撥拨擇择摯挚擠挤揮挥掙挣損损搖摇搶抢攜携攝摄擺摆攤摊撐撑撤撤撫抚播播撲扑擊击擋挡操操擔担據据擦擦擱搁擲掷敵敌救救敗败斂敛數数斷断無无舊旧時时曉晓暫暂暢畅曆历書书會会術术機机殺杀雜杂權权條条來来傑杰極极構构槍枪櫃柜標标棟栋欄栏樹树棲栖樣样檔档橋桥樁桩條条夢梦檢检棄弃樓楼橫横歡欢歐欧嘆叹歲岁歷历歸归殘残殺杀殼壳毀毁氣气匯汇漢汉汙污決决溝沟澤泽況况淚泪瀉泻潑泼潔洁灑洒洩泄淺浅漿浆澆浇濁浊測测濟济渾浑濃浓湧涌濤涛潤润漲涨澀涩淵渊漸渐漁渔滲渗溫温灣湾濕湿潰溃濺溅滾滚滯滞滿满濾滤濫滥濱滨灘滩瀉泻瀾灌灑洒靈灵災灾燦灿煉炼爛烂煩烦燒烧燙烫熱热煥焕熄熄燈灯營营燭烛爍烁爐炉爭争愛爱爺爷牆墙牘牍牽牵犧牲獨独狹狭獅狮獄狱獵猎猛猛豬猪貓猫獻献猶犹獲获獸兽環环現现瑪玛瑣琐瑤瑶璃璃瓊琼產产電电畫画暢畅異异當当疊叠療疗瘋疯癡痴癢痒皺皱盞盏鹽盐監监蓋盖盜盗盤盘盡尽眾众睜睁瞞瞒矚瞩礦矿碼码磚砖礎础碩硕確确礙碍碎碎碼码磨磨礦矿禮礼祖祖禪禅禍祸禦御種种積积稱称稅税穩稳穫获窮穷竊窃窗窗窩窝窺窥竄窜竅窍競竞筆笔籠笼築筑篩筛籌筹簽签簡简節节範范築筑籃篮籍籍類类糧粮糾纠紀纪約约紅红納纳純纯紗纱紙纸級级紛纷紡纺索索緊紧紮扎細细紳绅紹终組组結结絕绝絞绞絡络給给統统絲丝綁绑經经綜综綠绿維维綱纲網网綴缀綻绽綿绵緊紧緒线緝缉緞缎締缔緣缘編编緩缓緯纬練练緻致縛缚縣县縫缝縮缩縱纵總总績绩繁繁織织繞绕繪绘繳缴繼继罐罐羅罗罰罚罷罢罵骂羨羡義义習习翹翘翻翻聯联聰聪聲声職职聽听聾聋肅肃腸肠脹胀脅胁膽胆勝胜脈脉臟脏腦脑脫脱腳脚騰腾膠胶膩腻臉脸臘腊臨临臺台與与興兴舉举舊旧艦舰艙舱艷艳藝艺節节蘆芦蒼苍蘇苏蘋苹範范莖茎荒荒榮荣藥药莊庄萊莱蓮莲獲获瑩莹營营蕭萧薩萨葉叶著著蔥葱蓋盖蔬蔬蔭荫蕩荡薦荐薪薪藍蓝藏藏藤藤藥药蘇苏蘊蕴蘭兰虜虏處处虛虚號号虧亏蟲虫蝕蚀螞蚂蟻蚁蠅蝇衝冲衛卫補补裝装裡里製制複复褲裤襯衬襲袭覆覆見见規规覓觅視视覽览覺觉觀观觸触計计訂订認认討讨讓让訓训議议訊讯記记講讲許许論论訟讼設设訪访訣诀證证評评識识詐诈訴诉診诊詞词譯译試试詩诗誠诚話话誕诞詢询該该詳详誇夸誌志誓誓誘诱語语誤误說说誦诵誰谁課课調调諒谅談谈請请諾诺謀谋謂谓謊谎謎谜謝谢謠谣謙谦謹谨證证識识譜谱警警譯译議议護护譽誉讀读變变讓让讚赞豈岂豎竖豐丰豬猪貓猫貞贞負负財财貢贡貧贫貨货販贩貪贪貫贯責责貴贵貶贬買买貸贷費费貼贴賀贺貿贸賂贿資资賊贼賑赈賓宾賜赐賞赏賠赔賢贤賣卖賦赋質质賬账賭赌賴赖賺赚賽赛贊赞贈赠贏赢趕赶趙赵趨趋跡迹踐践躍跃軀躯車车軌轨軒轩轉转輪轮軟软轟轰輕轻載载較较輔辅輛辆輩辈輝辉輯辑輸输輻辐辦办辨辨辯辩農农邊边遼辽達达遷迁過过邁迈迎迎運运近近返返還还這这進进遠远違违連连遲迟追追退退送送適适逃逃選选遜逊遞递途途通通逛逛逝逝速速造造逢逢週周進进逸逸逼逼遁遁遂遂遇遇遊游運运遍遍過过道道達达違违遙遥遞递遠远遣遣適适遭遭遮遮遲迟遷迁選选遺遗還还邀邀邊边鄰邻郵邮鄉乡鄭郑鄧邓酌酌配配酒酒醋醋醉醉醒醒醜丑醫医醬酱釀酿釋释針针釣钓釘钉鈔钞鐘钟鈉钠鋼钢欽钦鈞钧鈴铃鐵铁鉛铅鉤钩銀银銅铜銘铭銜衔銷销鋁铝鋒锋銳锐錯错錨锚錫锡錄录錐锥錦锦錘锤錠锭鍵键鋸锯錢钱鍋锅鍍镀鍛锻鎖锁鎮镇鏡镜鑄铸鑑鉴礦矿長长門门閃闪閉闭問问闖闯閒闲間间悶闷閘闸鬧闹閣阁閥阀閱阅闡阐闊阔關关闢辟隊队階阶阻阻附附降降限限院院陣阵除除陪陪陰阴陳陈陸陆陽阳隆隆隔隔際际障障隨随險险隱隐隸隶隻只雄雄雅雅集集雇雇雌雌雙双雜杂雞鸡離离難难雲云電电霧雾露露霸霸靈灵靜静韋韦韓韩韻韵響响頁页頂顶頃顷項项順顺須须頑顽顧顾頓顿頒颁頌颂預预領领頗颇頸颈頻频顆颗題题額额顏颜願愿顛颠類类顯显風风飄飘飆飙飛飞飢饥飯饭飲饮飾饰飽饱飼饲餌饵饒饶餃饺餅饼養养餐餐餓饿餘余館馆馬马驅驱駁驳駐驻駝驼駕驾罵骂驕骄驗验驚惊驛驿驟骤驢驴體体髮发鬆松鬍胡鬥斗鬧闹鬱郁魅魅魔魔魚鱼魯鲁鮮鲜鯉鲤鯨鲸鱷鳄鳥鸟雞鸡鳴鸣鴨鸭鴻鸿鵝鹅鷹鹰鹼碱鹽盐麥麦麵面黃黄默默點点黨党齊齐齒齿齡龄龍龙龜龟"
)
_TRAD_TO_SIMP = str.maketrans(
    {(_TRAD_PAIRS[i]): _TRAD_PAIRS[i + 1] for i in range(0, len(_TRAD_PAIRS) - 1, 2) if _TRAD_PAIRS[i] != _TRAD_PAIRS[i + 1]}
)


def to_simplified_zh(text: str) -> str:
    """将常见繁体中文统一转为简体，用于跨转写/字幕/解说的语义重合与去重比对。"""
    return str(text or "").translate(_TRAD_TO_SIMP)

_FILLER_ONLY_RE = re.compile(r"^[喂嗯啊哦哈呃哎嘿好的行吧是的嘛呢呀哦啦了咿咦噢哼，,。\.！？!\?\s]+$")
_RULE_BROADCAST_RE = re.compile(
    r"(?:欢迎来到|接下来介绍.{0,4}规则|第一条|第二条|第三条|第四条|最后一条规则|游戏正式开始|规则如下|系统提示|新手教程)"
)
_PURE_SHOUT_RE = re.compile(
    r"^(?:快跑|救命|上啊|杀啊|冲啊|住手|别跑|站住|滚|啊+|哇+|呀+|快走|小心|不好了|三二一|321)+$"
)
# ── 通用语言/结构线索（只描述话语功能与互动结构，不含题材词、道具名或角色名）──
_GENERIC_CONTRAST_CUES = (
    "却", "反而", "偏偏", "明明", "竟然", "居然", "竟", "原来", "其实", "结果", "没想到",
    "反倒", "不但", "不仅", "甚至", "难道", "凭什么", "为什么", "怎么", "哪有", "不可能",
    "不是吧", "怎么回事", "怎么会",
)
_GENERIC_REACTION_CUES = (
    "天哪", "哎呀", "哎哟", "哇", "我去", "不是", "别", "住手", "滚", "快", "求求",
    "饶命", "救命", "凭什么", "还敢", "怎么可能", "怎么能", "疯", "离谱", "搞笑",
)
_GENERIC_OUTCOME_CUES = (
    "变成", "成了", "发现", "结果", "竟然", "居然", "没想到", "成功", "失败",
    "拿到", "获得", "失去", "揭开", "真相", "秘密", "暴露", "穿帮", "原来",
)
_VISUAL_ACTION_CUES = (
    "亮起", "发光", "闪", "弹窗", "特效", "表情", "吐槽", "嫌弃", "翻白眼", "愣住", "震惊",
    "瞪大", "瞪眼", "皱眉", "冷笑", "大笑", "惊呆", "不可思议", "反差", "对峙", "冲突",
    "转身", "举起", "推开", "拍桌", "指着", "递", "接过", "打开", "关", "跑",
    "追", "抓", "抱", "拉扯", "倒地", "变", "消失", "出现", "切换", "特写", "哭", "笑", "怒",
)
_INTERROGATIVE_RE = re.compile(r"(?:怎么|为什么|为啥|难道|什么|哪|谁|是不是|能不能|要不要|行不行|有没有|敢不敢|凭什么)")
_UNFINISHED_TAIL_RE = re.compile(r"[，,：:、；;]$|(?:但是|可是|而且|因为|所以|如果|虽然|并且|或者|但是他|但她)$")
_VAGUE_ONLY_RE = re.compile(r"^(?:这个|那个|这东西|那东西|他|她|它|这里|那里)")


def _norm_zh(text: str) -> str:
    return str(text or "").translate(_TRAD_TO_SIMP)


def _clean_chars(text: str) -> str:
    return "".join(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]", _norm_zh(text)))


def _bigrams(text: str) -> set[str]:
    clean = _clean_chars(text)
    if len(clean) < 2:
        return {clean} if clean else set()
    return {clean[i:i + 2] for i in range(len(clean) - 1)}


def _lcs_len(a: str, b: str) -> int:
    if not a or not b:
        return 0
    best = 0
    prev = [0] * (len(b) + 1)
    for ch_a in a:
        curr = [0] * (len(b) + 1)
        for j, ch_b in enumerate(b, 1):
            if ch_a == ch_b:
                v = prev[j - 1] + 1
                curr[j] = v
                if v > best:
                    best = v
        prev = curr
    return best


# ── 通用时长/画外音/互动判断辅助（不含任何剧目词、人名或秒点）──
_SHOT_STOP_BIGRAMS = {
    "画面", "台词", "一个", "这个", "那个", "什么", "怎么", "我们", "你们", "他们", "她们",
    "自己", "可以", "没有", "已经", "还是", "就是", "不是", "一下", "里面", "时候", "开始",
    "然后", "接着", "正在", "一边", "起来", "出来", "过来", "下来", "上去", "地方", "东西",
    "知道", "看到", "看着", "这里", "那里", "现在", "今天", "突然", "之后", "之前", "的话",
    "一样", "只是", "还有", "可是", "但是", "所以", "因为", "如果", "虽然", "而且", "并且",
    "或者", "于是", "结果", "不过", "其实", "原来", "当时", "此时", "这时",
}
_NARRATION_TEXT_RE = re.compile(
    r"(?:群聊|群里|微信群|微信|私聊|私信|聊天记录|聊天框|群友|发来|发消息|回消息|评论区|弹幕|"
    r"朋友圈|屏幕上|手机屏幕|手机里|二手平台|链接|帖子|楼主|旁白|画外音|独白)"
)
_NARRATION_VISUAL_RE = re.compile(
    r"(?:手机屏幕|屏幕特写|聊天记录|聊天界面|对话框|消息界面|群聊|私信|字幕卡|纯文字|无人出镜|只有背影|画外音|旁白|监控画面)"
)
_LIVE_VISUAL_RE = re.compile(
    r"(?:开口|张嘴|说话|问道|喊道|回答|对话|对.{0,6}说|正面近景|瞪眼|皱眉|冷笑|大笑|表情|神情|指向|指着|拦住|拉扯|抬手)"
)
_GENERIC_ACTION_CUES = (
    "发现", "看见", "撞见", "摸", "推", "拉", "抱", "抓", "指着", "递", "接过", "打开", "关",
    "转身", "低头", "抬头", "躲", "缩", "塞", "愣", "笑", "哭", "沉默", "一言不发", "点头",
    "摇头", "跪下", "站起", "坐下", "跑", "追", "打", "骂", "喊", "叫", "问", "答", "拦住",
    "照", "挡", "穿", "亮", "响", "碎", "裂", "变", "闪", "贴", "撕", "藏", "敲",
)
_GENERIC_RESULT_CUES = (
    "发烫", "发红", "发白", "发抖", "冒汗", "亮起", "响起", "僵住", "僵在", "倒地", "摔倒",
    "流血", "红了", "白了", "亮了", "响了", "停了", "黑了", "碎了", "裂了",
)
_ADDRESS_START_RE = re.compile(
    r"^(?!(?:结果|所以|但是|然后|于是|因为|不过|只是|还有|其实|原来|总之|突然|这时|此时|随后|接着|可|但|而|却|"
    r"我|你|他|她|它|咱|这|那|今|昨|明|一|不|没|要|去|来|在|有|是|把|被|让|给|就|才|又|也|还|正|将|已|曾))"
    r"[\u4e00-\u9fa5]{1,3}(?:[，,！!、\s])"
)
_SHORT_REACTION_RE = re.compile(
    r"^(?:知道了?|明白|好的?|行|不要|别(?:动|跑|吃|过来|过去|碰|管|说|喊|叫|走)|住手|放开|走吧|等等|吃我|什么|"
    r"真的假的|怎么会|怎么可能|不照了?|饶命|救命|求求|不是|不可能|疯了吧|凭什么)"
)
_VOCATIVE_SUFFIX_RE = re.compile(r"(?:哥|姐|嫂|叔|姨|爷|奶|总|官|长|师|生|太|儿|子|妹|弟|娘|爸|妈|宝|贝)$")
_VOCATIVE_WORDS = {"老师", "医生", "主人", "先生", "女士", "同学", "朋友", "警官", "老板", "师父", "兄弟", "姐妹", "大家"}
_COMPLIANCE_REPLY_RE = re.compile(r"(?:知道了?|明白了?|好的?|行吧?|是是是|照办|不敢了?|不会了?|不[干去说照做喝吃碰]了?|马上改|我改)")
_DIRECTIVE_RE = re.compile(r"(?:不准|不许|不要|别再|必须|给我|赶紧|马上|立刻|老实|听着)")
_AUDIO_DB_CACHE: dict[str, list[float]] = {}


def _content_bigrams(text: str) -> set[str]:
    """内容 2-gram：剔除纯数字时段与高频功能词，用于证据/文本贴合度。"""
    clean = _clean_chars(text)
    out: set[str] = set()
    for i in range(len(clean) - 1):
        bg = clean[i:i + 2]
        if any(ch.isdigit() for ch in bg) or bg in _SHOT_STOP_BIGRAMS:
            continue
        out.add(bg)
    return out


def _is_short_reaction(text: str) -> bool:
    clean = _clean_chars(text)
    t = str(text or "").strip()
    if not clean or len(clean) > 10:
        return False
    if _SHORT_REACTION_RE.match(_norm_zh(t)):
        if len(clean) <= 7 or re.search(r"[？?！!…]", t):
            return True
    if len(clean) <= 8 and re.search(r"[？?！!…]", t):
        return True
    return False


def _load_audio_db(video_path: str, ffmpeg_bin: str = "", step: float = 0.05) -> list[float] | None:
    """一次解码整集 16k 单声道，返回 50ms RMS dB 列表；失败/无 ffmpeg 时静默返回 None。"""
    if not video_path or not ffmpeg_bin or not Path(video_path).is_file():
        return None
    key = str(video_path)
    if key in _AUDIO_DB_CACHE:
        return _AUDIO_DB_CACHE[key]
    try:
        import numpy as np  # noqa: PLC0415
        cmd = [
            str(ffmpeg_bin), "-v", "error", "-i", str(video_path),
            "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
        ]
        creationflags = 0x08000000 if os.name == "nt" else 0
        proc = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=creationflags)
        if proc.returncode != 0 or len(proc.stdout) < 3200:
            _AUDIO_DB_CACHE[key] = []
            return None
        pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        hop = max(160, int(round(16000 * step)))
        n = len(pcm) // hop
        if n < 4:
            return None
        arr = pcm[: n * hop].reshape(n, hop)
        rms = np.sqrt(np.mean(arr * arr, axis=1))
        dbs = (20.0 * np.log10(np.maximum(rms, 1e-6))).astype(float).tolist()
        _AUDIO_DB_CACHE[key] = dbs
        return dbs
    except Exception:  # noqa: BLE001
        return None


def _refine_segments_with_audio(segs: list[dict], db: list[float] | None, ep_dur: float, step: float = 0.05) -> tuple[list[dict], list[str]]:
    """用真实音频能量校正 ASR 片段边界：长段掐掉前导静音；过短拥挤段按语速预算贴近下一句重锚。

    仅做通用时间修正，不改文字；无音频或证据不足时保持原样。
    """
    if not segs or not db or len(db) < 8:
        return segs, []
    notes: list[str] = []
    out: list[dict] = []
    n = len(segs)
    total_db = len(db)

    def _slice(a: float, b: float) -> tuple[int, list[float]]:
        i0 = max(0, min(total_db - 1, int(round(max(0.0, a) / step))))
        i1 = max(i0 + 1, min(total_db, int(round(max(0.0, b) / step))))
        return i0, db[i0:i1]

    for i, seg in enumerate(segs):
        start = float(seg.get("start") or 0.0)
        end = float(seg.get("end") or 0.0)
        txt = str(seg.get("text") or "").strip()
        clean_len = len(_clean_chars(txt))
        est = max(0.55, clean_len / 4.6 + 0.25)
        dur = max(0.05, end - start)
        ns, ne = start, end
        prev_end = float(segs[i - 1].get("end") or 0.0) if i > 0 else 0.0
        next_start = float(segs[i + 1].get("start") or ep_dur) if i + 1 < n else float(ep_dur or end + 5.0)
        gap_next = next_start - end

        # A) 长文本被压进过短时段且后方空很大：多半起止整体漂移；按保守语速预算贴近下一句结尾重锚
        if i + 1 < n and clean_len >= 10 and dur > 0 and (est / dur) > 1.32 and gap_next > 2.2:
            slow_budget = min(10.0, clean_len / 3.4 + 0.5)
            cand_end = max(end, min(ep_dur if ep_dur > 0 else next_start, next_start - 0.30))
            cand_start = max(start, prev_end + 0.05, cand_end - slow_budget)
            if cand_end - cand_start >= 1.2 and cand_start >= start - 0.05:
                ns, ne = cand_start, cand_end
                notes.append(f"ep?@{start:.2f}-{end:.2f} 语速预算重锚→{ns:.2f}-{ne:.2f}")
        else:
            # B) 长段前导静音：在最后 (est+0.7)s 范围内找第一段 >=0.25s 的持续人声作为真正起音
            if dur > est + 0.85:
                look_lo = max(0.0, end - max(est + 0.75, 1.15))
                look_hi = min(ep_dur if ep_dur > 0 else end + 0.4, end + 0.35)
                i0, arr = _slice(look_lo, look_hi)
                if len(arr) >= 6:
                    peak = max(arr)
                    floor = sorted(arr)[max(0, len(arr) // 5)]
                    thr = max(floor + 5.0, peak - 10.5)
                    run = 0
                    onset_idx = None
                    for j, v in enumerate(arr):
                        if v > thr:
                            run += 1
                            if run >= 5 and onset_idx is None:
                                onset_idx = j - run + 1
                        else:
                            run = 0
                    if onset_idx is not None:
                        onset = (i0 + onset_idx) * step
                        if onset > start + 0.45 and (end - onset) >= max(0.28, min(0.6, est * 0.45)):
                            ns = onset - 0.10
            # 长段尾部明显静音：保留到最后一个活跃点后 0.15s
            if dur > est + 1.2 and dur > 1.8:
                i0, arr = _slice(ns, min(ep_dur if ep_dur > 0 else end + 0.2, end + 0.25))
                if len(arr) >= 6:
                    peak = max(arr)
                    floor = sorted(arr)[max(0, len(arr) // 5)]
                    thr = max(floor + 4.0, peak - 13.0)
                    last_on = None
                    for j, v in enumerate(arr):
                        if v > thr:
                            last_on = j
                    if last_on is not None:
                        speech_end = (i0 + last_on) * step
                        if end - speech_end > 0.65:
                            ne = min(end, speech_end + 0.16)

        # 不越过相邻片段（前一段已修正的结尾）
        if out:
            ns = max(ns, float(out[-1]["end"] or 0.0))
        if ep_dur > 0:
            ns = min(ns, max(0.0, ep_dur - 0.3))
            ne = min(ne, ep_dur)
        ne = max(ne, ns + 0.25)
        out.append({**seg, "start": round(max(0.0, ns), 3), "end": round(ne, 3)})
    return out, notes


def _has_vocative_start(text: str) -> bool:
    m = re.match(r"^([\u4e00-\u9fa5]{1,4})(?:[，,！!、\s])", str(text or "").strip())
    if not m:
        return False
    tok = m.group(1)
    return bool(_VOCATIVE_SUFFIX_RE.search(tok)) or tok in _VOCATIVE_WORDS


def _assess_dialogue_credibility(text: str, turns: list[str], visual_evidence: list[str] | None = None, context_narration: bool = False) -> dict:
    """判断候选是否像可信的现场对白；群聊转述/第一人称画外音/无互动独白需降级，不能只按标点或某个词判。"""
    joined = _norm_zh(text)
    turn_list = [str(t or "").strip() for t in (turns or []) if str(t or "").strip()]
    visual = _norm_zh(" ".join(visual_evidence or []))
    mediation_hits = [w for w in ("群聊", "群里", "微信群", "微信", "私聊", "私信", "聊天记录", "聊天框", "群友",
                                  "发来", "发消息", "回消息", "评论区", "弹幕", "朋友圈", "屏幕上", "手机屏幕",
                                  "手机里", "二手平台", "链接", "帖子", "旁白", "画外音", "独白") if w in joined]
    narration_visual = bool(_NARRATION_VISUAL_RE.search(visual))
    live_visual = bool(_LIVE_VISUAL_RE.search(visual))
    has_second = bool(re.search(r"[你您]", joined))
    address_start = _has_vocative_start(joined) or any(_has_vocative_start(t) for t in turn_list)
    short_reaction = any(_is_short_reaction(t) for t in turn_list)
    first_person = len(re.findall(r"我", joined))
    dialogue_tone = bool(
        _INTERROGATIVE_RE.search(joined)
        or re.search(r"[！!？?]", str(text or ""))
        or any(w in joined for w in _GENERIC_CONTRAST_CUES)
        or any(w in joined for w in _GENERIC_REACTION_CUES)
    )
    monologue_like = (first_person >= 2 and not has_second and not address_start and not short_reaction
                      and not (dialogue_tone and len(turn_list) >= 2))
    narrator_like = (first_person >= 1 and not (has_second or address_start or short_reaction or live_visual))
    mediated = bool(mediation_hits) or narration_visual or (context_narration and not (has_second or address_start))
    ok = ((not mediated) and (not monologue_like) and (not narrator_like)
          and (has_second or address_start or short_reaction or live_visual or dialogue_tone))
    return {
        "ok": bool(ok),
        "mediated": bool(mediated),
        "narrationVisual": narration_visual,
        "liveVisual": live_visual,
        "hasSecondPerson": has_second,
        "addressStart": address_start,
        "shortReaction": short_reaction,
        "dialogueTone": dialogue_tone,
        "firstPersonCount": first_person,
        "monologueLike": bool(monologue_like),
        "narratorLike": bool(narrator_like),
        "reasons": [
            *(["含群聊/屏幕/平台等转述词"] if mediation_hits else []),
            *(["画面描述偏屏幕/旁白"] if narration_visual else []),
            *(["相邻上下文为群聊/转述叙述"] if (context_narration and not (has_second or address_start)) else []),
            *(["第一人称自述且无对话对象"] if monologue_like else []),
            *(["第一人称旁白/叙述且无现场互动"] if (narrator_like and not monologue_like) else []),
        ],
    }


def _calibrate_window_audio(db: list[float] | None, start: float, end: float, ep_dur: float, max_sec: float, step: float = 0.05, next_text_start: float = 0.0) -> tuple[float, float, dict]:
    """中选窗口再按真实音频收边：前导静音掐到起音前 0.1s，尾部顺延到自然停顿且不超 max_sec。"""
    info: dict = {"origStart": round(start, 3), "origEnd": round(end, 3)}
    if not db:
        return start, end, info
    total = len(db)
    def _db(t: float) -> float:
        idx = int(round(t / step))
        return db[max(0, min(total - 1, idx))]
    # 前导静音：窗口开头 1.2s 内若连续 >0.35s 低于峰值-10dB，则移到第一段持续人声前 0.1s
    seg_start = max(0, int(round(start / step)))
    seg_end = min(total, int(round(min(end, start + 1.4) / step)))
    arr = db[seg_start:seg_end] if seg_end > seg_start else []
    if len(arr) >= 8:
        peak = max(arr)
        thr = peak - 10.0
        run = 0
        onset = None
        for j, v in enumerate(arr):
            if v > thr:
                run += 1
                if run >= 3:
                    onset = seg_start + j - run + 1
                    break
            else:
                run = 0
        if onset is not None:
            onset_t = onset * step
            if onset_t > start + 0.35:
                start = max(0.0, onset_t - 0.10)
                info["trimmedStart"] = round(start, 3)
    # 尾部：若切出点附近仍有清晰人声则顺延到 200ms 停顿
    end_idx = int(round(end / step))
    end_idx = max(0, min(total - 1, end_idx))
    around = db[max(0, end_idx - 2):min(total, end_idx + 5)]
    if around and max(around) > -30.0:
        quiet_run = 0
        limit = min(total, int(round((start + max_sec) / step)))
        for idx in range(end_idx, limit):
            if db[idx] < -33.0:
                quiet_run += 1
                if quiet_run >= 4:
                    pause_t = (idx - quiet_run + 1) * step + 0.12
                    if pause_t > end + 0.06:
                        end = min(start + max_sec, round(pause_t, 3))
                        info["extendedEnd"] = round(end, 3)
                        info["reason"] = "切出点在人声中，顺延到真实停顿"
                    break
            else:
                quiet_run = 0
    # 反应/笑声尾音常被转写漏掉：若后面 2s 内没有下一句文本，可多留最多 1.4s 的情绪尾音（仍受 max_sec/集时长约束）
    if (not next_text_start or next_text_start >= end + 2.0) and end < start + max_sec - 0.3:
        tail_room = 1.4
        new_end = min(end + tail_room, start + max_sec, (ep_dur - 0.35) if ep_dur > 0 else end + tail_room)
        if new_end > end + 0.25:
            end = new_end
            info["reactionTailExtended"] = round(tail_room, 2)
    if ep_dur > 0:
        end = min(end, ep_dur)
    end = min(end, start + max_sec)
    end = max(end, start + 0.5)
    info["start"] = round(start, 3)
    info["end"] = round(end, 3)
    return start, end, info


def normalize_opening_mode(value: Any, *, default_hot_opening: bool = True) -> tuple[str, str]:
    """解析 openingMode，兼容旧项目 hotOpening / videoBurstStart。

    返回 (normalized_mode, source_field)。
    """
    if isinstance(value, dict):
        raw_mode = str(value.get("openingMode") or value.get("opening_mode") or "").strip().lower()
        if raw_mode and raw_mode in _MODE_ALIASES:
            return _MODE_ALIASES[raw_mode], "openingMode"
        if value.get("hotOpening") is not None:
            return (OPENING_MODE_HIGHLIGHT if bool(value.get("hotOpening")) else OPENING_MODE_OFF), "hotOpening"
        if value.get("videoBurstStart") is not None:
            return (OPENING_MODE_HIGHLIGHT if bool(value.get("videoBurstStart")) else OPENING_MODE_OFF), "videoBurstStart"
        return (OPENING_MODE_HIGHLIGHT if default_hot_opening else OPENING_MODE_OFF), "default"

    raw = str(value or "").strip().lower()
    if raw and raw in _MODE_ALIASES:
        return _MODE_ALIASES[raw], "openingMode"
    return (OPENING_MODE_HIGHLIGHT if default_hot_opening else OPENING_MODE_OFF), "default"


def resolve_opening_policy(config: dict | None) -> dict:
    """片头模式策略真源：处理全解说、固定时长、老项目和锁稿的优先级与提示。"""
    cfg = config if isinstance(config, dict) else {}
    requested, source_field = normalize_opening_mode(cfg, default_hot_opening=True)
    timeline_mode = str(cfg.get("timelineMode") or "normal").strip().lower()
    raw_narr = str(cfg.get("narrationMode") or "").strip().lower()
    if not raw_narr:
        legacy_n = str(cfg.get("narrateMode") or "").strip().lower()
        raw_narr = "insert" if legacy_n == "fragment" else ("full" if legacy_n == "full" else "insert")
    narration_mode = "full" if (timeline_mode == "source_locked" or raw_narr == "full") else "insert"
    locked_script = bool(str(cfg.get("lockedScript") or "").strip()) or str(cfg.get("sourceMode") or "").strip().lower() == "custom"

    effective = requested
    blocked_by = ""
    reason = ""

    if timeline_mode == "source_locked":
        effective = OPENING_MODE_OFF
        if requested != OPENING_MODE_OFF:
            blocked_by = "timelineMode=source_locked"
            reason = "固定时长（单素材）模式下片头自动按「关」处理，不改动用户已保存选项"
    elif requested == OPENING_MODE_HIGHLIGHT and narration_mode == "full":
        effective = OPENING_MODE_OFF
        blocked_by = "narrationMode=full"
        reason = "当前为全解说（0% 原声），无法插入高光原片原声片头；切回原片穿插后生效，或改选总结式开头"
    elif requested == OPENING_MODE_HIGHLIGHT:
        reason = "跨全部已选集多信号择优原声高光，播完接 1–2 句倒叙补前因，再顺叙正文"
    elif requested == OPENING_MODE_SUMMARY:
        reason = "0 秒直接配音，用第三人称短剧爽文 2–3 句总结开场并留悬念，无额外原声预告"
    else:
        reason = "已关闭额外片头，直接按所选写作手法与口吻顺叙正文"

    return {
        "requestedMode": requested,
        "effectiveMode": effective,
        "label": OPENING_MODE_LABELS.get(effective, effective),
        "requestedLabel": OPENING_MODE_LABELS.get(requested, requested),
        "sourceField": source_field,
        "allowOriginalTeaser": effective == OPENING_MODE_HIGHLIGHT,
        "allowSummaryOpening": effective == OPENING_MODE_SUMMARY,
        "hotOpeningCompat": requested == OPENING_MODE_HIGHLIGHT,
        "narrationMode": narration_mode,
        "timelineMode": timeline_mode,
        "lockedScript": locked_script,
        "blockedBy": blocked_by,
        "reason": reason,
        "signature": f"{requested}->{effective}",
    }


def _probe_window_frames(
    video_path: str,
    start: float,
    end: float,
    ffmpeg_bin: str = "",
) -> dict | None:
    """抽样窗口内 4 帧低分辨率灰度图，核验黑帧、平均亮度与画面动态反差。"""
    if not video_path or not ffmpeg_bin:
        return None
    src = Path(video_path)
    if not src.is_file():
        return None
    span = max(0.4, float(end) - float(start))
    w, h = 160, 90
    try:
        import numpy as np  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return None

    sample_n = 4
    vf = f"fps={sample_n}/{span:.3f},scale={w}:{h},format=gray"
    cmd = [
        str(ffmpeg_bin), "-v", "error",
        "-ss", f"{max(0.0, float(start)):.3f}",
        "-t", f"{span:.3f}",
        "-i", str(src),
        "-vf", vf,
        "-frames:v", str(sample_n),
        "-f", "rawvideo", "-",
    ]
    creationflags = 0x08000000 if Path("C:/").exists() else 0
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=25, creationflags=creationflags)
    except Exception:  # noqa: BLE001
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    frame_bytes = w * h
    count = len(proc.stdout) // frame_bytes
    if count < 1:
        return None
    arr = np.frombuffer(proc.stdout[: count * frame_bytes], dtype=np.uint8).reshape(count, h, w).astype(np.float32)
    means = [float(frame.mean()) for frame in arr]
    stds = [float(frame.std()) for frame in arr]
    dark_frames = sum(1 for m in means if m < 18.0)
    diffs = [float(np.abs(arr[i] - arr[i - 1]).mean()) for i in range(1, count)]
    mean_diff = sum(diffs) / len(diffs) if diffs else 0.0
    is_black = (means[0] < 15.0) or (sum(means) / len(means) < 18.0) or (dark_frames / len(means) > 0.45)
    return {
        "frames": count,
        "firstLuma": round(means[0], 1),
        "meanLuma": round(sum(means) / len(means), 1),
        "meanContrast": round(sum(stds) / len(stds), 1),
        "motionDiff": round(mean_diff, 1),
        "darkFrames": dark_frames,
        "isBlack": bool(is_black),
    }


def _index_visual_timeline(visual_timeline: Any) -> dict[str, list[tuple[float, float, str]]]:
    """兼容 04-timeline.json 多种结构，按素材名/集号索引 (start, end, desc)。"""
    out: dict[str, list[tuple[float, float, str]]] = {}
    if not visual_timeline:
        return out

    def add_item(key: str, s: float, e: float, txt: str) -> None:
        k = str(key or "").strip().lower()
        t = str(txt or "").strip()
        if not k or not t:
            return
        out.setdefault(k, []).append((float(s), float(e), t))

    if isinstance(visual_timeline, dict):
        items = visual_timeline.get("shots") or visual_timeline.get("timeline") or visual_timeline.get("items") or visual_timeline.get("episodes") or []
    elif isinstance(visual_timeline, list):
        items = visual_timeline
    else:
        items = []

    for row in items:
        if not isinstance(row, dict):
            continue
        if isinstance(row.get("shots"), list):
            ep_name = Path(str(row.get("name") or row.get("video") or row.get("path") or "")).name
            ep_key = str(row.get("episode") or "")
            for sh in row["shots"]:
                if not isinstance(sh, dict):
                    continue
                s = float(sh.get("start") or sh.get("t") or 0.0)
                e = float(sh.get("end") or (s + float(sh.get("duration") or 3.0)))
                desc = " ".join(
                    str(sh.get(k) or "").strip()
                    for k in ("visual", "desc", "description", "summary", "action", "caption", "text")
                    if str(sh.get(k) or "").strip()
                )
                if ep_name:
                    add_item(ep_name, s, e, desc)
                if ep_key:
                    add_item(f"ep:{ep_key}", s, e, desc)
            continue
        ep_name = Path(str(row.get("source") or row.get("name") or row.get("epName") or row.get("video") or row.get("path") or "")).name
        ep_num = row.get("episode")
        if row.get("localStart") is not None:
            s = float(row.get("localStart"))
            if row.get("localEnd") is not None:
                e = float(row.get("localEnd"))
            elif row.get("duration") is not None:
                e = s + float(row.get("duration"))
            elif row.get("start") is not None and row.get("end") is not None:
                e = s + max(0.5, float(row.get("end")) - float(row.get("start")))
            else:
                e = s + 3.0
        else:
            s_raw = row.get("start") if row.get("start") is not None else (row.get("t") or row.get("time") or 0.0)
            s = float(s_raw)
            e_raw = row.get("end")
            e = float(e_raw) if e_raw is not None else (s + float(row.get("duration") or 3.0))
        desc = " ".join(
            str(row.get(k) or "").strip()
            for k in ("picture", "visual", "desc", "description", "summary", "action", "caption", "scene")
            if str(row.get(k) or "").strip()
        )
        if not desc:
            raw_t = str(row.get("text") or "").strip()
            if raw_t.startswith("画面 "):
                desc = raw_t[3:].strip()
        if ep_name:
            add_item(ep_name, s, e, desc)
        if ep_num not in (None, ""):
            add_item(f"ep:{int(ep_num)}", s, e, desc)
    for k in out:
        out[k].sort(key=lambda x: x[0])
    return out


def _visual_for_window(
    visual_index: dict[str, list[tuple[float, float, str]]],
    ep_name: str,
    episode: int,
    start: float,
    end: float,
) -> list[str]:
    rows = visual_index.get(ep_name.lower()) or visual_index.get(f"ep:{episode}") or []
    hits = []
    for s, e, desc in rows:
        if e >= start - 1.0 and s <= end + 1.0:
            if desc not in hits:
                hits.append(desc[:120])
        if len(hits) >= 3:
            break
    return hits


def _transcript_segments_for(transcript: list[dict], path: str, name: str) -> list[dict]:
    name_l = Path(name or path).name.lower()
    raw = []
    for item in transcript or []:
        if not isinstance(item, dict):
            continue
        ip = str(item.get("path") or item.get("material") or "")
        iname = Path(str(item.get("name") or ip)).name.lower()
        if (path and ip == path) or (name_l and iname == name_l):
            if isinstance(item.get("segments"), list):
                raw = list(item["segments"])
                break
            if item.get("text") is not None and item.get("start") is not None:
                raw.append(item)
    cleaned = []
    for s in raw:
        if not isinstance(s, dict):
            continue
        txt = str(s.get("text") or "").strip()
        if not txt:
            continue
        try:
            a, b = float(s.get("start") or 0.0), float(s.get("end") or 0.0)
        except (TypeError, ValueError):
            continue
        if not (0.0 <= a < b and math.isfinite(b)) or (b - a) < 0.25:
            continue
        cleaned.append({"start": round(a, 3), "end": round(b, 3), "text": txt})
    cleaned.sort(key=lambda x: x["start"])
    return cleaned


def _parse_time_seconds(val: Any) -> float:
    """兼容浮点秒数与 SRT/MM:SS 时间码字符串（如 '00:00:20,720'）。"""
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(float(val)) else 0.0
    s = str(val).strip()
    if not s:
        return 0.0
    try:
        v = float(s)
        return v if math.isfinite(v) else 0.0
    except ValueError:
        pass
    m = re.match(r"^(?:(\d{1,2}):)?(\d{1,2}):(\d{1,2})(?:[,.](\d{1,3}))?$", s)
    if m:
        hh = int(m.group(1) or 0)
        mm = int(m.group(2) or 0)
        ss = int(m.group(3) or 0)
        ms = int((m.group(4) or "0").ljust(3, "0")[:3])
        return hh * 3600.0 + mm * 60.0 + ss + ms / 1000.0
    return 0.0


def _quantize(seconds: float, fps: int) -> float:
    f = max(1, int(fps or 25))
    return round(max(1, int(round(float(seconds) * f))) / float(f), 6)


def _snap_end_to_audio_pause(
    video_path: str,
    start: float,
    end: float,
    ep_dur: float,
    max_sec: float,
    ffmpeg_bin: str = "",
    max_end_cap: float = 0.0,
) -> tuple[float, dict | None]:
    """用真实音频能量（50ms RMS）核验切出点，防止 ASR 漏转写短句（如高音回嘴）被拦腰截断。"""
    if not video_path or not ffmpeg_bin or not Path(video_path).is_file():
        return end, None
    try:
        import numpy as np  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return end, None

    probe_lo = max(0.0, float(end) - 0.35)
    max_allow_end = min(float(ep_dur) if ep_dur > 0 else float(end) + 2.2, float(start) + float(max_sec) + 0.3, float(end) + 2.2)
    if max_end_cap and max_end_cap > 0:
        # 有下一句转写文本时不要把音频顺延吃进下一句却不带字幕/台词，避免“听见半句却无文本”
        max_allow_end = min(max_allow_end, float(max_end_cap) - 0.02)
    if max_allow_end <= probe_lo + 0.4:
        return end, None
    probe_span = max_allow_end - probe_lo
    cmd = [
        str(ffmpeg_bin), "-v", "error",
        "-ss", f"{probe_lo:.3f}", "-t", f"{probe_span:.3f}",
        "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
    ]
    creationflags = 0x08000000 if Path("C:/").exists() else 0
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=20, creationflags=creationflags)
    except Exception:  # noqa: BLE001
        return end, None
    if proc.returncode != 0 or len(proc.stdout) < 1600:
        return end, None
    pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    step = 800  # 50ms
    n_frames = len(pcm) // step
    if n_frames < 8:
        return end, None
    dbs = [
        float(20.0 * np.log10(max(float(np.sqrt(np.mean(pcm[i * step:(i + 1) * step] ** 2))), 1e-6)))
        for i in range(n_frames)
    ]
    end_idx = int(round((float(end) - probe_lo) / 0.05))
    end_idx = max(0, min(n_frames - 1, end_idx))
    # 判断切出点附近（-150ms..+250ms）是否仍有清晰人声（>-30 dBFS）
    around = dbs[max(0, end_idx - 3):min(n_frames, end_idx + 5)]
    if not around or max(around) <= -30.0:
        return end, {"extended": False, "origEnd": round(end, 3), "snappedEnd": round(end, 3), "reason": "切出点已落在静音/停顿处"}

    # 切出点正落在人声中（可能有漏转写短句）：顺延到第一个 >=200ms 的清晰停顿（<-33 dBFS）
    quiet_run = 0
    for idx in range(end_idx, n_frames):
        if dbs[idx] < -33.0:
            quiet_run += 1
            if quiet_run >= 4:
                pause_start_t = probe_lo + (idx - quiet_run + 1) * 0.05
                snapped = min(max_allow_end, round(pause_start_t + 0.12, 3))
                if snapped > end + 0.08:
                    return snapped, {
                        "extended": True,
                        "origEnd": round(end, 3),
                        "snappedEnd": snapped,
                        "delta": round(snapped - end, 3),
                        "reason": f"切出点附近仍有活跃人声，顺延 {snapped - end:.2f}s 至真实停顿完整收句",
                    }
                return end, {"extended": False, "origEnd": round(end, 3), "snappedEnd": round(end, 3), "reason": "已在完整停顿边缘"}
        else:
            quiet_run = 0
    return end, {"extended": False, "origEnd": round(end, 3), "snappedEnd": round(end, 3), "reason": "窗口后段持续有声，保持原句界避免超长"}


def _extract_candidate_keyframes(
    video_path: str,
    start: float,
    end: float,
    out_dir: Path,
    tag: str,
    ffmpeg_bin: str = "",
) -> list[str]:
    """为候选高光窗口抽取 2–3 张关键帧供语义视觉模型（VLM）核验角色/表情/画面文字。"""
    if not video_path or not ffmpeg_bin or not Path(video_path).is_file():
        return []
    span = max(0.5, float(end) - float(start))
    times = [round(start + span * r, 2) for r in (0.18, 0.52, 0.84)]
    creationflags = 0x08000000 if Path("C:/").exists() else 0
    paths: list[str] = []
    for idx, t in enumerate(times, 1):
        dst = out_dir / f"{tag}_kf{idx}.jpg"
        try:
            proc = subprocess.run(
                [str(ffmpeg_bin), "-y", "-v", "error", "-ss", f"{max(0.0, t):.2f}",
                 "-i", str(video_path), "-frames:v", "1", "-vf", "scale=640:-1", "-q:v", "4", str(dst)],
                capture_output=True, timeout=20, creationflags=creationflags,
            )
            if proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 0:
                paths.append(str(dst))
        except Exception:  # noqa: BLE001
            continue
    return paths


def select_highlight_opening(
    episodes_meta: list[dict],
    transcript: list[dict],
    *,
    visual_timeline: Any = None,
    beats: list[dict] | None = None,
    config: dict | None = None,
    ffmpeg_bin: str = "",
    llm_fn: Callable[[str, str], dict] | None = None,
    vlm_fn: Callable[[list[str], str], str] | None = None,
    existing_narr_first_text: str = "",
    max_candidates_out: int = 10,
) -> dict:
    """跨全部已选集多信号择优「高光原片开头」候选。

    不限定首集、不限定前几秒、不写死集号或剧情。
    综合：
      1. 带时间的真实对白/字幕（完整句边界、槽点/反差/双轮互动、排除纯播报/断句/纯喊话/重复）
      2. 对应画面证据（04-timeline 画面语义描述 + ffmpeg 抽帧黑帧与画面反差核验）
      3. 上下文因果与后续悬念（beats 重要拍点 + 避开末集收尾剧透区 + 首看零门槛可懂度）
      4. 可选 LLM 跨集多候选对比复核（严格只从给定候选 ID 中择优并给出取舍理由）
    """
    cfg = config if isinstance(config, dict) else {}
    fps = int(cfg.get("fps") or 25)
    min_sec = float(cfg.get("openingMinSeconds") or 3.6)
    target_sec = float(cfg.get("openingTargetSeconds") or 8.5)
    max_sec = float(cfg.get("openingMaxSeconds") or 16.0)

    ordered_eps = sorted(
        [dict(ep) for ep in (episodes_meta or []) if isinstance(ep, dict)],
        key=lambda x: int(x.get("episode") or 0),
    )
    total_eps = len(ordered_eps)
    visual_index = _index_visual_timeline(visual_timeline)
    beat_list = [b for b in (beats or []) if isinstance(b, dict)]

    signals = {
        "episodesScanned": total_eps,
        "hasTranscript": False,
        "hasVisualDescriptions": bool(visual_index),
        "visualEvidenceStatus": "semantic_vlm" if visual_index else "pending",
        "hasFrameMetrics": False,
        "hasAudioBoundaryCheck": False,
        "hasStoryBeats": bool(beat_list),
        "hasLlmJudge": False,
        "degradations": [],
    }
    if not ordered_eps:
        signals["visualEvidenceStatus"] = "missing_degraded"
        signals["degradations"].append("无已选素材集")
        return {
            "mode": OPENING_MODE_HIGHLIGHT,
            "degraded": True,
            "reason": "没有已选原片素材，无法挑选高光原声开头",
            "signals": signals,
            "winner": None,
            "candidates": [],
            "rejectedSamples": [],
            "flashbackFocus": "",
            "excludedSpans": [],
        }

    if not beat_list:
        signals["degradations"].append("缺少剧情拍点（beats），降级为对白+画面+上下文位置评估")

    per_ep_segs: dict[int, list[dict]] = {}
    for ep in ordered_eps:
        ep_num = int(ep.get("episode") or 1)
        segs = _transcript_segments_for(transcript, str(ep.get("path") or ""), str(ep.get("name") or ""))
        per_ep_segs[ep_num] = segs
        if segs:
            signals["hasTranscript"] = True

    if not signals["hasTranscript"]:
        signals["degradations"].append("全部已选集均缺少带时间的有效对白/字幕，如实跳过片头原声，不强插或虚构画面")
        return {
            "mode": OPENING_MODE_HIGHLIGHT,
            "degraded": True,
            "reason": "缺少带时间的有效对白/字幕，无法可靠挑选让观众立刻听懂的高光原声片段，已如实跳过片头原声",
            "signals": signals,
            "winner": None,
            "candidates": [],
            "rejectedSamples": [],
            "flashbackFocus": "",
            "excludedSpans": [],
        }

    # 构建跨集候选池 + 记录典型淘汰样本供复核
    raw_candidates: list[dict] = []
    rejected_samples: list[dict] = []

    def add_rejected(ep_num: int, ep_name: str, s: float, e: float, txt: str, why: str) -> None:
        if len(rejected_samples) < 12:
            rejected_samples.append({
                "episode": ep_num,
                "name": ep_name,
                "start": round(s, 2),
                "end": round(e, 2),
                "sourceText": txt[:80],
                "status": "rejected",
                "reason": why,
            })

    first_narr_clean = _clean_chars(existing_narr_first_text)
    ep_db_map: dict[int, list[float] | None] = {}

    for ep_idx, ep in enumerate(ordered_eps):
        ep_num = int(ep.get("episode") or (ep_idx + 1))
        ep_name = str(ep.get("name") or Path(str(ep.get("path") or "")).name or f"{ep_num}.mp4")
        ep_path = str(ep.get("path") or "")
        ep_dur = float(ep.get("duration") or 0.0)
        segs = per_ep_segs.get(ep_num) or []
        if not segs:
            continue
        if ep_dur <= 0:
            ep_dur = max(float(s["end"]) for s in segs)
        ep_db = _load_audio_db(ep_path, ffmpeg_bin)
        if ep_db:
            refined_segs, timing_notes = _refine_segments_with_audio(segs, ep_db, ep_dur)
            if timing_notes:
                signals.setdefault("timingRefined", []).extend(
                    [f"第{ep_num}集:{n}" for n in timing_notes[:6]]
                )
            segs = refined_segs
        ep_db_map[ep_num] = ep_db
        is_last_ep = (total_eps >= 2 and ep_idx == total_eps - 1)
        seen_keys: set[tuple[float, float]] = set()

        for i in range(len(segs)):
            first_txt = segs[i]["text"].strip()
            if _FILLER_ONLY_RE.fullmatch(first_txt) or len(_clean_chars(first_txt)) < 2:
                continue
            for k in range(1, 11):
                if i + k > len(segs):
                    break
                group = segs[i:i + k]
                # 连续性：相邻句停顿默认 <=1.9s；若下一句是短反应/追问，可容忍至 3.0s 的表演停顿
                gap_break = False
                for g1, g2 in zip(group, group[1:]):
                    gap = float(g2["start"]) - float(g1["end"])
                    if gap > 1.9:
                        allow_reaction_gap = (
                            gap <= 3.0
                            and (_is_short_reaction(g2["text"]) or re.search(r"[！!？?]$", str(g1["text"]).strip()))
                        )
                        if not allow_reaction_gap:
                            gap_break = True
                            break
                if gap_break:
                    break
                raw_start = float(group[0]["start"])
                raw_end = float(group[-1]["end"])
                next_text_start = float(segs[i + k]["start"]) if (i + k) < len(segs) else 0.0
                if ep_dur > 0 and raw_start >= ep_dur - 1.0:
                    break
                raw_end = min(raw_end, ep_dur) if ep_dur > 0 else raw_end

                # 前后留极短自然气口，避免切掉起音或收尾字
                prev_end = float(segs[i - 1]["end"]) if i > 0 else 0.0
                next_start = float(segs[i + k]["start"]) if (i + k) < len(segs) else ep_dur
                start = max(prev_end, raw_start - 0.14) if i > 0 else max(0.0, raw_start - 0.14)
                tail_room = min(0.32, max(0.0, (next_start - raw_end) * 0.6)) if next_start > raw_end else 0.0
                end = min(ep_dur, raw_end + tail_room) if ep_dur > 0 else (raw_end + tail_room)
                span = end - start

                if span > max_sec:
                    break
                if span < min_sec:
                    continue

                joined = " ".join(g["text"].strip() for g in group).strip()
                norm_joined = _norm_zh(joined)
                clean = _clean_chars(joined)

                # ── 硬淘汰规则 ──
                if len(clean) < 8:
                    continue
                if _FILLER_ONLY_RE.fullmatch(joined):
                    add_rejected(ep_num, ep_name, start, end, joined, "淘汰：纯语气词/无实质内容")
                    continue
                if _PURE_SHOUT_RE.fullmatch(clean):
                    add_rejected(ep_num, ep_name, start, end, joined, "淘汰：纯喊话/无上下文热闹")
                    continue
                if len(clean) / max(0.5, span) < 1.15:
                    add_rejected(ep_num, ep_name, start, end, joined, "淘汰：有效信息密度过低（停顿/空镜过多）")
                    continue
                # 断句检查：未完结逗号/连词且紧接下句时淘汰
                if _UNFINISHED_TAIL_RE.search(joined) and (i + k) < len(segs) and (segs[i + k]["start"] - raw_end) <= 1.2:
                    add_rejected(ep_num, ep_name, start, end, joined, "淘汰：末尾断句未说完")
                    continue
                # 规则播报 / 机械欢迎词淘汰：仅当整段既含规则播报、又缺少任何互动/转折信号时才淘汰
                rule_hits = len(_RULE_BROADCAST_RE.findall(norm_joined))
                has_hook_signal = bool(
                    _INTERROGATIVE_RE.search(norm_joined)
                    or re.search(r"[？?！!]", joined)
                    or any(w in norm_joined for w in _GENERIC_CONTRAST_CUES)
                    or any(w in norm_joined for w in _GENERIC_REACTION_CUES)
                )
                if rule_hits >= 2 or (rule_hits >= 1 and not has_hook_signal):
                    add_rejected(ep_num, ep_name, start, end, joined, "淘汰：系统规则播报/无反差冲突")
                    continue
                # 末集收尾剧透区淘汰（避免剧透结局或抢占片尾悬念）
                if is_last_ep and ep_dur > 15.0 and start >= ep_dur * 0.80:
                    add_rejected(ep_num, ep_name, start, end, joined, "淘汰：位于末集尾段，易剧透结局或与片尾悬念冲突")
                    continue
                # 跳过与已存在首句旁白逐字高度重复的片段（确认稿模式保护）
                if first_narr_clean and len(first_narr_clean) >= 6:
                    ov = len(_bigrams(joined) & _bigrams(first_narr_clean)) / float(max(1, min(len(_bigrams(joined)), len(_bigrams(first_narr_clean)))))
                    if _lcs_len(clean, first_narr_clean) >= 7 or ov >= 0.48:
                        add_rejected(ep_num, ep_name, start, end, joined, "淘汰：与首句已确认旁白高度重合")
                        continue

                q_dur = _quantize(span, fps)
                q_end = round(start + q_dur, 3)
                key = (round(start, 1), round(q_end, 1))
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                # ── 1) 话语结构与互动关系得分（通用，不看题材/道具词）──
                dialogue_score = 0.0
                evidence_tags: list[str] = []
                turn_texts = [str(g.get("text") or "").strip() for g in group]
                q_turns = sum(1 for t_txt in turn_texts if _INTERROGATIVE_RE.search(t_txt) or re.search(r"[？?]", t_txt))
                ex_turns = sum(1 for t_txt in turn_texts if re.search(r"[！!]", t_txt))
                contrast_hits = [w for w in _GENERIC_CONTRAST_CUES if w in norm_joined]
                reaction_hits = [w for w in _GENERIC_REACTION_CUES if w in norm_joined]
                outcome_hits = [w for w in _GENERIC_OUTCOME_CUES if w in norm_joined]
                if contrast_hits:
                    dialogue_score += min(5.0, len(contrast_hits) * 1.8)
                    evidence_tags.append(f"转折/反差语气:{'、'.join(contrast_hits[:3])}")
                if reaction_hits:
                    dialogue_score += min(4.0, len(reaction_hits) * 1.6)
                    evidence_tags.append(f"强反应/冲突语气:{'、'.join(reaction_hits[:3])}")
                if outcome_hits:
                    dialogue_score += min(2.4, len(outcome_hits) * 1.0)
                # 通用互动/叙述形态线索：直接称呼、短反应收尾、动作反应；群聊/画外音/自述旁白降权
                mediation_hits = [w for w in ("群聊", "群里", "微信群", "微信", "私聊", "私信", "聊天记录", "聊天框", "群友",
                                              "发来", "发消息", "回消息", "评论区", "弹幕", "朋友圈", "屏幕上", "手机屏幕",
                                              "手机里", "二手平台", "链接", "帖子", "旁白", "画外音", "独白") if w in norm_joined]
                if mediation_hits:
                    dialogue_score -= 7.0
                    evidence_tags.append(f"群聊/转述叙述:{'、'.join(mediation_hits[:3])}")
                first_text_clean = _clean_chars(turn_texts[0]) if turn_texts else ""
                last_text_clean = _clean_chars(turn_texts[-1]) if turn_texts else ""
                direct_address = bool(re.search(r"[你您]", norm_joined)) or _has_vocative_start(joined) or any(
                    _has_vocative_start(t_txt) for t_txt in turn_texts
                )
                if direct_address:
                    dialogue_score += 2.6
                    evidence_tags.append("直接称呼/第二人称")
                address_start_ok = _has_vocative_start(joined) and len(group) >= 2
                if address_start_ok:
                    dialogue_score += 1.5
                    evidence_tags.append("开场直接称呼")
                action_hits = [w for w in _GENERIC_ACTION_CUES if w in norm_joined]
                if action_hits:
                    dialogue_score += min(4.0, len(action_hits) * 1.3)
                    evidence_tags.append(f"动作/反应:{'、'.join(action_hits[:3])}")
                result_hits = [w for w in _GENERIC_RESULT_CUES if w in norm_joined]
                if result_hits:
                    dialogue_score += min(4.0, len(result_hits) * 2.0)
                    evidence_tags.append(f"可见反应结果:{'、'.join(result_hits[:3])}")
                if address_start_ok and (action_hits or result_hits):
                    dialogue_score += 1.8
                    evidence_tags.append("称呼+可见动作/反应")
                short_reaction_n = sum(1 for t_txt in turn_texts if _is_short_reaction(t_txt))
                if short_reaction_n >= 2:
                    dialogue_score += min(2.4, short_reaction_n * 0.8)
                    evidence_tags.append(f"多处短反应({short_reaction_n})")
                if _DIRECTIVE_RE.search(norm_joined) and _COMPLIANCE_REPLY_RE.search(norm_joined):
                    dialogue_score += 2.5
                    evidence_tags.append("指令-应答结构")
                if len(group) >= 2 and _is_short_reaction(turn_texts[-1]):
                    dialogue_score += 2.2
                    evidence_tags.append("短反应句收尾")
                    prev_turn_txt = turn_texts[-2] if len(turn_texts) >= 2 else ""
                    if (re.search(r"[你您]", prev_turn_txt) or _DIRECTIVE_RE.search(_norm_zh(prev_turn_txt))
                            or re.search(r"(?:别|给我|快|滚|放手|站住)", prev_turn_txt)):
                        dialogue_score += 1.5
                        evidence_tags.append("被上一句激发的短反应")
                if len(group) >= 2 and _is_short_reaction(turn_texts[0]) and first_text_clean:
                    dialogue_score += 0.8
                # 中间夹着下一轮极短称呼/起音（如单独两字称呼）→ 跨轮拼接嫌疑
                middle_short = any(
                    0 < len(_clean_chars(t_txt)) <= 3 and not re.search(r"[。！？!?…]$", t_txt)
                    for t_txt in turn_texts[1:-1]
                )
                if middle_short:
                    dialogue_score -= 2.6
                    evidence_tags.append("中段疑似跨轮短称呼")
                # 第一人称自述、无第二人称/无称呼/无短反应 → 疑似旁白独白
                first_person_n = len(re.findall(r"我", norm_joined))
                if first_person_n >= 2 and not direct_address and not any(_is_short_reaction(t) for t in turn_texts):
                    dialogue_score -= 2.4
                    evidence_tags.append("疑似第一人称旁白/独白")
                # 结尾紧接下一句短反应却没纳入：完整性扣分
                if (i + k) < len(segs):
                    next_seg = segs[i + k]
                    gap_after = float(next_seg["start"]) - raw_end
                    next_full_span = float(next_seg["end"]) - start
                    if gap_after <= 0.75 and next_full_span <= max_sec and _is_short_reaction(next_seg["text"]):
                        dialogue_score -= 2.0
                        evidence_tags.append("结尾漏掉紧接短反应")
                # 开头本来能带上一句短问句/短句却从中间起：略微扣分
                if i > 0:
                    prev_seg = segs[i - 1]
                    gap_before = raw_start - float(prev_seg["end"])
                    prev_span = end - float(prev_seg["start"])
                    prev_clean = _clean_chars(prev_seg["text"])
                    if (0 < len(prev_clean) <= 8 and gap_before <= 0.85 and prev_span <= max_sec
                            and (re.search(r"[？?！!]", prev_seg["text"]) or _is_short_reaction(prev_seg["text"]))):
                        dialogue_score -= 1.4
                        evidence_tags.append("开头可带上上一句短问句")
                # 多轮互动/铺垫+反应（2 句以上构成“刺激→吐槽/反应/决策”）
                if len(group) >= 2:
                    dialogue_score += 2.0
                    if q_turns or ex_turns:
                        dialogue_score += 1.5
                        evidence_tags.append("多句完整互动+情绪落点")
                    lens = [len(_clean_chars(t_txt)) for t_txt in turn_texts]
                    if min(lens) <= 9 and max(lens) >= 12:
                        dialogue_score += 2.0
                        evidence_tags.append("长短句问答/回击")
                    if q_turns and ex_turns:
                        dialogue_score += 1.0
                if re.search(r"[？?！!]", joined):
                    dialogue_score += 1.8
                if joined.endswith(("。", "！", "!", "？", "?")):
                    dialogue_score += 1.4
                # 具体数字/量词锚点（从台词本身读出的具体性）
                if re.search(r"\d+\s*(?:升|公里|倍|%|万|千|百|块|张|个|天|年|级|分钟|小时|米|岁)", norm_joined):
                    dialogue_score += 2.0
                    evidence_tags.append("含具体数字/对比锚点")
                # 纯泛指开头略降分（没上下文难懂）
                if _VAGUE_ONLY_RE.match(norm_joined) and not (contrast_hits or reaction_hits):
                    dialogue_score -= 2.2
                # 承接上文的残句/连词起头略降分（短疑问句如“这是哪儿？”不算承接残句）
                short_first_question = bool(len(first_text_clean) <= 8 and re.search(r"[？?]$", turn_texts[0])) if turn_texts else False
                if (not short_first_question) and re.match(r"^(?:那|这|所以|但是|可|然后|于是|因为|还有|对|嗯|哦|好|行|忙着|结果|不过|只是|而且|并且)", norm_joined):
                    dialogue_score -= 1.6
                    evidence_tags.append("承上文起句")
                # 尾句是下一轮的短称呼/起音（如单独两个字的人名）→ 很可能把别人下一句切进来
                last_clean = _clean_chars(turn_texts[-1]) if turn_texts else ""
                if len(group) >= 2 and 0 < len(last_clean) <= 3 and not re.search(r"[。！？!?…]$", turn_texts[-1]):
                    dialogue_score -= 2.4
                    evidence_tags.append("尾句疑似下一轮短称呼")
                # 时长甜区：以目标时长为中心平滑给分，仅作轻微调节
                dist = abs(q_dur - target_sec)
                dialogue_score += max(-0.3, 2.0 - dist * 0.20)
                # 与本剧前后文的词面勾连：说明该段在本剧因果链里有铺垫或回应
                link_bonus = 0.0
                cand_bi = _bigrams(joined)
                early_prev_ctx = " / ".join(s0["text"].strip() for s0 in segs[max(0, i - 2):i])
                early_next_ctx = " / ".join(s0["text"].strip() for s0 in segs[i + k:min(len(segs), i + k + 2)])
                context_narration = bool(_NARRATION_TEXT_RE.search(_norm_zh(early_prev_ctx + " " + early_next_ctx)))
                if context_narration:
                    dialogue_score -= 3.6
                    evidence_tags.append("相邻上下文为群聊/转述叙述")
                if cand_bi:
                    for ctx_txt in (early_prev_ctx, early_next_ctx):
                        cbi = _bigrams(ctx_txt)
                        if cbi:
                            link_ov = len(cand_bi & cbi) / float(max(1, len(cand_bi)))
                            if link_ov >= 0.12:
                                link_bonus = max(link_bonus, min(1.6, link_ov * 3.2))
                if link_bonus > 0:
                    dialogue_score += link_bonus
                    evidence_tags.append("与本剧前后文呼应")

                # ── 2) 画面语义得分（04-timeline）：通用动作/表情/变化线索 + 与台词互证，不按道具题材加分 ──
                visual_hits = _visual_for_window(visual_index, ep_name, ep_num, start, q_end)
                visual_score = 0.0
                if visual_hits:
                    v_joined = _norm_zh(" ".join(visual_hits))
                    if _NARRATION_VISUAL_RE.search(v_joined):
                        visual_score -= 2.6
                        evidence_tags.append("画面偏屏幕/旁白叙述")
                    elif _LIVE_VISUAL_RE.search(v_joined):
                        visual_score += 1.4
                        evidence_tags.append("画面为现场对话反应")
                    vc_hits = [w for w in _VISUAL_ACTION_CUES if w in v_joined]
                    visual_score += 1.2 + min(4.0, len(vc_hits) * 1.1)
                    d_bi = _bigrams(joined)
                    v_bi = _bigrams(v_joined)
                    if d_bi and v_bi:
                        sem_ov = len(d_bi & v_bi) / float(max(1, min(len(d_bi), len(v_bi))))
                        if sem_ov >= 0.10:
                            visual_score += min(3.0, 0.8 + sem_ov * 4.0)
                            evidence_tags.append("画面与对白互证")
                    if vc_hits:
                        evidence_tags.append(f"画面动作/表情:{'、'.join(vc_hits[:3])}")

                # ── 3) 上下文因果与悬念拉动得分 ──
                context_score = 0.0
                mid_t = 0.5 * (start + q_end)
                beat_hit_desc = ""
                for b in beat_list:
                    if int(b.get("episode") or 0) != ep_num:
                        continue
                    bt = _parse_time_seconds(b.get("startSeconds") if b.get("startSeconds") is not None else b.get("start"))
                    if abs(mid_t - bt) <= 6.0:
                        imp = int(b.get("importance") or 3)
                        btype = str(b.get("type") or "")
                        btitle = str(b.get("title") or b.get("what") or "")[:36]
                        context_score += 3.2 if imp >= 4 else 1.4
                        if any(k in btype for k in ("反转", "高潮", "冲突", "吐槽", "异变", "觉醒", "打脸", "金手指", "爽点")):
                            context_score += 2.0
                        beat_hit_desc = f"{btype}:{btitle}".strip(":")
                        evidence_tags.append(f"拍点:{beat_hit_desc[:24]}")
                        break
                # 上下文可引发“为什么/怎么会这样”的前因缺口（跨集或中后段非剧透高光尤具悬念）
                if ep_num >= 2 and not is_last_ep:
                    context_score += 1.2
                elif ep_num == 1 and start >= 15.0:
                    context_score += 0.8
                # 前后各 2 句上下文供复核与 LLM 判断
                prev_ctx = " / ".join(s["text"].strip() for s in segs[max(0, i - 2):i])
                next_ctx = " / ".join(s["text"].strip() for s in segs[i + k:min(len(segs), i + k + 2)])

                total_score = round(dialogue_score + visual_score + context_score, 3)
                raw_candidates.append({
                    "episode": ep_num,
                    "name": ep_name,
                    "material": ep_path,
                    "start": round(start, 3),
                    "end": q_end,
                    "nextTextStart": round(next_text_start, 3) if next_text_start else 0.0,
                    "duration": q_dur,
                    "sourceText": joined,
                    "turnCount": len(group),
                    "prevContext": prev_ctx[:140],
                    "nextContext": next_ctx[:140],
                    "visualEvidence": visual_hits,
                    "beatEvidence": beat_hit_desc,
                    "dialogueCredibility": _assess_dialogue_credibility(joined, turn_texts, visual_hits, context_narration=context_narration),
                    "evidenceTags": evidence_tags,
                    "scores": {
                        "dialogue": round(dialogue_score, 2),
                        "visual": round(visual_score, 2),
                        "context": round(context_score, 2),
                        "total": total_score,
                    },
                    "frameCheck": None,
                })

    if not raw_candidates:
        signals["degradations"].append("已选集对白未命中符合完整句、非播报、非剧透条件的候选片段")
        return {
            "mode": OPENING_MODE_HIGHLIGHT,
            "degraded": True,
            "reason": "全部已选集中未找到满足完整句、非纯播报、非黑帧且不剧透结局的高光原声候选，已如实跳过片头原声",
            "signals": signals,
            "winner": None,
            "candidates": [],
            "rejectedSamples": rejected_samples,
            "flashbackFocus": "",
            "excludedSpans": [],
        }

    # 按集内窗口多样性去重：允许同一高光戏里起止点明显不同的两套切窗（如早切入含自报家门 vs 晚切入含后续反应）同时入围对比
    def _window_too_similar(a: dict, b: dict) -> bool:
        inter = max(0.0, min(a["end"], b["end"]) - max(a["start"], b["start"]))
        union = max(0.01, max(a["end"], b["end"]) - min(a["start"], b["start"]))
        iou = inter / union
        near_start = abs(a["start"] - b["start"]) < 1.8
        near_end = abs(a["end"] - b["end"]) < 1.8
        # 只有起止都接近且重合很高才视为同一窗；包含更多问答/反应的更长窗必须保留供比较
        if near_start and near_end and iou >= 0.45:
            # 与另一窗起止几乎相同，但多/少一个完整问答回合（文本长度明显不同）时保留两版比较，供选择更完整反应
            if int(a.get("turnCount") or 0) != int(b.get("turnCount") or 0):
                return False
            if abs(len(str(a.get("sourceText") or "")) - len(str(b.get("sourceText") or ""))) >= 4:
                return False
            if iou >= 0.72:
                return True
            return True
        return False

    raw_candidates.sort(key=lambda c: (-c["scores"]["total"], c["episode"], c["start"]))
    deduped_by_ep: dict[int, list[dict]] = {}
    for cand in raw_candidates:
        ep_num = cand["episode"]
        bucket = deduped_by_ep.setdefault(ep_num, [])
        if any(_window_too_similar(cand, ex) for ex in bucket):
            continue
        if len(bucket) < 4:
            bucket.append(cand)

    # 组成跨集多样化短名单（先每集取第 1 名，再按总分补齐至 max_candidates_out，保留同集不同切窗横向比较）
    shortlist: list[dict] = []
    for ep in ordered_eps:
        ep_num = int(ep.get("episode") or 1)
        if deduped_by_ep.get(ep_num):
            shortlist.append(deduped_by_ep[ep_num][0])
    for cand in raw_candidates:
        if len(shortlist) >= max_candidates_out:
            break
        if any(c["episode"] == cand["episode"] and _window_too_similar(cand, c) for c in shortlist):
            continue
        shortlist.append(cand)
    shortlist.sort(key=lambda c: (-c["scores"]["total"], c["episode"], c["start"]))

    # ── 抽帧核验黑帧 + 音频能量核验漏转写完整收句 ──
    ep_dur_map = {int(ep.get("episode") or (idx + 1)): float(ep.get("duration") or 0.0) for idx, ep in enumerate(ordered_eps)}
    probed_any = False
    audio_checked_any = False
    verified_shortlist: list[dict] = []
    for cand in shortlist:
        fc = _probe_window_frames(cand["material"], cand["start"], cand["end"], ffmpeg_bin=ffmpeg_bin)
        if fc is not None:
            probed_any = True
            cand["frameCheck"] = fc
            if fc["isBlack"]:
                cand["status"] = "rejected"
                cand["reason"] = f"淘汰：抽帧命中黑帧/过暗画面（首帧亮度 {fc['firstLuma']}，均亮 {fc['meanLuma']}）"
                add_rejected(cand["episode"], cand["name"], cand["start"], cand["end"], cand["sourceText"], cand["reason"])
                continue
            v_bonus = min(1.8, max(0.0, (fc["meanContrast"] - 25.0) * 0.03)) + min(1.2, fc["motionDiff"] * 0.05)
            cand["scores"]["visual"] = round(cand["scores"]["visual"] + v_bonus, 2)
            cand["scores"]["total"] = round(
                cand["scores"]["dialogue"] + cand["scores"]["visual"] + cand["scores"]["context"], 3
            )
            cand["evidenceTags"].append(f"抽帧清晰(亮{fc['meanLuma']}/动{fc['motionDiff']})")
        # 音频停顿核验：若切出点落在漏转写短句人声中，自动顺延到真实停顿处避免截断
        snapped_end, snap_info = _snap_end_to_audio_pause(
            cand["material"], cand["start"], cand["end"],
            ep_dur_map.get(cand["episode"], 0.0), max_sec, ffmpeg_bin=ffmpeg_bin,
            max_end_cap=float(cand.get("nextTextStart") or 0.0),
        )
        if snap_info is not None:
            audio_checked_any = True
            cand["audioBoundarySnap"] = snap_info
            if snap_info.get("extended") and snapped_end > cand["end"]:
                cand["end"] = snapped_end
                cand["duration"] = _quantize(snapped_end - cand["start"], fps)
                cand["end"] = round(cand["start"] + cand["duration"], 3)
                cand["evidenceTags"].append(f"音频收句顺延+{snap_info['delta']:.2f}s")
        verified_shortlist.append(cand)

    signals["hasFrameMetrics"] = probed_any
    signals["hasAudioBoundaryCheck"] = audio_checked_any
    if not probed_any:
        signals["degradations"].append("未执行原片抽帧核验（无 ffmpeg 或模拟素材），降级为字幕与上下文评分")

    # ── 候选窗口语义视觉证据补采（若 04-timeline 缺失则对短名单前 6 个候选实时抽关键帧调 VLM）──
    if vlm_fn is not None and ffmpeg_bin and verified_shortlist:
        import tempfile as _tf  # noqa: PLC0415

        need_vlm = [c for c in verified_shortlist[:6] if not c.get("visualEvidence")]
        if need_vlm:
            with _tf.TemporaryDirectory(prefix="duan40-open-kf-") as kf_td:
                kf_root = Path(kf_td)
                for idx_c, cand in enumerate(need_vlm, 1):
                    kfs = _extract_candidate_keyframes(
                        cand["material"], cand["start"], cand["end"], kf_root, f"c{idx_c}", ffmpeg_bin=ffmpeg_bin
                    )
                    if not kfs:
                        continue
                    vlm_prompt = (
                        f"这是短剧第{cand['episode']}集 {cand['start']:.1f}s–{cand['end']:.1f}s 连续片段的 {len(kfs)} 张按时间顺序关键帧。"
                        f"对应参考台词：「{cand['sourceText'][:70]}」。"
                        "请用 1–2 句中文客观写清：出镜人物性别/外貌、关键动作与表情反差、载具/道具变化，以及画面里清晰可见的字幕或名字卡片。"
                        "不评价、不编造画面外的剧情。"
                    )
                    try:
                        desc = str(vlm_fn(kfs, vlm_prompt) or "").strip()
                    except Exception:  # noqa: BLE001
                        desc = ""
                    if desc:
                        cand["visualEvidence"] = [desc[:220]]
                        cand["vlmKeyframeEvidence"] = desc[:220]
                        v_joined = _norm_zh(desc)
                        vc_hits = [w for w in _VISUAL_ACTION_CUES if w in v_joined]
                        sem_bonus = 1.5 + min(4.0, len(vc_hits) * 1.1)
                        cand["scores"]["visual"] = round(cand["scores"]["visual"] + sem_bonus, 2)
                        cand["scores"]["total"] = round(
                            cand["scores"]["dialogue"] + cand["scores"]["visual"] + cand["scores"]["context"], 3
                        )
                        cand["evidenceTags"].append("语义画面VLM已核验")
                        if vc_hits:
                            cand["evidenceTags"].append(f"画面反差:{'、'.join(vc_hits[:3])}")

    has_semantic_visual = any(bool(c.get("visualEvidence")) for c in verified_shortlist)
    signals["hasVisualDescriptions"] = has_semantic_visual
    signals["visualEvidenceStatus"] = "semantic_vlm" if has_semantic_visual else "missing_degraded"
    if not has_semantic_visual:
        signals["degradations"].append("缺少语义画面描述（04-timeline 与候选窗口关键帧 VLM 均未返回有效描述），仅依赖对白+抽帧亮度/动差+剧情拍点降级评估，不能视为完整画面语义核验")

    if not verified_shortlist:
        signals["degradations"].append("全部候选均因黑帧/过暗画面被淘汰")
        return {
            "mode": OPENING_MODE_HIGHLIGHT,
            "degraded": True,
            "reason": "所有候选原声片段均命中黑帧/过暗画面，已淘汰并跳过片头原声",
            "signals": signals,
            "winner": None,
            "candidates": [],
            "rejectedSamples": rejected_samples,
            "flashbackFocus": "",
            "excludedSpans": [],
        }

    verified_shortlist.sort(key=lambda c: (-c["scores"]["total"], c["episode"], c["start"]))
    # 可信现场对白门槛：群聊转述/屏幕旁白/第一人称自述独白不参与原声片头择优；全不可信则明确降级
    for cand in verified_shortlist:
        if not isinstance(cand.get("dialogueCredibility"), dict):
            cand["dialogueCredibility"] = _assess_dialogue_credibility(str(cand.get("sourceText") or ""), [], cand.get("visualEvidence"))
    credible = [c for c in verified_shortlist if (c.get("dialogueCredibility") or {}).get("ok")]
    noncredible = [c for c in verified_shortlist if c not in credible]
    signals["dialogueCredibility"] = {
        "credibleCandidates": len(credible),
        "rejectedCandidates": len(noncredible),
        "criterion": "排除群聊转述/屏幕画外音/第一人称独白，需有直接称呼、第二人称、短反应或现场对话证据",
    }
    for c in noncredible:
        why = "、".join((c.get("dialogueCredibility") or {}).get("reasons") or []) or "缺少可信现场对白证据"
        c["status"] = "rejected"
        c["reason"] = f"降级：{why}"
        add_rejected(c["episode"], c["name"], c["start"], c["end"], c["sourceText"], c["reason"])
    if not credible:
        signals["degradations"].append("全部候选为群聊转述/画外音/独白旁白或缺少互动证据，缺少可信现场对白，按规则降级跳过原声片头")
        return {
            "mode": OPENING_MODE_HIGHLIGHT,
            "degraded": True,
            "reason": "未找到可信现场对白原声（候选多为群聊/画外音/独白旁白），已如实降级跳过片头原声",
            "signals": signals,
            "winner": None,
            "candidates": verified_shortlist,
            "rejectedSamples": rejected_samples,
            "flashbackFocus": "",
            "excludedSpans": [],
        }
    all_verified = list(verified_shortlist)
    for idx, cand in enumerate(all_verified, 1):
        cand["id"] = f"H{idx}"

    # ── 可选 LLM 跨集对比择优（只能从 credible 候选中选，非现场对白候选保留展示但标明降级）──
    winner = credible[0]
    flashback_focus = ""
    if llm_fn is not None and len(credible) >= 2:
        try:
            judge_items = [
                {
                    "id": c["id"],
                    "episode": c["episode"],
                    "time": f"{c['start']:.1f}s–{c['end']:.1f}s ({c['duration']:.1f}s)",
                    "dialogue": c["sourceText"],
                    "prevContext": c["prevContext"],
                    "nextContext": c["nextContext"],
                    "visual": "；".join(c["visualEvidence"]) if c["visualEvidence"] else "无画面语义描述",
                    "beat": c["beatEvidence"] or "无",
                    "ruleScore": c["scores"]["total"],
                }
                for c in credible
            ]
            judge_prompt = (
                "以下是从全部已选集提取的「高光原片开头」真实候选（均已核验时间码与句边界）。\n"
                "请比较这些候选，选出 **1 个最适合做解说片头原声** 的片段。\n"
                "评判标准：\n"
                "1. 让没看过原片的观众前几秒立刻听懂槽点、反差或悬念（不要选没上下文就听不懂的片段）；\n"
                "2. 兼顾真实对白张力、对应画面反应/反差与因果钩子，不剧透最终结局；\n"
                "3. 只能从给定 id 中选择，禁止编造剧情或新时间点。\n"
                "只返回 JSON：\n"
                '{"winnerId":"H1","winnerReason":"简明入选理由","flashbackFocus":"播完这段原声后，1-2句倒叙需要补给观众的唯一前因是什么",'
                '"verdicts":[{"id":"H1","keep":true,"reason":"..."},{"id":"H2","keep":false,"reason":"淘汰原因"}]}\n\n'
                + json.dumps(judge_items, ensure_ascii=False, indent=1)
            )
            judge_res = llm_fn(
                judge_prompt,
                "你是资深短剧解说剪辑总监，只基于提供的真实候选做横向对比并输出严格 JSON。",
            )
            if isinstance(judge_res, dict):
                wid = str(judge_res.get("winnerId") or "").strip()
                picked = next((c for c in credible if c["id"] == wid), None)
                if picked is not None:
                    winner = picked
                    signals["hasLlmJudge"] = True
                    flashback_focus = str(judge_res.get("flashbackFocus") or "").strip()[:140]
                    verdict_map = {
                        str(v.get("id") or "").strip(): str(v.get("reason") or "").strip()
                        for v in (judge_res.get("verdicts") or [])
                        if isinstance(v, dict)
                    }
                    win_reason = str(judge_res.get("winnerReason") or "").strip()
                    for c in credible:
                        if c["id"] == winner["id"]:
                            c["status"] = "selected"
                            c["reason"] = win_reason or verdict_map.get(c["id"]) or "多信号与跨集对比综合胜出"
                        else:
                            c["status"] = "rejected"
                            c["reason"] = verdict_map.get(c["id"]) or f"对比得分次于 {winner['id']}（总分 {c['scores']['total']} < {winner['scores']['total']}）"
        except Exception:  # noqa: BLE001
            signals["degradations"].append("模型跨候选复核不可用，降级为多信号确定性评分择优")

    if not signals["hasLlmJudge"]:
        for c in credible:
            if c["id"] == winner["id"]:
                c["status"] = "selected"
                tags = "；".join(c["evidenceTags"][:3]) or "完整高能对白与反差"
                c["reason"] = f"跨集多信号综合最高（总分 {c['scores']['total']}：{tags}）"
            else:
                c["status"] = "rejected"
                c["reason"] = f"跨集对比低于胜出候选 {winner['id']}（总分 {c['scores']['total']} vs {winner['scores']['total']}）"

    if not flashback_focus:
        flashback_focus = (
            f"点出第{winner['episode']}集这段高光（「{winner['sourceText'][:26]}」）为什么会发生，"
            "补齐观众缺失的前因后立刻切回第1集顺叙开端。"
        )

    # 中选窗口再做一次真实音频边界校准（避免 ASR 漂移导致切进人声/漏掉尾音）
    ep_dur_w = float(next((e.get("duration") or 0.0 for e in ordered_eps if int(e.get("episode") or 0) == int(winner.get("episode") or 0)), 0.0))
    cal_start, cal_end, cal_info = _calibrate_window_audio(
        ep_db_map.get(int(winner.get("episode") or 0)), float(winner["start"]), float(winner["end"]), ep_dur_w, max_sec,
        next_text_start=float(winner.get("nextTextStart") or 0.0),
    )
    if (cal_info.get("trimmedStart") is not None or cal_info.get("extendedEnd") is not None
            or cal_info.get("reactionTailExtended") is not None):
        winner = dict(winner)
        winner["start"] = round(cal_start, 3)
        winner["end"] = round(cal_end, 3)
        winner["duration"] = round(_quantize(cal_end - cal_start, fps), 3)
        winner["end"] = round(winner["start"] + winner["duration"], 3)
        winner["audioWindowCalibration"] = cal_info
        # 同步回候选列表
        for c in verified_shortlist:
            if c.get("id") == winner.get("id") or (c.get("episode") == winner.get("episode") and abs(c.get("start", 0) - cal_info.get("origStart", -1)) < 0.2):
                c["start"] = winner["start"]
                c["end"] = winner["end"]
                c["duration"] = winner["duration"]
                c["audioWindowCalibration"] = cal_info
                break

    excluded_spans = [{
        "episode": winner["episode"],
        "name": winner["name"],
        "material": winner["material"],
        "start": winner["start"],
        "end": winner["end"],
        "sourceText": winner["sourceText"],
    }]

    return {
        "mode": OPENING_MODE_HIGHLIGHT,
        "degraded": False,
        "reason": winner["reason"],
        "signals": signals,
        "winner": winner,
        "candidates": all_verified,
        "rejectedSamples": rejected_samples,
        "flashbackFocus": flashback_focus,
        "excludedSpans": excluded_spans,
    }


def build_opening_prompt_block(
    opening_policy: dict,
    *,
    opening_selection: dict | None = None,
    writing_style_id: str = "drama_viral",
    copy_style: str = "简洁直接",
    protagonist_hint: str = "",
) -> str:
    """构造第 6 步写稿的片头模式专属指令，并与写作手法协同避免二次起头。"""
    eff = str((opening_policy or {}).get("effectiveMode") or OPENING_MODE_OFF)
    req = str((opening_policy or {}).get("requestedMode") or eff)

    if eff == OPENING_MODE_HIGHLIGHT:
        winner = (opening_selection or {}).get("winner") if isinstance(opening_selection, dict) else None
        if winner:
            ep = int(winner.get("episode") or 1)
            s = float(winner.get("start") or 0.0)
            e = float(winner.get("end") or s)
            txt = str(winner.get("sourceText") or "").strip()
            v_ev = "；".join(winner.get("visualEvidence") or []) or "以该时段原片画面为准"
            fb = str((opening_selection or {}).get("flashbackFocus") or "").strip()
            dup_note = (
                "（注意：当前写作手法也是「高光倒叙」，上述原声高光 + 1–2 句倒叙衔接即承担开场高光倒叙，严禁在正文再写第二遍倒叙开场！）"
                if writing_style_id == "highlight_flashback"
                else ""
            )
            return (
                "【片头模式：高光原片开头（原声高光 + 倒叙补前因）】" + dup_note + "\n"
                f"系统已跨集选定成片 0 秒播放的原片高光：第 {ep} 集 {s:.1f}s–{e:.1f}s\n"
                f"原声对白：「{txt}」\n"
                f"对应画面：{v_ev}\n"
                f"倒叙补前因焦点：{fb}\n"
                "硬要求：\n"
                "1. 成片开头会先完整播放上面这段原片原声（不叠旁白）；你的第一集开篇前 1–2 句必须是针对这段高光的**倒叙衔接**："
                "承接观众刚看完高光的好奇，只补观众缺失的关键前因，然后丝滑切入第 1 集顺叙正文；句式不限，不强制使用反问句或固定转场套话；只补关键前因的一层，不要预写/重复正文前两句将要讲的同一段事实。\n"
                "2. 这 1–2 句倒叙衔接锚定在第 1 集开头真实画面/证据行，绝不丢掉第 1 集前情，绝不虚构未发生的剧情（如未演出的报复、揭底或能力）。\n"
                f"3. 正文顺叙走到第 {ep} 集 {s:.1f}s–{e:.1f}s 这一处时，只用极简因果带过以保持剧情完整，严禁逐字复述上面已经放过的原声台词！\n"
                f"4. 进入顺叙正文后严格保持用户所选口吻「{copy_style}」与既定节奏，不要再重新起一次头。"
            )
        return (
            "【片头模式：高光原片开头（本次未命中合格原声高光，已如实降级）】\n"
            "当前已选素材未找到合格原声高光，成片开头不插入原声预告；请直接按所选写作手法与口吻从第 1 集顺叙起笔，不得虚构片头画面或假装放过高光。"
        )

    if eff == OPENING_MODE_SUMMARY:
        prot_line = f"已核对主角线索：{protagonist_hint}\n" if protagonist_hint else ""
        dup_note = (
            "（注意：当前写作手法为「高光倒叙」，请把总结式开场作为唯一开场，正文直接从第 1 集顺叙承接，严禁写两次开头！）"
            if writing_style_id == "highlight_flashback"
            else ""
        )
        return (
            "【片头模式：总结式开头（第三人称开场，0 秒直接配音）】" + dup_note + "\n"
            + prot_line
            + "片头只写 2–3 句，按叙事功能组织；不套固定句式，不硬凑字数或秒数（严禁把整部剧写成大纲总结）：\n"
            "1. 在输出 JSON 中额外增加顶层字段 \"openingLines\"（2–3 句）：\n"
            "   - 先用第三人称交代主角在本剧里的具体处境、矛盾或压力（情感误会、家庭/职场刁难、喜剧尴尬、危险或悬疑等按本剧真实内容写；不要把所有题材都套成灾变求生，也不要替未明性别的角色硬定“她/他”；不得写吃饭/上班/天气这类无冲突日常，每句须有已选剧集真实证据支持）；\n"
            "   - 紧接呈现主角在已选集中真实做出的反常选择、关键反应，或一处有证据的后果/落差（写看得见的具体动作、表情、物件或事实变化，不写抽象评价）；\n"
            "   - 最后用自然悬念收住：可以是具体疑问，也可以用尚未揭晓的原因、代价或后果留钩子（不强制问号，也不套固定开场套话），并顺势落到正文起点。\n"
            "2. \"openingLines\" 每句格式为 {\"shotEpisode\": 集序号, \"shotAt\": 该集证据行号, \"text\": \"一句完整开场旁白。\"}。\n"
            "   **逐句画面与人物铁律**：shotEpisode 与 shotAt 必须指向**正在做该动作/该反应的真实当事人镜头**，"
            "严禁错用其他配角/路人镜头冒充主角，严禁根据剧名或题材模板编造已选集中未发生的情节（例如未演出的报复、揭底或能力）。\n"
            "3. 正文 episodes 从第 1 集具体剧情直接顺接展开，**不得再次概括开头或再起一次头**，不得提前剧透全剧结局。\n"
            f"4. 总结式开场只管片头 2–3 句；正文全程保持用户所选口吻「{copy_style}」、原有原片穿插密度与时长目标。"
        )

    if req != OPENING_MODE_OFF and (opening_policy or {}).get("blockedBy"):
        return (
            f"【片头模式：当前按「关」生效（原因：{opening_policy.get('reason')}）】\n"
            "不额外插入原声高光或总结式开场，直接按所选写作手法与口吻从第 1 集顺叙起笔。"
        )
    return (
        "【片头模式：关】\n"
        "不额外插入原声高光预告或总结式开场，直接按所选写作手法与口吻从第 1 集进入正文。"
    )


_REDUNDANT_COLOR_NAME_RE = re.compile(r"([红粉蓝绿紫黑黄白灰金银棕橙青])色(小\1)")
_CLASSIFIER_NICKNAME_RE = re.compile(r"(?:一|这|那)[辆台架部](小[\u4e00-\u9fa5])(?![电踏汽轿货越跑房面单自行摩托])")
_EMPTY_REWARD_QUESTION_RE = re.compile(r"(?:藏着|有|会有|带来|等着|到底有)(?:什么|啥)(?:样的)?(?:回报|惊喜|变化|秘密|结果|真相|目的|猫腻)")
_REWARD_STATED_RE = re.compile(r"(?:解锁|获得|拿到|附赠|奖励|变成|成了|成功|升级|当上|揭开|真相|秘密|赢了|救了|治好了)")
_SUSPENSE_HOOK_RE = re.compile(
    r"[？?]|(?:为什么|为啥|难道|到底|究竟|怎么会|怎么还|怎么敢|怎么办|怎么了|怎么能|怎么把|怎么让|怎么从|如何)"
    r"|(?:是什么|是谁|什么原因|什么秘密|什么东西|什么代价|什么意思|什么关系|哪一位|哪一个|哪里|哪儿|谁来|谁能|谁会|谁知道)"
    r"|(?:是不是|能不能|会不会|要不要|行不行|有没有|敢不敢)"
    r"|(?:秘密|真相|答案|后果|代价|藏着|没人知道|谁也不知道|没人想到|谁也没想到|没想到|不知|等着|悬念|蹊跷|不对劲|反常"
    r"|却|反而|偏偏|竟然|居然|竟|结果|消失|不见|出现|变成|成了|发现|撞见|揭开|暴露|败露|失踪|僵|死了|丧命)"
)
# 通用矛盾/反差/后果张力词：用于拦截“吃早饭/上班/推开窗/天气怎么样”这类无冲突流水账（不含任何剧目词）
_TENSION_CUE_RE = re.compile(
    r"(?:死|杀|打|骂|偷|骗|抢|夺|逼|逃|抓|锁|藏|威胁|报警|告发|法院|律师|赔|欠|输|赢|失去|得到|变成|成了|消失|不见|"
    r"出现|发现|撞见|秘密|真相|代价|后果|报复|背叛|欺负|羞辱|凶|伤|血|病|救|哭|闹|怒|恨|怕|慌|惊|愣|拒|不肯|不许|"
    r"不能|偏|竟|却|反而|没想到|原来|结果|麻烦|解雇|辞退|赶|卖|买|婚|娶|嫁|离|分手|吵|撕|砸|烧|毁|债|罚|失踪|"
    r"撒谎|谎言|冒充|顶替|勒索|打脸|反击|求饶|饶命|救命|别吃|别动|放过|欺负|为难|刁难|陷害|栽赃|抢走|夺走|赶走|"
    r"赶出|破产|倒闭|绝症|病危|去世|葬礼|祭|鬼|怪|妖|魔|仙|穿越|重生|觉醒|变异|升级|中奖|破产)"
)
_EMOTION_ONLY_RE = re.compile(r"^[\u4e00-\u9fa5A-Za-z0-9，。！？!?、\s]{0,40}$")
_NUMERAL_CHARS = "零一二三四五六七八九十百千万亿两壹贰叁肆伍陆柒捌玖拾佰仟"
_SUSPICIOUS_NOUN_RE = re.compile(r"([\u4e00-\u9fa5]{2})(奖励|道具|技能|装备|能力|系统|礼包|碎片|福利|称号)")
_SAFE_NOUN_MODIFIERS = {
    "载具", "初始", "升级", "特殊", "隐藏", "额外", "新手", "系统", "保底", "首杀",
    "双倍", "掉落", "通关", "生存", "签到", "里程", "物资", "基础", "核心", "专属",
    "随机", "神秘", "终极", "高级", "低级", "普通", "稀有", "全服", "首位", "第一",
    "绑定", "改造", "沟通", "扩展", "保护", "防御", "攻击", "加速", "修复", "制造",
    "制作", "交易", "兑换", "开启", "解锁", "获得", "附赠", "一份", "还有", "自带",
}
_FABRICATED_FEATURE_RE = re.compile(r"(?:自带|设定成|天生会|自带了|赋予了|附带了)")
_TEASER_STOP_WORDS = {
    "主人", "我们", "你们", "他们", "她们", "自己", "这个", "那个", "什么", "怎么",
    "不是", "就是", "没有", "已经", "可以", "真的", "还是", "这么", "那么", "一下",
    "一个", "一辆", "前面", "后面", "里面", "外面", "现在", "今天", "刚才", "原来",
}


def extract_teaser_distinctive_terms(winner: dict | None) -> list[str]:
    """从片头高光的真实对白与拍点动态提取标志词，用于拦截倒叙桥接与正文经过该处时的复述（绝不硬编码剧目词）。"""
    if not isinstance(winner, dict):
        return []
    terms: list[str] = []
    seen: set[str] = set()

    def add_term(t: str) -> None:
        t = t.strip()
        if len(t) >= 2 and t not in _TEASER_STOP_WORDS and t not in seen:
            seen.add(t)
            terms.append(t)

    src_txt = _norm_zh(str(winner.get("sourceText") or ""))
    beat_txt = _norm_zh(str(winner.get("beatEvidence") or ""))
    # 1) 固定题材词表已移除：只从本剧拍点描述与下方高光原声本身动态提取实词
    # 2) 从拍点描述拆出核心动宾短语（去掉前缀如“爽点:”）
    beat_body = re.sub(r"^[^:：]{1,6}[:：]", "", beat_txt)
    for tok in re.findall(r"[\u4e00-\u9fa5]{2,4}", beat_body):
        add_term(tok)
        if len(tok) == 4:
            add_term(tok[:2])
            add_term(tok[2:])
    # 3) 通用提取高光对白中的实词片段（不硬编码任何剧目名词）
    clean_src = _clean_chars(src_txt)
    for seg in re.findall(r"[\u4e00-\u9fa5]{2,}", clean_src):
        if 2 <= len(seg) <= 4:
            add_term(seg)
        else:
            for k in range(0, min(len(seg) - 1, 14), 2):
                tok = seg[k:k + 3] if k + 3 <= len(seg) else seg[k:k + 2]
                add_term(tok)
    return terms[:14]


def has_text_overlap_with_teaser(text: str, teaser_text: str, winner: dict | None = None) -> bool:
    """判断一句旁白或候选原声是否与片头高光原声高度重复或复述同一笑点/动作。"""
    a = _clean_chars(text)
    b = _clean_chars(teaser_text)
    if len(a) < 5 or len(b) < 5:
        return False
    if _lcs_len(a, b) >= 6:
        return True
    bi_a, bi_b = _bigrams(a), _bigrams(b)
    if not bi_a or not bi_b:
        return False
    ov = len(bi_a & bi_b) / float(max(1, min(len(bi_a), len(bi_b))))
    if ov >= 0.45:
        return True
    if winner is not None:
        terms = extract_teaser_distinctive_terms(winner)
        a_norm = _norm_zh(text)
        hits = [t for t in terms if t in a_norm]
        if len(hits) >= 2:
            return True
    return False


def _episode_evidence_lines(episodes: list[dict]) -> list[tuple[int, float, str]]:
    out: list[tuple[int, float, str]] = []
    for ep in episodes or []:
        try:
            epn = int(ep.get("episode") or 0)
        except (TypeError, ValueError):
            epn = 0
        for t, ev in ep.get("events") or []:
            try:
                tf = float(t)
            except (TypeError, ValueError):
                continue
            txt = re.sub(r"^(?:画面|台词)\s*", "", str(ev or "").strip())
            if txt:
                out.append((epn, tf, txt))
    return out


def _meaningful_overlap_ratio(text: str, ref_text: str) -> tuple[int, float]:
    a_bg = _content_bigrams(text)
    b_bg = _content_bigrams(ref_text)
    if not a_bg or not b_bg:
        return 0, 0.0
    shared = len(a_bg & b_bg)
    return shared, shared / float(max(1, len(a_bg)))


def _has_third_person_only(text: str) -> bool:
    stripped = re.sub(r"[“\"「『‘'][^”\"」』’']*[”\"」』’']", "", str(text or ""))
    return not bool(re.search(r"[我你您咱俺]", stripped))


def has_narration_duplication(text_a: str, text_b: str) -> bool:
    """正文前两句与片头倒叙/总结是否在复述同一段事实（高重合内容 bigram）。"""
    shared, cov = _meaningful_overlap_ratio(text_a, text_b)
    rev_cov = _meaningful_overlap_ratio(text_b, text_a)[1]
    return shared >= 3 and max(cov, rev_cov) >= 0.5


def _body_opening_repeats(rows: list[dict], episodes: list[dict]) -> bool:
    """按第 1 集实际正文开头（前 15 秒或最前 2 条证据）判断第 1 句是否在复述正文第一拍，不再靠“一睁眼”等单字触发。"""
    if not rows or not episodes:
        return False
    ev = []
    ep1 = episodes[0]
    for t, txt in ep1.get("events") or []:
        try:
            tf = float(t)
        except (TypeError, ValueError):
            continue
        ev.append((tf, re.sub(r"^(?:画面|台词)\s*", "", str(txt or "").strip())))
    if not ev:
        return False
    ev.sort(key=lambda x: x[0])
    base_t = ev[0][0]
    early = [txt for tf, txt in ev if tf <= base_t + 12.0][:3] or [txt for _tf, txt in ev[:2]]
    early_text = " ".join(early)
    first_txt = str(rows[0].get("text") or "")
    # 只有“把第1集开头顺叙时间点/梦醒倒计时”当总结开场且与正文首拍高度重合时才判二次起头；
    # 普通复述开场处境（如概括选车）不误伤，也绝不因“一睁眼”等单个词触发
    if not re.search(r"(?:倒计时|梦中惊醒|惊醒|一睁眼|睁开眼|梦醒|醒来|还有.{0,4}(?:分钟|秒|小时).{0,6}(?:开始|结束)|冲进(?:冰箱|厨房))", first_txt):
        return False
    shared, cov = _meaningful_overlap_ratio(first_txt, early_text)
    return shared >= 2 and cov >= 0.35


def check_summary_opening_quality(
    rows: list[dict],
    episodes: list[dict],
    timeline_shots: list[dict] | None = None,
) -> list[str]:
    """对总结式开场 2–3 句做通用质量与证据核验：时序、第三人称、矛盾/后果、悬念钩子、按实际正文判重、镜头证据与去重。"""
    issues: list[str] = []
    if not (2 <= len(rows) <= 3):
        issues.append(f"句数需为 2–3 句（当前 {len(rows)} 句）")
        return issues

    ev_lines = _episode_evidence_lines(episodes)
    all_ev_text = " ".join(txt for _ep, _t, txt in ev_lines)

    # 1) 同集镜头时序必须按叙述先后推进
    prev_ep = None
    prev_t = -1.0
    seen_shots: dict[tuple[int, int], int] = {}
    for idx, r in enumerate(rows, 1):
        sh = r.get("shot") or {}
        ep = int(sh.get("episode") or r.get("episode") or 1)
        t = float(sh.get("time") or 0.0)
        if prev_ep is not None and (ep < prev_ep or (ep == prev_ep and t < prev_t - 0.5)):
            issues.append(
                f"第{idx}句画面时间（第{ep}集@{t:.1f}s）早于前一句（第{prev_ep}集@{prev_t:.1f}s），选车/动作/回报镜头倒序"
            )
            break
        prev_ep, prev_t = ep, t
        key = (ep, int(round(t * 2)))
        if key in seen_shots:
            issues.append(f"第{idx}句与第{seen_shots[key]}句绑定了同一镜头（第{ep}集@{t:.1f}s），每句必须对应不同证据画面")
        else:
            seen_shots[key] = idx

    # 2) 第三人称：引号外不得出现第一/第二人称叙述
    for idx, r in enumerate(rows, 1):
        if not _has_third_person_only(str(r.get("text") or "")):
            issues.append(f"第{idx}句不是第三人称（引号外出现我/你/您/咱），总结式开场须用第三人称叙述")

    # 3) 内容质量：必须有真实矛盾/反差/后果，且留出悬念钩子；不强制问号或“选择/回报”
    opening_blob = " ".join(str(r.get("text") or "") for r in rows)
    if not _TENSION_CUE_RE.search(opening_blob):
        issues.append("缺少具体矛盾/反差或后果，像无冲突日常流水账（如吃饭上班/天气），请换成已选剧集里的真实冲突与结果")
    if not _SUSPENSE_HOOK_RE.search(opening_blob):
        issues.append("缺少能让观众追看的悬念钩子（可用具体疑问，也可用未揭晓的原因/后果/反差；不强制问号）")

    # 4) 每句必须有已选剧集证据支持；按实际第 1 集正文开头判重，不再用单一词（如“一睁眼”）触发二次起头
    for idx, r in enumerate(rows, 1):
        txt = str(r.get("text") or "")
        shared, cov = _meaningful_overlap_ratio(txt, all_ev_text)
        if shared < 1:
            issues.append(f"第{idx}句缺少已选剧集画面/台词证据支持（疑似无关日常或凭空补写）")
    if _body_opening_repeats(rows, episodes):
        issues.append("第1句与第1集正文实际开头高度重复，会把正文第一拍提前讲掉造成二次起头")

    # 4b) 校验镜头证据：绑定的证据行必须与句子有实质重合（非仅数字/时间）
    for idx, r in enumerate(rows, 1):
        sh = r.get("shot") or {}
        ep = int(sh.get("episode") or r.get("episode") or 1)
        t = float(sh.get("time") or 0.0)
        txt = str(r.get("text") or "")
        best_ev = None
        best_dt = 999.0
        for e_ep, e_t, e_txt in ev_lines:
            if e_ep != ep:
                continue
            dt = abs(e_t - t)
            if dt <= 0.45 and dt < best_dt:
                best_dt = dt
                best_ev = e_txt
        is_question_hook = bool(re.search(r"[？?]\s*$", txt))
        if best_ev is None:
            if not is_question_hook:
                issues.append(f"第{idx}句绑定的第{ep}集@{t:.1f}s没有对应证据行，画面无依据")
        elif not is_question_hook:
            sc, cov, matched = _opening_shot_match_detail(txt, best_ev, same_ep=True)
            if matched < 1 or sc < 1.6:
                issues.append(f"第{idx}句与该镜头证据不匹配/证据不足（第{ep}集@{t:.1f}s：{best_ev[:24]}）")

    # 5) 同色叠词、量词直搭短专名
    for r in rows:
        txt_r = str(r.get("text") or "")
        m_dup = _REDUNDANT_COLOR_NAME_RE.search(txt_r)
        if m_dup:
            issues.append(f"出现同色叠词「{m_dup.group(0)}」，请保留物件类别词与专名各自语境")
        m_cls = _CLASSIFIER_NICKNAME_RE.search(txt_r)
        if m_cls:
            issues.append(f"出现量词直搭专名「{m_cls.group(0)}」，量词后请用物件/人物类别词而非昵称专名「{m_cls.group(1)}」")

    # 6) 避免前句已经给出具体结果，末句又空问“藏着什么回报”
    if len(rows) >= 2:
        earlier_blob = "".join(str(r.get("text") or "") for r in rows[:-1])
        last_txt = str(rows[-1].get("text") or "")
        if _REWARD_STATED_RE.search(earlier_blob) and _EMPTY_REWARD_QUESTION_RE.search(last_txt):
            issues.append("前句已经给出具体结果/回报，末句又空问「藏着什么…」，请改写为直接呈现反差后果或追问后续如何破局")

    # 7) 通用 ASR 孤立可疑名词核验
    all_dial: list[str] = []
    all_vis: list[str] = []
    for ep in episodes or []:
        for _t, ev in (ep.get("events") or []):
            s_ev = str(ev or "")
            if s_ev.startswith("画面 "):
                all_vis.append(s_ev[3:])
            elif s_ev.startswith("台词 "):
                all_dial.append(s_ev[3:])
    for sh in timeline_shots or []:
        pic = str(sh.get("picture") or "").strip()
        if pic:
            all_vis.append(pic)
    vis_blob = _norm_zh("\n".join(all_vis))
    for r in rows:
        txt = str(r.get("text") or "")
        for m in _SUSPICIOUS_NOUN_RE.finditer(txt):
            mod, head = m.group(1), m.group(2)
            full_noun = mod + head
            if mod in _SAFE_NOUN_MODIFIERS:
                continue
            if mod in vis_blob:
                continue
            dial_hits = sum(1 for d in all_dial if mod in _norm_zh(d))
            if dial_hits <= 1:
                issues.append(
                    f"「{full_noun}」的修饰词「{mod}」在画面文字中无印证且仅孤立出现于单条转写，疑似语音转写错词，请改写为画面与剧情确凿的动作或后果"
                )
    return issues


# 通用“播报/规则说明”识别：只按话语形态判断，不写死任何剧目台词或数字
_NON_PROTAGONIST_ILLUSTRATION_RE = re.compile(
    r"(?:欢迎来到|接下来介绍.{0,4}规则|第[一二三四五六七八九十\d]+条|最后一条规则|规则如下|系统提示|系统公告|新手教程|"
    r"禁止|请勿|后果自负|立即淘汰|维护期间|规则说明)"
)


def _opening_shot_match_detail(text: str, ev_text: str, *, same_ep: bool = False) -> tuple[float, float, int]:
    """计算单句与证据行的内容重合：返回 (score, coverage, matched_content_bigrams)。

    过滤数字/时间与非动作功能词，避免“一万五违约金”这类数字说明盖过画面动作/物件证据。
    """
    t_norm = _norm_zh(text)
    e_norm = re.sub(r"^(?:画面|台词)\s*", "", _norm_zh(ev_text))

    def _content(text_in: str) -> set[str]:
        clean = _clean_chars(text_in)
        out: set[str] = set()
        for i in range(len(clean) - 1):
            bg = clean[i:i + 2]
            if any(ch.isdigit() or ch in _NUMERAL_CHARS for ch in bg):
                continue
            if bg in _SHOT_STOP_BIGRAMS:
                continue
            out.add(bg)
        return out

    t_bg = _content(t_norm)
    e_bg = _content(e_norm)
    if not t_bg or not e_bg:
        return 0.0, 0.0, 0
    matched = t_bg & e_bg
    n = len(matched)
    cov = n / float(max(1, len(t_bg)))
    score = n * 2.2 + cov * 4.5
    ev_action = sum(1 for w in (*_GENERIC_ACTION_CUES, *_GENERIC_RESULT_CUES, *_VISUAL_ACTION_CUES) if w in e_norm)
    if n >= 1:
        score += min(1.8, ev_action * 0.7)
    if same_ep:
        score += 0.4
    if _NON_PROTAGONIST_ILLUSTRATION_RE.search(e_norm) and not _NON_PROTAGONIST_ILLUSTRATION_RE.search(t_norm):
        score -= 6.0
    return round(score, 3), round(cov, 3), n


def _opening_shot_match_score(text: str, ev_text: str, *, same_ep: bool = False) -> float:
    return _opening_shot_match_detail(text, ev_text, same_ep=same_ep)[0]


def validate_summary_opening_lines(
    raw_opening: Any,
    episodes: list[dict],
) -> list[dict]:
    """校验总结式开场并逐句绑定语义有证据、不撞镜、不倒序的真实画面锚点。

    用全局动态规划为 2–3 句分配互不重复且按集/时间递增的证据镜头，避免逐句贪心把后句唯一镜头抢走。
    """
    if not isinstance(raw_opening, list) or not raw_opening:
        return []
    if not episodes:
        return []
    first_ep = episodes[0]

    clean_items: list[dict] = []
    seen_texts: set[str] = set()
    for item in raw_opening[:4]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text or "\n" in text or len(text) > 52 or not re.search(r"[\u4e00-\u9fff]", text):
            continue
        if not re.search(r"[。！？!?][”’]?$", text):
            text += "。"
        if text in seen_texts:
            continue
        seen_texts.add(text)
        try:
            req_ep = int(item.get("shotEpisode") or item.get("episode") or first_ep["episode"])
        except (TypeError, ValueError):
            req_ep = int(first_ep["episode"])
        try:
            req_at = int(item.get("shotAt") or item.get("at") or 1)
        except (TypeError, ValueError):
            req_at = 1
        clean_items.append({"text": text, "req_ep": req_ep, "req_at": req_at})
    if not clean_items:
        return []

    flat_events: list[dict] = []
    for cand_ep in sorted(episodes, key=lambda e: int(e["episode"])):
        cep = int(cand_ep["episode"])
        for idx_ev, (et, etxt) in enumerate(cand_ep.get("events") or [], 1):
            flat_events.append({
                "ep": cand_ep, "ep_num": cep, "at": idx_ev, "t": float(et), "ev": str(etxt),
            })
    if not flat_events:
        return []

    n_rows = len(clean_items)
    m = len(flat_events)
    row_scores: list[list[float | None]] = []
    row_details: list[list[tuple[float, float, int] | None]] = []
    for row in clean_items:
        text = row["text"]
        sc_row: list[float | None] = []
        dt_row: list[tuple[float, float, int] | None] = []
        for ev in flat_events:
            ev_txt = ev["ev"]
            if _NON_PROTAGONIST_ILLUSTRATION_RE.search(_norm_zh(ev_txt)) and not _NON_PROTAGONIST_ILLUSTRATION_RE.search(_norm_zh(text)):
                sc_row.append(None)
                dt_row.append(None)
                continue
            sc, cov, matched = _opening_shot_match_detail(text, ev_txt, same_ep=(ev["ep_num"] == row["req_ep"]))
            if matched < 1:
                sc_row.append(None)
                dt_row.append(None)
                continue
            bonus = 0.6 if (ev["ep_num"] == row["req_ep"] and ev["at"] == row["req_at"]) else 0.0
            sc_row.append(sc + cov * 2.0 + matched * 0.4 + bonus)
            dt_row.append((sc, cov, matched))
        row_scores.append(sc_row)
        row_details.append(dt_row)

    NEG = -1e9
    dp: list[list[float]] = [[NEG] * m for _ in range(n_rows)]
    prev_idx: list[list[int]] = [[-1] * m for _ in range(n_rows)]
    for j in range(m):
        v = row_scores[0][j]
        if v is not None:
            dp[0][j] = v
    for i in range(1, n_rows):
        best_prev = NEG
        best_j = -1
        for j in range(m):
            if j > 0 and dp[i - 1][j - 1] > best_prev:
                best_prev = dp[i - 1][j - 1]
                best_j = j - 1
            v = row_scores[i][j]
            if v is not None and best_prev > NEG / 2:
                dp[i][j] = best_prev + v
                prev_idx[i][j] = best_j

    chosen_rows = n_rows
    best_last = max(range(m), key=lambda j: dp[n_rows - 1][j]) if m else -1
    if best_last < 0 or dp[n_rows - 1][best_last] <= NEG / 2:
        for alt_n in range(n_rows - 1, 0, -1):
            cand_last = max(range(m), key=lambda j: dp[alt_n - 1][j])
            if dp[alt_n - 1][cand_last] > NEG / 2:
                chosen_rows = alt_n
                break
        else:
            return []
    best_last = max(range(m), key=lambda idx: dp[chosen_rows - 1][idx])
    picked: list[int] = []
    j = best_last
    for i in range(chosen_rows - 1, -1, -1):
        picked.append(j)
        j = prev_idx[i][j] if i > 0 else -1
    picked.reverse()

    validated: list[dict] = []
    assigned: list[tuple[int, int]] = list(enumerate(picked))  # (row_i, event_i)
    used_ev = set(int(x) for x in picked)
    # 若严格递增/去重下无法为每句都找到新镜头，剩余句在未用镜头中取证据最高者并显式标记（质量校验会报顺序/证据不足）
    for row_i in range(chosen_rows, n_rows):
        best_ev_i = None
        best_key = None
        for ev_i in range(m):
            if ev_i in used_ev:
                continue
            det = row_details[row_i][ev_i]
            key = det if det is not None else (0.0, 0.0, 0)
            if best_key is None or key > best_key:
                best_key = key
                best_ev_i = ev_i
        if best_ev_i is None:
            break
        used_ev.add(best_ev_i)
        assigned.append((row_i, best_ev_i))
    assigned.sort(key=lambda x: x[0])
    for row_i, ev_i in assigned:
        row = clean_items[row_i]
        ev = flat_events[ev_i]
        sc, cov, matched = row_details[row_i][ev_i] or (0.0, 0.0, 0)
        shot = {
            "source": ev["ep"]["name"],
            "time": round(float(ev["t"]), 3),
            "episode": int(ev["ep_num"]),
            "role": "opening",
            "cue": str(ev["ev"])[:120],
            "evidenceScore": round(sc, 3),
            "evidenceCoverage": round(cov, 3),
            "evidenceMatched": int(matched),
        }
        if matched < 1 or sc < 1.6:
            shot["evidenceWeak"] = True
        validated.append({
            "source": first_ep["name"],
            "episode": int(first_ep["episode"]),
            "at": 1,
            "time": 0.0,
            "cue": f"总结开场→第{ev['ep_num']}集 {ev['ev'][:80]}",
            "text": row["text"],
            "shot": shot,
        })
    return validated


def validate_flashback_bridge_lines(
    raw_bridge: Any,
    episodes: list[dict],
    winner: dict | None = None,
) -> list[dict]:
    """校验高光原片后的 1–2 句倒叙因果衔接，禁止复述高光结果，并绑定真实前因画面锚点。"""
    if not isinstance(raw_bridge, list) or not raw_bridge or not episodes:
        return []
    ep_map = {int(e["episode"]): e for e in episodes}
    first_ep = episodes[0]
    teaser_text = str((winner or {}).get("sourceText") or "")
    teaser_ep = int((winner or {}).get("episode") or 0)
    teaser_s = float((winner or {}).get("start") or -1.0)
    teaser_e = float((winner or {}).get("end") or -1.0)

    validated: list[dict] = []
    seen_texts: set[str] = set()
    used_shots: set[tuple[int, int]] = set()

    for item in raw_bridge[:2]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text or "\n" in text or len(text) > 52 or not re.search(r"[\u4e00-\u9fff]", text):
            continue
        if not re.search(r"[。！？!?][”’]?$", text):
            text += "。"
        if text in seen_texts:
            continue
        # 禁止把刚刚放完的高光原声台词/结果再复述一遍，或把高光表现编成“系统自带某某功能”
        if teaser_text and has_text_overlap_with_teaser(text, teaser_text, winner=winner):
            continue
        if _FABRICATED_FEATURE_RE.search(text):
            distinct_terms = extract_teaser_distinctive_terms(winner)
            t_norm = _norm_zh(text)
            if any(dt in t_norm for dt in distinct_terms):
                continue
        if _REDUNDANT_COLOR_NAME_RE.search(text):
            continue
        if not _has_third_person_only(text):
            continue
        seen_texts.add(text)
        try:
            shot_ep_num = int(item.get("shotEpisode") or item.get("episode") or first_ep["episode"])
        except (TypeError, ValueError):
            shot_ep_num = int(first_ep["episode"])
        target_ep = ep_map.get(shot_ep_num) or first_ep
        events = target_ep.get("events") or []
        if not events:
            continue
        try:
            shot_at = int(item.get("shotAt") or item.get("at") or 1)
        except (TypeError, ValueError):
            shot_at = 1
        shot_at = max(1, min(len(events), shot_at))
        t, ev_txt = events[shot_at - 1]

        prev_shot_fb = validated[-1]["shot"] if validated else None
        cur_sc, cur_cov, cur_m = _opening_shot_match_detail(text, str(ev_txt), same_ep=True)
        in_teaser_win = (
            int(target_ep["episode"]) > teaser_ep
            or (int(target_ep["episode"]) == teaser_ep and float(t) >= teaser_s - 0.2)
        )
        cur_order_ok = not (
            prev_shot_fb is not None
            and (int(target_ep["episode"]) < int(prev_shot_fb["episode"])
                 or (int(target_ep["episode"]) == int(prev_shot_fb["episode"]) and float(t) < float(prev_shot_fb["time"]) + 0.5))
        )
        cur_ok = (
            cur_order_ok and not in_teaser_win and (int(target_ep["episode"]), shot_at) not in used_shots
            and cur_m >= 1 and cur_sc >= 1.6
            and not (_NON_PROTAGONIST_ILLUSTRATION_RE.search(_norm_zh(str(ev_txt))) and not _NON_PROTAGONIST_ILLUSTRATION_RE.search(_norm_zh(text)))
        )
        chosen = (target_ep, shot_at, float(t), str(ev_txt), cur_sc, cur_cov, cur_m) if cur_ok else None
        best_cand = None
        for cand_ep in episodes:
            cep_num = int(cand_ep["episode"])
            if prev_shot_fb is not None and cep_num < int(prev_shot_fb["episode"]):
                continue
            for idx_ev, (et, etxt) in enumerate(cand_ep.get("events") or [], 1):
                if (cep_num, idx_ev) in used_shots:
                    continue
                if cep_num > teaser_ep or (cep_num == teaser_ep and float(et) >= teaser_s - 0.2):
                    continue
                if prev_shot_fb is not None and cep_num == int(prev_shot_fb["episode"]) and float(et) < float(prev_shot_fb["time"]) + 0.5:
                    continue
                if _NON_PROTAGONIST_ILLUSTRATION_RE.search(_norm_zh(str(etxt))) and not _NON_PROTAGONIST_ILLUSTRATION_RE.search(_norm_zh(text)):
                    continue
                sc, cov, m = _opening_shot_match_detail(text, str(etxt), same_ep=(cep_num == int(target_ep["episode"])))
                key = (sc, cov, m)
                if best_cand is None or key > best_cand[0]:
                    best_cand = (key, cand_ep, idx_ev, float(et), str(etxt))
        if best_cand is not None and (chosen is None or best_cand[0][0] > chosen[4] + max(1.2, chosen[4] * 0.3)):
            chosen = (best_cand[1], best_cand[2], best_cand[3], best_cand[4], best_cand[0][0], best_cand[0][1], best_cand[0][2])
        if chosen is None:
            continue
        chosen_ep, chosen_at, chosen_t, chosen_ev, chosen_sc, chosen_cov, chosen_m = chosen

        used_shots.add((int(chosen_ep["episode"]), chosen_at))
        validated.append({
            "source": first_ep["name"],
            "episode": int(first_ep["episode"]),
            "at": 1,
            "time": 0.0,
            "openingRole": "flashback_bridge",
            "cue": f"倒叙前因→第{chosen_ep['episode']}集 {chosen_ev[:80]}",
            "text": text,
            "shot": {
                "source": chosen_ep["name"],
                "time": round(float(chosen_t), 3),
                "episode": int(chosen_ep["episode"]),
                "role": "opening_flashback",
                "cue": str(chosen_ev)[:120],
                "evidenceScore": round(chosen_sc, 3),
                "evidenceCoverage": round(chosen_cov, 3),
                "evidenceMatched": int(chosen_m),
            },
        })
    return validated
