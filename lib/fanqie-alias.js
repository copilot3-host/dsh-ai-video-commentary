// 番茄达人中心 · 别名推广 — 常用汉字别名生成与规则核验模块 (DUAN-22)
// 严格遵循：简短、好读、易搜的常见简体常用字；防生僻字、防禁用词、防重名、防真实剧名泄露。

import { stripEpisodeSuffix } from './edition-helpers.js'

// 高频现代简体常用汉字库（常见、易认、易拼写、易搜索，避免生僻字与繁体异体字）
const COMMON_CHAR_GROUPS = [
  '一二三四五六七八九十百千万上下左右中大小多少长短高低远近前后内外新旧好坏真假明暗冷暖晴雨风雪云月星日天山海江河湖水林木花草竹叶春秋冬夏晨午晚夜光影声色香甜清暖轻柔静安乐欢喜笑泪情爱家心手眼耳口头面身人男女老少父母兄妹姐弟朋友客主师徒王侯将相君臣英雄豪杰',
  '东西南北中城村镇街巷院楼阁桥路门窗灯火烟云雾霜露冰泉溪谷峰岭原野田园池塘洲岛舟船车马衣食住行书画琴棋诗酒茶饭米面果蔬金银玉石珠光宝气青红蓝白黑黄绿紫粉灰彩墨素净雅致秀美俏丽俊朗清秀端庄温和善良诚实勇敢坚强聪慧机敏温柔体贴大方得体',
  '初见重逢归来离开相思相守相伴相逢相遇相知相惜同行同路共度余生岁月流年时光往事旧梦新篇前尘今生来世今朝明日昨夜清晨黄昏午后深夜破晓黎明朝阳夕阳晚霞初雪细雨微风清风暖风和风长风轻风秋风春风冬雪夏雨晴空蓝天白云明月繁星银河星海',
  '开合起落进退去留来往出入开关启闭起航出发到达归途归家回家还乡远行漫游穿梭奇遇奇缘秘境幻境仙境灵山福地桃源人间烟火尘世红尘江湖朝堂宫廷深院小院青砖白瓦雕梁画栋锦绣繁华富贵荣华平安顺遂吉祥如意幸福美满甜蜜温馨浪漫纯真炙热',
  '追寻寻找守护守望等待期盼盼望愿望梦想希望理想信念坚持努力奋斗拼搏逆袭翻盘崛起腾飞闪耀璀璨夺目惊艳绝伦非凡出众拔尖顶尖无双唯一专属特别不同寻常奇特奇妙神秘未知谜团线索真相秘密答案揭晓反转惊喜震撼感动温暖治愈解压爽快利落干脆',
  '听看说读想念记忘写画唱跳飞跑走停坐立睡醒梦笑哭叹问找寻拿放收给送借还买卖换变改修补造建创编织刻雕印染洗净扫除整洁干净清爽明亮通透宽敞舒适自在逍遥轻松惬意淡定从容淡然坦然安然欣然怡然悠然超然自然天然浑然纯粹简单直接明白清楚',
  '小大老阿子儿哥姐弟妹叔姨爷奶公婆夫妻郎君姑娘小姐公子少爷老板经理总裁医生律师老师学生记者画家作家厨师司机保姆邻居同事同学搭档伙伴队友对手情敌闺蜜兄弟姐妹亲人家人爱人恋人故人友人贵人恩人高人达人能人强人奇人异人仙人神人侠客',
  '城邦都府州县郡乡里坊馆店铺行庄园宅邸府第院落堂屋客厅书房卧室厨房花园阳台露台庭院走廊阶梯台阶路口街角广场公园海边湖畔河岸山顶山脚林间竹海花海云端天边天际人间世间尘间凡间灵界仙界魔界妖界异界星界未来现代古代近代年代乡村都市职场',
  '宝剑长枪短刀折扇玉佩金钗银环锦囊书卷画卷卷轴印章令牌钥匙锁链镜子灯笼蜡烛香炉茶杯酒壶瓷瓶花瓶笔墨纸砚琴瑟琵琶古筝笛子箫鼓钟铃旗帜帆船木舟小船画舫马车轿子秋千风筝纸鸢灯塔星辰太阳月亮彩虹极光流星彗星闪电雷鸣海浪波涛涟漪微澜',
  '果甜糖蜜茶香酒醇花开叶落草长莺飞鱼跃鸟鸣蝶舞蜂忙鹤唳龙吟虎啸风起云涌水落石出柳暗花明峰回路转海阔天空风平浪静山清水秀鸟语花香春暖花开秋高气爽冰清玉洁锦上添花雪中送炭画龙点睛一见倾心两情相悦三生有幸四季平安五福临门六六大顺七星高照八方来财九霄云外十全十美'
]

export const COMMON_HANZI_SET = new Set(Array.from(COMMON_CHAR_GROUPS.join('')))

// 分题材常用双字词根（全部严格校验为 COMMON_HANZI_SET 内的常用简体字）
const THEME_POOLS = {
  drama: {
    prefix: [
      '暖风', '晴空', '晨光', '晚霞', '微风', '清风', '明月', '星河',
      '初雪', '细雨', '烟火', '灯火', '暖阳', '清欢', '时光', '流年',
      '浅夏', '知秋', '向阳', '拾光', '听风', '安然', '归途', '故里',
      '小院', '繁花', '青禾', '白昼', '云端', '如初', '长风', '星火'
    ],
    suffix: [
      '小记', '日记', '物语', '手记', '笔记', '情缘', '奇缘', '纪事',
      '来信', '回响', '新篇', '归来', '重逢', '初见', '相逢', '同行',
      '时光', '岁月', '故事', '人间', '长街', '小巷', '微光', '晴天',
      '星海', '画卷', '清茶', '余生', '山海', '轻舟', '暖意', '明朗'
    ]
  },
  comic: {
    prefix: [
      '星河', '灵山', '青云', '奇遇', '幻境', '星海', '长风', '流萤',
      '极光', '天际', '云端', '仙境', '明月', '苍穹', '山海', '飞星',
      '御风', '破晓', '晨光', '星辰', '轻舟', '千山', '万象', '锦绣'
    ],
    suffix: [
      '漫游', '奇缘', '秘境', '新篇', '物语', '手记', '纪事', '星语',
      '传记', '旅途', '画卷', '仙途', '风云', '奇谈', '探秘', '归途',
      '觉醒', '启航', '同行', '幻梦', '星图', '篇章', '微光', '山海'
    ]
  },
  ancient: {
    prefix: [
      '长安', '江南', '青砖', '竹林', '明月', '清风', '秋水', '烟雨',
      '画舫', '锦绣', '桃源', '青山', '溪边', '花开', '长街', '兰亭',
      '云舒', '良辰', '故里', '玉佩', '折扇', '灯笼', '书卷', '琴瑟'
    ],
    suffix: [
      '旧梦', '新篇', '手记', '画卷', '奇缘', '归来', '清茶', '诗酒',
      '风月', '烟火', '锦年', '记事', '来信', '佳话', '长歌', '微澜',
      '小院', '亭台', '清欢', '相逢', '如初', '明月', '山河', '春风'
    ]
  },
  period: {
    prefix: [
      '小院', '春风', '暖阳', '青禾', '田园', '乡里', '晨光', '晚风',
      '烟火', '灯火', '归家', '岁月', '流年', '清茶', '晴天', '红砖',
      '麦田', '溪边', '山村', '向阳', '初雪', '细雨', '故里', '长街'
    ],
    suffix: [
      '人家', '记事', '时光', '岁月', '暖意', '故事', '来信', '日记',
      '新篇', '日常', '归途', '重逢', '安然', '清欢', '小记', '春光',
      '灯火', '家园', '风物', '长街', '微光', '人间', '好景', '幸福'
    ]
  }
}

// 扩充词库：让每次“换一批”都有足够大的组合空间，避免几批候选反复循环。
const EXTRA_PREFIXES = [
  '晨风', '暮雨', '朝露', '晚风', '秋月', '春花', '冬雪', '夏荷', '蓝天', '白云',
  '青山', '绿水', '晴日', '暖日', '暮色', '夜色', '月色', '星光', '烛光', '茶香',
  '书香', '花香', '果香', '溪水', '湖水', '河水', '海水', '江水', '山峰', '山谷',
  '山谷', '田野', '田地', '麦田', '稻田', '花田', '竹海', '林海', '云海', '星海',
  '风景', '风光', '风物', '风情', '心意', '心情', '心思', '心事', '春风', '秋雨',
  '冬阳', '夏日', '黄昏', '午后', '清晨', '深夜', '黎明', '朝阳', '夕阳', '朝霞',
  '彩霞', '云霞', '明灯', '灯火', '红衣', '白衣', '青衣', '青丝', '黑发', '白发',
  '纸伞', '油伞', '木桥', '石桥', '小桥', '石阶', '青石', '小巷', '古巷', '老街',
  '古街', '长街', '小城', '古城', '古镇', '小镇', '山村', '水乡', '渔村', '农家',
  '小院', '大院', '庭院', '花园', '果园', '茶园', '书房', '画室', '琴台', '亭台',
  '楼台', '阁楼', '阳台', '窗前', '门外', '门口', '巷口', '村口', '路口', '桥头',
  '渡口', '码头', '街角', '屋角', '墙角', '云边', '天边', '海边', '湖边', '河边',
  '山边', '林边', '花边', '草边', '水边', '梦里', '心上', '眉间', '手中', '眼前',
  '远方', '故乡', '家门', '归门', '家门', '古书', '旧书', '新书', '清茶', '温茶',
  '热茶', '清酒', '温酒', '暖酒', '秋色', '春色', '夜色', '暮色', '雨色', '雪色',
  '春雪', '夏雪', '秋雪', '冬雨', '春雨', '夏雨', '秋雨', '冬风', '秋风', '夏风',
  '百花', '千花', '万花', '春花', '夏花', '秋花', '冬花', '梅花', '兰花', '桃花',
  '梨花', '荷花', '竹林', '松林', '梅林', '桃林', '杏林', '枫林', '森林', '山林',
  '田园', '故园', '庭院', '家园', '乐园', '花园', '茶园', '果园', '菜园', '竹园',
  '小树', '古树', '青树', '绿树', '树枝', '树叶', '落叶', '飞叶', '红叶', '绿叶',
  '黄叶', '枯叶', '雪花', '雨花', '浪花', '火花', '烟花', '灯花', '心花', '梦花'
]

const EXTRA_SUFFIXES = [
  '短歌', '长歌', '清风', '暖风', '微风', '晨风', '晚风', '长风', '秋风', '春风',
  '冬雪', '初雪', '瑞雪', '细雨', '微雨', '烟雨', '春雨', '秋雨', '夏雨', '冬雨',
  '晴空', '蓝天', '白云', '明月', '繁星', '银河', '星海', '星辰', '星光', '月色',
  '晨光', '晚霞', '朝阳', '夕阳', '朝霞', '彩霞', '云霞', '灯火', '微光', '流光',
  '时光', '岁月', '流年', '往事', '旧梦', '新篇', '前尘', '今生', '来世', '今朝',
  '明日', '昨夜', '清晨', '黄昏', '午后', '深夜', '破晓', '黎明', '山水', '山河',
  '江南', '塞北', '故里', '故乡', '人间', '世间', '红尘', '烟火', '炊烟', '香烟',
  '花香', '茶香', '酒香', '书香', '饭香', '果香', '清茶', '热茶', '温茶', '清酒',
  '温酒', '诗酒', '诗画', '画卷', '书卷', '长卷', '诗篇', '篇章', '新章', '旧章',
  '小记', '日记', '手记', '笔记', '散记', '纪事', '记事', '故事', '旧事', '心事',
  '事事', '小事', '大事', '喜事', '情缘', '奇缘', '良缘', '缘分', '情分', '缘分',
  '重逢', '初见', '相逢', '相遇', '相知', '相守', '相伴', '同行', '同路', '归途',
  '归家', '回家', '归来', '回响', '回音', '余音', '尾声', '开端', '开始', '结局',
  '结局', '落幕', '终章', '续篇', '后续', '余生', '今生', '此生', '平生', '人生',
  '山海', '星海', '云海', '林海', '竹海', '花海', '草海', '麦海', '稻田', '花田',
  '青禾', '青草', '青苔', '青石', '青砖', '白墙', '红瓦', '红墙', '绿瓦', '青瓦',
  '小院', '大院', '庭院', '花园', '果园', '茶园', '菜园', '瓜园', '客栈', '店铺',
  '长街', '小巷', '老街', '古街', '石桥', '小桥', '木桥', '桥头', '巷口', '路口',
  '故事', '奇谈', '怪谈', '笑谈', '闲谈', '畅谈', '会谈', '心愿', '心意', '心声',
  '心语', '情话', '童话', '梦话', '真话', '谜团', '谜题', '谜底', '线索', '真相',
  '答案', '秘密', '惊喜', '反转', '奇迹', '传奇', '佳话', '美谈', '赞歌', '欢歌',
  '晴雨', '风雨', '风月', '风物', '风光', '风景', '风情', '风闻', '传奇', '传记',
  '游记', '漫游', '远行', '旅行', '旅途', '远途', '归途', '路途', '征程', '旅程',
  '新程', '前程', '光明', '暖阳', '春阳', '秋阳', '向阳', '暖意', '春意', '夏意',
  '秋意', '冬意', '心意', '情意', '画意', '诗意', '美意', '善意', '快意', '惬意'
]

// 三字后缀与中间连接字用于生成 5 字别名（字数 4-5 不等），均会被常用字表过滤。
const THREE_CHAR_SUFFIXES = [
  '奇遇记', '漫游记', '手记篇', '故事篇', '奇缘篇', '小记篇', '新篇章', '旧时光',
  '好时光', '小美好', '暖人心', '入梦来', '归故里', '望星河', '看云起', '等风来',
  '待花开', '念旧人', '伴余生', '忆流年', '共此生', '向远方', '踏歌行', '赴山海',
  '意难平', '太上头', '放心上', '有惊喜', '好心情', '好风景', '好风光', '春风里',
  '秋月里', '冬雪里', '夏日里', '花开了', '风起了', '雨停了', '天亮了', '天晴了',
  '重逢时', '初相见', '再相逢', '又重来', '来日长', '一路行', '一路歌', '一路风',
  '一路晴', '心上人', '梦中人', '意中人', '有情人', '旧相识', '新相识', '小美好',
  '小幸福', '小欢喜', '小甜蜜', '小故事', '小秘密', '小奇迹', '小惊喜', '大反转',
  '大结局', '全集完'
]

const MIDDLE_CHARS = ['里', '中', '间', '上', '下', '前', '后']

// 平台合规默认禁用词（防止误触发站外导流、未核实承诺或平台违规词）
export const DEFAULT_FORBIDDEN_WORDS = [
  '红果', '番茄', '免费', '全集', '已完结', '完结', '大结局', '官方',
  '搜索', '去搜', '打开', '置顶', '评论区', '口令', '扫码', '微信',
  '抖音', '快手', '小红书', '视频号', '原片', '完整版', '剧透',
  '福利', '赚钱', '分佣', '推广', '广告', '测试', '色情', '暴力',
  '赌博', '涉政', '违禁', '盗版', '破解', '网盘', '链接'
]

export const DEFAULT_ALIAS_RULES = {
  minLength: 4,
  maxLength: 8,
  allowDigits: false,
  allowLatin: false,
  requireCommonChinese: true,
  forbiddenWords: [],
  publishTypeRequired: '解说混剪',
  ruleText: '建议使用 4-8 个常见简体汉字，简短好读易搜索，不得含敏感词、平台词、数字集数或直接照搬原剧名。'
}

export function normalizeAliasRules(rawRules = {}) {
  const r = rawRules && typeof rawRules === 'object' ? rawRules : {}
  const minLength = Math.max(2, Math.min(12, Number(r.minLength) || DEFAULT_ALIAS_RULES.minLength))
  const maxLength = Math.max(minLength, Math.min(20, Number(r.maxLength) || DEFAULT_ALIAS_RULES.maxLength))
  const extraForbidden = Array.isArray(r.forbiddenWords)
    ? r.forbiddenWords.map((w) => String(w || '').trim()).filter(Boolean)
    : []
  return {
    minLength,
    maxLength,
    allowDigits: Boolean(r.allowDigits),
    allowLatin: Boolean(r.allowLatin),
    requireCommonChinese: r.requireCommonChinese !== false,
    forbiddenWords: [...new Set([...DEFAULT_FORBIDDEN_WORDS, ...extraForbidden])],
    customForbiddenWords: extraForbidden,
    publishTypeRequired: String(r.publishTypeRequired || '解说混剪').trim() || '解说混剪',
    ruleText: String(r.ruleText || DEFAULT_ALIAS_RULES.ruleText).trim()
  }
}

function isHanzi(ch) {
  return /^[\u4e00-\u9fff]$/.test(ch)
}

function hasTitleLeak(candidate, realTitle) {
  const cleanReal = stripEpisodeSuffix(realTitle).replace(/[^\u4e00-\u9fffA-Za-z0-9]/g, '')
  const cleanCand = String(candidate || '').replace(/[^\u4e00-\u9fffA-Za-z0-9]/g, '')
  if (!cleanReal || !cleanCand) return false
  if (cleanCand.toLowerCase() === cleanReal.toLowerCase()) return true
  if (cleanReal.length >= 2 && cleanCand.includes(cleanReal)) return true
  if (cleanCand.length >= 2 && cleanReal.includes(cleanCand)) return true
  // 禁止包含原剧名连续 3 个及以上汉字，避免被判定为变相泄露真实剧名
  if (cleanReal.length >= 3) {
    for (let i = 0; i <= cleanReal.length - 3; i += 1) {
      const seg = cleanReal.slice(i, i + 3)
      if (cleanCand.includes(seg)) return true
    }
  }
  return false
}

export function validateAliasCandidate(candidate, rawRules = {}, context = {}) {
  const rules = normalizeAliasRules(rawRules)
  const raw = String(candidate || '').trim()
  const normalized = stripEpisodeSuffix(raw).replace(/\s+/g, '')
  const chars = Array.from(normalized)
  const errors = []
  const warnings = []

  if (!normalized) {
    errors.push({ code: 'empty', message: '别名不能为空，请生成或输入简短常用汉字别名。' })
    return { ok: false, normalized, length: 0, errors, warnings, score: 0 }
  }

  if (raw !== normalized) {
    warnings.push('已自动清理多余空白、书名号或集数后缀。')
  }

  if (chars.length < rules.minLength) {
    errors.push({ code: 'too_short', message: `字数不足：当前 ${chars.length} 字，规则要求至少 ${rules.minLength} 字。` })
  }
  if (chars.length > rules.maxLength) {
    errors.push({ code: 'too_long', message: `字数超出：当前 ${chars.length} 字，规则限制最多 ${rules.maxLength} 字。` })
  }

  const badChars = []
  const uncommonChars = []
  for (const ch of chars) {
    if (isHanzi(ch)) {
      if (rules.requireCommonChinese && !COMMON_HANZI_SET.has(ch)) {
        uncommonChars.push(ch)
      }
      continue
    }
    if (rules.allowDigits && /^[0-9]$/.test(ch)) continue
    if (rules.allowLatin && /^[A-Za-z]$/.test(ch)) continue
    badChars.push(ch)
  }

  if (badChars.length) {
    errors.push({
      code: 'invalid_chars',
      message: `包含不允许的字符（${[...new Set(badChars)].join(' ')}），请仅使用简短常用汉字。`
    })
  }
  if (uncommonChars.length) {
    const uniq = [...new Set(uncommonChars)]
    // 明确区分：若超出内置常用字表且包含明显生僻字或难读字，给出告警或拦截
    const hardRare = uniq.filter((ch) => ch.codePointAt(0) > 0x9fa5 || !/[\u4e00-\u9fa5]/.test(ch))
    if (hardRare.length) {
      errors.push({ code: 'rare_chars', message: `包含生僻/扩展区汉字（${hardRare.join(' ')}），不利于观众搜索。` })
    } else if (context.strictCommonChars) {
      errors.push({ code: 'uncommon_chars', message: `包含非常用字（${uniq.join(' ')}），请换成更常见好读的汉字。` })
    } else {
      warnings.push(`「${uniq.join('、')}」不在精简高频常用字表内，建议优先选择更简单好拼的字词。`)
    }
  }

  // 禁用词检测
  const hitForbidden = rules.forbiddenWords.filter((word) => word && normalized.includes(word))
  if (hitForbidden.length) {
    errors.push({
      code: 'forbidden_word',
      message: `包含禁用/违规词：${hitForbidden.slice(0, 5).join('、')}，请换名。`
    })
  }

  // 真实剧名泄露检测
  const realTitle = String(context.realTitle || context.dramaTitle || '').trim()
  if (realTitle && hasTitleLeak(normalized, realTitle)) {
    errors.push({
      code: 'real_title_leak',
      message: `别名不得与真实剧名「${stripEpisodeSuffix(realTitle)}」重复或直接包含其片段，请换名。`
    })
  }

  // 重名/已占用检测
  const takenSet = new Set(
    (Array.isArray(context.takenAliases) ? context.takenAliases : [])
      .map((x) => stripEpisodeSuffix(String(x || '').trim()).toLowerCase())
      .filter(Boolean)
  )
  if (takenSet.has(normalized.toLowerCase())) {
    errors.push({
      code: 'duplicate_alias',
      message: `别名「${normalized}」已被占用或存在重名记录，请点击换名。`
    })
  }

  // 简短好读评分（4-6 字且全在高频常用字表内最高）
  let score = 100
  if (chars.length > 6) score -= (chars.length - 6) * 8
  if (chars.length < 4) score -= (4 - chars.length) * 10
  score -= uncommonChars.length * 15
  score -= errors.length * 50

  return {
    ok: errors.length === 0,
    normalized,
    length: chars.length,
    errors,
    warnings,
    score: Math.max(0, score)
  }
}

function detectTheme({ contentType = 'drama', category = '', dramaTitle = '' } = {}) {
  const text = `${category} ${dramaTitle}`
  if (contentType === 'comic' || /漫剧|动漫|国漫|玄幻|修仙|科幻|异能/.test(text)) return 'comic'
  if (/古装|宫廷|王爷|皇后|公主|世子|江湖|仙侠|古代|穿越/.test(text)) return 'ancient'
  if (/年代|七零|八零|九零|乡村|知青|大院|家庭/.test(text)) return 'period'
  return 'drama'
}

function hashSeed(input) {
  let h = 2166136261
  const str = String(input || 'fanqie')
  for (let i = 0; i < str.length; i += 1) {
    h ^= str.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return h >>> 0
}

function nextRand(state) {
  let x = state.v | 0
  x ^= x << 13
  x ^= x >>> 17
  x ^= x << 5
  state.v = x >>> 0
  return state.v / 4294967296
}

const SHORT_BRIDGES = ['之', '小', '暖', '清', '新', '明', '安', '悦', '晴', '云']

function fitWordToLength(p, s, rules, rng) {
  const base = `${p}${s}`
  const baseLen = Array.from(base).length
  if (baseLen >= rules.minLength && baseLen <= rules.maxLength) return base
  if (baseLen < rules.minLength) {
    const bridge = SHORT_BRIDGES[Math.floor(nextRand(rng) * SHORT_BRIDGES.length)]
    const extended = `${p}${bridge}${s}`
    if (Array.from(extended).length >= rules.minLength && Array.from(extended).length <= rules.maxLength) {
      return extended
    }
    return `${p}${s}${p}`.slice(0, rules.maxLength)
  }
  return Array.from(base).slice(0, rules.maxLength).join('')
}

export function generateAliasCandidates({
  dramaTitle = '',
  contentType = 'drama',
  category = '',
  rules = {},
  excluded = [],
  seed = '',
  count = 6
} = {}) {
  const normRules = normalizeAliasRules(rules)
  const theme = detectTheme({ contentType, category, dramaTitle })
  const primaryPool = THEME_POOLS[theme] || THEME_POOLS.drama
  const fallbackPool = THEME_POOLS.drama
  const isCommonWord = (w) => {
    const chars = Array.from(String(w || ''))
    return chars.length > 0 && chars.every((ch) => COMMON_HANZI_SET.has(ch))
  }

  const prefixes = [...new Set([
    ...primaryPool.prefix, ...fallbackPool.prefix,
    ...EXTRA_PREFIXES
  ])].filter(isCommonWord)
  const suffixes = [...new Set([
    ...primaryPool.suffix, ...fallbackPool.suffix,
    ...EXTRA_SUFFIXES
  ])].filter(isCommonWord)
  const threeSuffixes = [...new Set([
    ...THREE_CHAR_SUFFIXES, ...primaryPool.suffix, ...fallbackPool.suffix
  ])].filter((w) => Array.from(w).length === 3 && isCommonWord(w))
  const middleChars = [...new Set(MIDDLE_CHARS)].filter((ch) => COMMON_HANZI_SET.has(ch))

  const rng = {
    v: hashSeed(`${dramaTitle}|${contentType}|${category}|${seed || `${Date.now()}-${Math.random()}`}`) || 13579
  }
  const seen = new Set(
    (Array.isArray(excluded) ? excluded : [])
      .map((x) => stripEpisodeSuffix(String(x || '').trim()).toLowerCase())
      .filter(Boolean)
  )

  const results = []
  const targetCount = Math.max(1, Math.min(20, Number(count) || 6))
  const allowFive = normRules.minLength <= 5 && normRules.maxLength >= 5
  // 每批候选混合 4 字与 5 字（4-5 字不等），并随机打散顺序。
  const wantFivePlan = []
  for (let i = 0; i < targetCount; i += 1) {
    wantFivePlan.push(Boolean(allowFive && (i % 2 === 1)))
  }
  for (let i = wantFivePlan.length - 1; i > 0; i -= 1) {
    const j = Math.floor(nextRand(rng) * (i + 1))
    const tmp = wantFivePlan[i]
    wantFivePlan[i] = wantFivePlan[j]
    wantFivePlan[j] = tmp
  }

  const buildCandidate = (wantFive) => {
    if (wantFive && allowFive) {
      const p = prefixes[Math.floor(nextRand(rng) * prefixes.length)]
      if (!p) return ''
      const useThree = threeSuffixes.length > 0 && (middleChars.length === 0 || nextRand(rng) < 0.8)
      let candidate = ''
      if (useThree) {
        const ts = threeSuffixes[Math.floor(nextRand(rng) * threeSuffixes.length)]
        candidate = `${p}${ts}`
      } else {
        const s = suffixes[Math.floor(nextRand(rng) * suffixes.length)]
        const mid = middleChars[Math.floor(nextRand(rng) * middleChars.length)]
        if (!s || !mid) return ''
        candidate = `${p}${mid}${s}`
      }
      const len = Array.from(candidate).length
      if (len >= normRules.minLength && len <= normRules.maxLength) return candidate
    }
    const p = prefixes[Math.floor(nextRand(rng) * prefixes.length)]
    const s = suffixes[Math.floor(nextRand(rng) * suffixes.length)]
    if (!p || !s || p === s) return ''
    return fitWordToLength(p, s, normRules, rng)
  }

  const acceptCandidate = (candidate) => {
    if (!candidate) return false
    const key = candidate.toLowerCase()
    if (seen.has(key)) return false
    const check = validateAliasCandidate(candidate, normRules, {
      realTitle: dramaTitle,
      takenAliases: [...seen],
      strictCommonChars: true
    })
    if (!check.ok) return false
    seen.add(key)
    results.push({
      alias: check.normalized,
      length: check.length,
      theme,
      score: check.score
    })
    return true
  }

  const maxAttempts = targetCount * 160
  for (let attempt = 0; attempt < maxAttempts && results.length < targetCount; attempt += 1) {
    const wantFive = wantFivePlan[results.length] ?? false
    acceptCandidate(buildCandidate(wantFive))
  }

  // 确定性兜底遍历（避免极端随机碰撞），仍保持 4/5 字混合计划
  if (results.length < targetCount) {
    for (const wantFive of [false, true]) {
      for (const p of prefixes) {
        if (results.length >= targetCount) break
        if (wantFive && allowFive) {
          for (const ts of threeSuffixes) {
            if (results.length >= targetCount) break
            if (!wantFivePlan[results.length]) continue
            acceptCandidate(`${p}${ts}`)
          }
          for (const mid of middleChars) {
            for (const s of suffixes) {
              if (results.length >= targetCount) break
              if (!wantFivePlan[results.length]) continue
              acceptCandidate(`${p}${mid}${s}`)
            }
          }
        } else {
          for (const s of suffixes) {
            if (results.length >= targetCount) break
            if (wantFivePlan[results.length]) continue
            if (p === s) continue
            acceptCandidate(fitWordToLength(p, s, normRules, rng))
          }
        }
      }
      if (results.length >= targetCount) break
    }
  }

  return {
    theme,
    rules: normRules,
    candidates: results
  }
}
