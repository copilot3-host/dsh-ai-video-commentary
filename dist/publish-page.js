// Dedicated 4-platform multi-account Publish Page (DUAN-13 / DUAN-15 / DUAN-20 / DUAN-17 Scheme A).
// Reuses the existing React runtime passed in by dist/app.js and follows Scheme A (分步向导) light blue-white design.

(function () {
  const ROLE_LABELS = {
    main_starmap: '主号 · 星图版',
    alias_promo: '小号 · 别名版',
    normal: '普通版'
  };

  const PROMO_LABELS = {
    starmap: '星图任务挂载',
    alias: '别名推广（无站外同步）',
    none: '站内合规发布'
  };

  const RECEIPT_STATE_META = {
    draft: { text: '草稿', cls: 'info' },
    awaiting_confirmation: { text: '待确认', cls: 'warn' },
    submitted: { text: '已提交', cls: 'info' },
    under_review: { text: '审核中', cls: 'info' },
    published: { text: '已发布', cls: 'ok' },
    failed: { text: '失败', cls: 'bad' },
    unknown: { text: '未知状态', cls: 'warn' }
  };

  const AUTH_META = {
    logged_in: { text: '已登录', cls: 'ok' },
    sandbox_logged_in: { text: '沙箱已登录', cls: 'ok' },
    unauthorized: { text: '未授权', cls: 'muted' },
    expired: { text: '登录过期', cls: 'bad' },
    identity_mismatch: { text: '身份不匹配', cls: 'bad' },
    needs_verification: { text: '待本人验证', cls: 'warn' }
  };

  const STATUS_META = {
    queued: { text: '排队中', cls: 'muted' },
    running: { text: '执行中', cls: 'info' },
    draft: { text: '草稿已保存', cls: 'info' },
    filled_awaiting_submit: { text: '待确认（已填表）', cls: 'warn' },
    awaiting_confirmation: { text: '待确认', cls: 'warn' },
    submitted: { text: '已提交', cls: 'info' },
    under_review: { text: '审核中', cls: 'info' },
    published: { text: '已完成（回执已验）', cls: 'ok' },
    commented_not_pinned: { text: '已评论，未置顶', cls: 'warn' },
    comment_failed: { text: '已发布，评论失败', cls: 'bad' },
    comment_unverified: { text: '评论状态不明（须查询）', cls: 'warn' },
    pin_unverified: { text: '置顶状态不明（须查询）', cls: 'warn' },
    submitted_unverified: { text: '状态待核实（非必然失败，请先查重/补查）', cls: 'warn' },
    unknown: { text: '未知状态（请先查重/补查）', cls: 'warn' },
    needs_manual_verification: { text: '待本人验证（未失败，请先核查状态）', cls: 'warn' },
    qualification_missing: { text: '待确认（资质/权限缺失）', cls: 'warn' },
    not_integrated: { text: '平台未接入', cls: 'muted' },
    failed: { text: '失败', cls: 'bad' },
    login_expired: { text: '失败（登录过期）', cls: 'bad' },
    identity_mismatch: { text: '失败（切错号已拦截）', cls: 'bad' },
    starmap_attach_failed: { text: '失败（星图挂载拦截）', cls: 'bad' },
    cancelled: { text: '已取消', cls: 'muted' },
    interrupted: { text: '重启中断待恢复', cls: 'warn' },
    skipped_duplicate: { text: '去重已跳过', cls: 'muted' }
  };

  const COMMENT_STEP_META = {
    not_applicable: { text: '不适用', cls: 'muted' },
    pending: { text: '待执行', cls: 'muted' },
    running: { text: '评论中', cls: 'info' },
    blocked_by_rule: { text: '规则禁止', cls: 'warn' },
    manual_only: { text: '仅支持手动', cls: 'info' },
    waiting_publish_confirm: { text: '未满足发布条件（不评论）', cls: 'warn' },
    commented: { text: '已评论', cls: 'ok' },
    unknown: { text: '状态不明（须查询）', cls: 'warn' },
    failed: { text: '评论失败', cls: 'bad' },
    cancelled: { text: '已取消', cls: 'muted' }
  };

  const COLLECTION_STEP_META = {
    not_applicable: { text: '不适用', cls: 'muted' },
    pending: { text: '待归入合集', cls: 'muted' },
    selected: { text: '已归入合集', cls: 'ok' },
    manual_create_needed: { text: '待合集管理创建', cls: 'warn' },
    skipped: { text: '未启用', cls: 'muted' }
  };

  const DEFAULT_TRAFFIC_IMAGES = [
    { id: 'hongguo-sticker-1', name: '萌娃指路款', styleTag: '视频同款萌系', relativeUrl: 'assets/traffic-images/hongguo-sticker-1.png' },
    { id: 'hongguo-sticker-2', name: '橘猫举牌款', styleTag: '软萌吸睛', relativeUrl: 'assets/traffic-images/hongguo-sticker-2.png' },
    { id: 'hongguo-sticker-3', name: '柴犬安利款', styleTag: '元气比赞', relativeUrl: 'assets/traffic-images/hongguo-sticker-3.png' },
    { id: 'hongguo-sticker-4', name: '兔兔追剧款', styleTag: '温馨追剧', relativeUrl: 'assets/traffic-images/hongguo-sticker-4.png' },
    { id: 'hongguo-sticker-5', name: '熊猫吃瓜款', styleTag: '搞笑种草', relativeUrl: 'assets/traffic-images/hongguo-sticker-5.png' }
  ];

  const TRAFFIC_TEXT_PRESETS = {
    homophone: {
      id: 'homophone',
      label: '谐音/表情拆字版（防吞）',
      lines: ['红🌹🌹🌹', '🍎🌹🌹🌹', '短🌹🌹🌹', '剧🌹🌹🌹']
    },
    plain: {
      id: 'plain',
      label: '纯单字+小花版',
      lines: ['红🌹🌹🌹', '果🌹🌹🌹', '短🌹🌹🌹', '剧🌹🌹🌹']
    }
  };

  const TRAFFIC_ACROSTIC_PRESETS = {
    poetic: {
      id: 'poetic',
      label: '追剧诗意版（竖读红果短剧）',
      text: '🌹藏头诗🌹\n🌹红尘好剧竖着读🌹\n🌹果然精彩停不下🌹\n🌹短剧反转真过瘾🌹\n🌹剧情高能直冲结局🌹'
    },
    classic: {
      id: 'classic',
      label: '教学视频同款直白版',
      text: '🌹藏头诗🌹\n🌹红聪明的人都是竖着读🌹\n🌹果聪明的人都是竖着读🌹\n🌹短聪明的人都是竖着读🌹\n🌹剧聪明的人都是竖着读🌹'
    }
  };

  const DIRECTIVE_TOPIC_RE = /(?:^来.+看$|去.+看|去.+搜|打开.+搜|来.+搜|看全集|搜别名|搜索)/i;

  function makeDefaultTrafficState(aliasName) {
    const clean = String(aliasName || '').replace(/[《》]/g, '').trim();
    return {
      collection: {
        enabled: true,
        name: clean,
        description: clean ? `《${clean}》精彩合集，持续更新中` : ''
      },
      comment: {
        enabled: true,
        pinEnabled: true,
        keywordText: clean ? `${clean}🌹` : '',
        methods: {
          text: true,
          image: false,
          acrostic: false
        },
        textStyle: 'homophone',
        textRepliesText: TRAFFIC_TEXT_PRESETS.homophone.lines.join('\n'),
        imageId: DEFAULT_TRAFFIC_IMAGES[0].id,
        acrosticPreset: 'poetic',
        acrosticText: TRAFFIC_ACROSTIC_PRESETS.poetic.text
      },
      titleTopic: {
        enabled: true,
        topic: '红果短剧'
      }
    };
  }

  function summarizeTrafficState(st, imagesList) {
    const parts = [];
    if (st?.collection?.enabled) parts.push('合集引流');
    const m = st?.comment?.methods || {};
    if (st?.comment?.enabled) {
      const subs = [];
      if (m.text) subs.push('文字引流');
      if (m.image) {
        const img = (imagesList || DEFAULT_TRAFFIC_IMAGES).find((x) => x.id === st.comment.imageId) || DEFAULT_TRAFFIC_IMAGES[0];
        subs.push(`图片(${img.name})`);
      }
      if (m.acrostic) subs.push('藏头诗');
      if (subs.length) parts.push(`评论区[${subs.join('+')}]`);
    }
    if (st?.titleTopic?.enabled) {
      const tag = String(st.titleTopic.topic || '红果短剧').replace(/^#+/, '').trim() || '红果短剧';
      parts.push(`标题引流(#${tag})`);
    }
    return parts.length ? parts.join(' + ') : '未勾选引流项';
  }

  // Platform-specific alias publish content helpers (mirrors lib/publish-content.js for live preview).
  const CONTENT_CATEGORY_TAG_MAP = {
    家庭伦理: '家庭伦理短剧', 家长里短: '家长里短', 乡村: '乡村短剧', 群像: '群像短剧',
    都市: '都市短剧', 古装: '古装短剧', 甜宠: '甜宠短剧', 逆袭: '逆袭短剧',
    复仇: '复仇短剧', 虐恋: '虐恋短剧', 悬疑: '悬疑短剧', 穿越: '穿越短剧',
    重生: '重生短剧', 战神: '战神短剧', 玄幻: '玄幻短剧', 言情: '言情短剧',
    霸总: '霸总短剧', 神医: '神医短剧', 萌宝: '萌宝短剧', 年代: '年代短剧',
    职场: '职场短剧', 婆媳: '婆媳关系', 婆媳关系: '婆媳关系', 智斗婆婆: '智斗婆婆',
    修仙: '修仙', 仙侠: '修仙', 鬼怪: '恐怖故事', 恐怖: '恐怖故事', 惊悚: '恐怖故事',
    灵异: '恐怖故事', 民间故事: '民间故事', 民间: '民间故事', 漫剧: '漫剧'
  };
  const CONTENT_CATEGORY_SKIP = new Set(['短剧', '剧情', '电视剧', '短视频', '其他', '全部']);

  function cleanAliasForContent(raw) {
    return String(raw || '').replace(/[《》]/g, '').trim().slice(0, 40);
  }

  function buildCategoryDramaTagsState(categories, limit) {
    const list = Array.isArray(categories) ? categories : String(categories || '').split(/[|｜,，、/\s]+/);
    const out = [];
    const seen = new Set();
    for (const raw of list) {
      const cat = String(raw || '').replace(/^#+/, '').trim();
      if (!cat || CONTENT_CATEGORY_SKIP.has(cat)) continue;
      let tag = CONTENT_CATEGORY_TAG_MAP[cat] || '';
      if (!tag) {
        if (/短剧|剧$/.test(cat)) tag = cat;
        else if (cat.length >= 2 && cat.length <= 6) tag = `${cat}短剧`;
      }
      if (!tag) continue;
      const key = tag.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(tag);
      if (out.length >= (limit || 3)) break;
    }
    return out;
  }

  function dedupeTagListState(list) {
    const out = [];
    const seen = new Set();
    for (const raw of list) {
      const tag = String(raw || '').replace(/^#+/, '').trim();
      if (!tag) continue;
      const key = tag.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(tag);
    }
    return out;
  }

  function buildDouyinAliasContentState(aliasName, categories) {
    const alias = cleanAliasForContent(aliasName);
    const title = alias ? `《${alias}》` : '';
    const tags = dedupeTagListState(['红果短剧', '短剧', '短剧推荐', ...buildCategoryDramaTagsState(categories, 3)]);
    const tagsText = tags.map((t) => `#${t}`).join(' ');
    return { scheme: 'douyin_alias', platform: 'douyin', aliasName: alias, title, shortTitle: title, description: tagsText, hashtags: tags, tagsText };
  }

  function buildChannelsShortTitleState(aliasName) {
    const alias = cleanAliasForContent(aliasName);
    if (!alias) return '';
    let chars = [...alias];
    let title = `《${chars.join('')}》`;
    if ([...title].length > 16) {
      chars = chars.slice(0, 14);
      title = `《${chars.join('')}》`;
    }
    if ([...title].length < 6) title = `${title}短剧`;
    return [...title].slice(0, 16).join('');
  }

  function buildChannelsAliasContentState(aliasName, hook, categories) {
    const alias = cleanAliasForContent(aliasName);
    const shortTitle = buildChannelsShortTitleState(alias);
    const hookClean = String(hook || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    const declClean = '商业推广 · 内容由AI辅助生成';
    const tags = dedupeTagListState(['短剧', '短剧推荐', ...buildCategoryDramaTagsState(categories, 3)]).filter((t) => !/红果|番茄/.test(t));
    const tagsText = tags.map((t) => `#${t}`).join(' ');
    const lines = [];
    if (alias) lines.push(hookClean ? `《${alias}》 ${hookClean}` : `《${alias}》`);
    else if (hookClean) lines.push(hookClean);
    if (declClean) lines.push(declClean);
    if (tagsText) lines.push(tagsText);
    return { scheme: 'channels_alias', platform: 'channels', aliasName: alias, title: shortTitle, shortTitle, description: lines.join('\n').slice(0, 900), hashtags: tags, tagsText, hook: hookClean, declaration: declClean };
  }

  const PIN_STEP_META = {
    not_applicable: { text: '不适用', cls: 'muted' },
    pending: { text: '待执行', cls: 'muted' },
    running: { text: '置顶核验中', cls: 'info' },
    blocked_by_rule: { text: '规则禁止', cls: 'warn' },
    manual_only: { text: '仅支持手动', cls: 'info' },
    waiting_comment: { text: '等待评论完成', cls: 'muted' },
    pinned_verified: { text: '已置顶（已核验）', cls: 'ok' },
    commented_not_pinned: { text: '已评论，未置顶', cls: 'warn' },
    existing_pin_preserved: { text: '已评论，未置顶（保留已有置顶）', cls: 'warn' },
    unknown: { text: '状态不明（须查询）', cls: 'warn' },
    failed: { text: '置顶失败', cls: 'bad' },
    cancelled: { text: '已取消', cls: 'muted' }
  };

  const STAGE_LABELS = {
    queued: '等待队列',
    preflight: '发布前预检',
    opening_page: '打开官方网页',
    checking_login: '校验登录态',
    verifying_identity: '核验账号身份',
    uploading: '上传成片',
    filling_form: '填写表单/声明',
    attaching_task: '挂载推广任务',
    manual_starmap: '等待手动选择星图任务',
    ready_for_manual_submit: '已填表停在发布前',
    submitting: '提交官方发布',
    verifying_receipt: '核验成功回执',
    commenting: '发表号主评论',
    pinning: '置顶评论',
    verifying_pin: '回读核验置顶',
    done: '已完成',
    stopped: '已停止'
  };

  const RETRYABLE_SET = new Set([
    'failed', 'login_expired', 'identity_mismatch', 'starmap_attach_failed', 'qualification_missing',
    'cancelled', 'interrupted', 'filled_awaiting_submit', 'awaiting_confirmation', 'needs_manual_verification',
    'submitted_unverified', 'unknown', 'comment_failed', 'commented_not_pinned', 'comment_unverified', 'pin_unverified'
  ]);

  const EDITION_LABELS = {
    standard: '普通版',
    starmap: '星图版',
    alias: '别名版'
  };

  const PLAT_NAMES = {
    douyin: '抖音',
    channels: '微信视频号',
    kuaishou: '快手',
    xiaohongshu: '小红书'
  };

  const AUTO_OPEN_STORAGE_KEY = 'aiv_duan21_auto_opened_batches_v1';

  const RECORD_STATUS_BADGE = {
    published: { text: '已发布', cls: 'ok' },
    under_review: { text: '审核中（非已发布）', cls: 'info' },
    submitted: { text: '已提交待核验', cls: 'warn' },
    unknown: { text: '待核验（未知）', cls: 'warn' },
    draft: { text: '草稿（未发布）', cls: 'muted' },
    awaiting_confirmation: { text: '仅填表（未发布）', cls: 'muted' },
    failed: { text: '失败（未发布）', cls: 'bad' },
    cancelled: { text: '已取消（未发布）', cls: 'muted' },
    interrupted: { text: '中断（未发布）', cls: 'warn' },
    skipped_duplicate: { text: '去重跳过', cls: 'muted' },
    simulated: { text: '模拟（非真实发文）', cls: 'muted' },
    not_integrated: { text: '未接入', cls: 'muted' }
  };

  function ensureRecordsStyles() {
    if (typeof document === 'undefined') return;
    if (document.getElementById('duan21-pubrec-styles')) return;
    const style = document.createElement('style');
    style.id = 'duan21-pubrec-styles';
    style.textContent = `
      .pubrec-entry-bar {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        flex-wrap: wrap;
        padding: 10px 14px;
        margin-bottom: 12px;
        border-radius: 12px;
        background: linear-gradient(90deg, #eff6ff 0%, #f8fbff 100%);
        border: 1px solid #bfdbfe;
      }
      .pubrec-entry-meta {
        display: flex;
        align-items: center;
        gap: 10px;
        flex-wrap: wrap;
        font-size: 13px;
        color: #1e3a8a;
      }
      .pubrec-page {
        display: flex;
        flex-direction: column;
        gap: 14px;
        color: #0f172a;
      }
      .pubrec-head {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        flex-wrap: wrap;
        padding: 14px 16px;
        border-radius: 14px;
        background: #ffffff;
        border: 1px solid #dbeafe;
        box-shadow: 0 2px 10px rgba(37, 99, 235, 0.05);
      }
      .pubrec-head-left {
        display: flex;
        align-items: center;
        gap: 12px;
        flex-wrap: wrap;
      }
      .pubrec-title {
        margin: 0;
        font-size: 18px;
        font-weight: 700;
        color: #0f172a;
      }
      .pubrec-sub {
        font-size: 12px;
        color: #475569;
        margin-top: 2px;
      }
      .pubrec-actions {
        display: flex;
        align-items: center;
        gap: 8px;
        flex-wrap: wrap;
      }
      .pubrec-banner {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 12px;
        padding: 10px 14px;
        border-radius: 10px;
        background: #ecfdf5;
        border: 1px solid #86efac;
        color: #14532d;
        font-size: 13px;
      }
      .pubrec-kpis {
        display: grid;
        grid-template-columns: repeat(4, minmax(0, 1fr));
        gap: 10px;
      }
      @media (max-width: 900px) {
        .pubrec-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      }
      .pubrec-kpi {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 12px;
        padding: 12px 14px;
      }
      .pubrec-kpi-label {
        font-size: 12px;
        color: #64748b;
        margin-bottom: 4px;
      }
      .pubrec-kpi-val {
        font-size: 20px;
        font-weight: 700;
        font-variant-numeric: tabular-nums;
        color: #0f172a;
      }
      .pubrec-kpi-val.ok { color: #15803d; }
      .pubrec-kpi-val.warn { color: #b45309; }
      .pubrec-kpi-val.info { color: #1d4ed8; }
      .pubrec-kpi-sub {
        font-size: 11px;
        color: #64748b;
        margin-top: 2px;
      }
      .pubrec-filters {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        flex-wrap: wrap;
        padding: 12px 14px;
        border-radius: 12px;
        background: #ffffff;
        border: 1px solid #e2e8f0;
      }
      .pubrec-filter-group {
        display: flex;
        align-items: center;
        gap: 6px;
        flex-wrap: wrap;
      }
      .pubrec-pill {
        border: 1px solid #cbd5e1;
        background: #f8fafc;
        color: #334155;
        padding: 5px 11px;
        border-radius: 999px;
        font-size: 12px;
        cursor: pointer;
        transition: all .15s;
      }
      .pubrec-pill:hover { border-color: #60a5fa; color: #1d4ed8; }
      .pubrec-pill.on {
        background: #2563eb;
        border-color: #2563eb;
        color: #ffffff;
        font-weight: 600;
      }
      .pubrec-select, .pubrec-search {
        height: 32px;
        padding: 0 10px;
        border: 1px solid #cbd5e1;
        border-radius: 8px;
        background: #ffffff;
        color: #0f172a;
        font-size: 12px;
      }
      .pubrec-batch-card {
        background: #ffffff;
        border: 1px solid #dbeafe;
        border-radius: 14px;
        overflow: hidden;
        box-shadow: 0 1px 6px rgba(15, 23, 42, 0.04);
      }
      .pubrec-batch-head {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
        flex-wrap: wrap;
        padding: 10px 14px;
        background: #f8fbff;
        border-bottom: 1px solid #e2e8f0;
        font-size: 13px;
      }
      .pubrec-table-wrap {
        width: 100%;
        overflow-x: auto;
      }
      .pubrec-table {
        width: 100%;
        border-collapse: collapse;
        font-size: 13px;
      }
      .pubrec-table th {
        text-align: left;
        padding: 9px 12px;
        font-size: 12px;
        font-weight: 600;
        color: #475569;
        background: #f8fafc;
        border-bottom: 1px solid #e2e8f0;
        white-space: nowrap;
      }
      .pubrec-table td {
        padding: 11px 12px;
        border-bottom: 1px solid #f1f5f9;
        vertical-align: top;
      }
      .pubrec-table tr:last-child td { border-bottom: none; }
      .pubrec-table tr.pubrec-row-nonpub { background: #fafbfd; }
      .pubrec-date-val {
        font-weight: 700;
        font-variant-numeric: tabular-nums;
        color: #0f172a;
        font-size: 13px;
      }
      .pubrec-date-sub {
        font-size: 11px;
        color: #64748b;
        margin-top: 2px;
      }
      .pubrec-url-box {
        display: inline-block;
        max-width: 340px;
        word-break: break-all;
        font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
        font-size: 12px;
        color: #1d4ed8;
        background: #eff6ff;
        border: 1px solid #bfdbfe;
        border-radius: 6px;
        padding: 4px 8px;
        user-select: all;
      }
      .pubrec-pending-box {
        display: flex;
        flex-direction: column;
        align-items: flex-start;
        gap: 4px;
      }
      .pubrec-reason {
        font-size: 11px;
        color: #64748b;
        line-height: 1.45;
        max-width: 320px;
      }
      .pubrec-followup-tag {
        display: inline-block;
        margin-top: 4px;
        padding: 2px 7px;
        border-radius: 6px;
        font-size: 11px;
        background: #fef3c7;
        color: #92400e;
        border: 1px solid #fde68a;
      }
      .pubrec-copy-btn {
        border: 1px solid #cbd5e1;
        background: #ffffff;
        color: #1e293b;
        border-radius: 6px;
        padding: 3px 8px;
        font-size: 11px;
        cursor: pointer;
        white-space: nowrap;
      }
      .pubrec-copy-btn:hover:not(:disabled) {
        border-color: #2563eb;
        color: #2563eb;
        background: #eff6ff;
      }
      .pubrec-copy-btn.copied {
        border-color: #16a34a;
        color: #15803d;
        background: #f0fdf4;
      }
      .pubrec-copy-btn:disabled {
        opacity: 0.5;
        cursor: not-allowed;
      }
      .pubrec-row-acts {
        display: flex;
        flex-direction: column;
        gap: 6px;
        align-items: flex-start;
      }
      .pubrec-manual-ta {
        width: 100%;
        min-height: 140px;
        padding: 10px;
        font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
        font-size: 12px;
        border: 1px solid #93c5fd;
        border-radius: 8px;
        background: #f8fafc;
        color: #0f172a;
        box-sizing: border-box;
      }
    `;
    document.head.appendChild(style);
  }

  function readAutoOpenedMap() {
    try {
      const raw = window.localStorage.getItem(AUTO_OPEN_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch {
      return {};
    }
  }

  function markBatchAutoOpened(jobId, marker) {
    try {
      const map = readAutoOpenedMap();
      map[jobId] = marker;
      window.localStorage.setItem(AUTO_OPEN_STORAGE_KEY, JSON.stringify(map));
    } catch {
      // ignore storage quota errors
    }
  }

  const PUBLISH_OPTIONS_STORAGE_PREFIX = 'aiv.publish.options.v1.';

  function readPublishOptions(projectId) {
    if (!projectId) return null;
    try {
      const raw = window.localStorage.getItem(PUBLISH_OPTIONS_STORAGE_PREFIX + projectId);
      const parsed = raw ? JSON.parse(raw) : null;
      return parsed && typeof parsed === 'object' ? parsed : null;
    } catch {
      return null;
    }
  }

  function writePublishOptions(projectId, payload) {
    if (!projectId) return false;
    try {
      window.localStorage.setItem(PUBLISH_OPTIONS_STORAGE_PREFIX + projectId, JSON.stringify(payload));
      return true;
    } catch {
      return false;
    }
  }

  function mergeTrafficState(defaults, saved) {
    if (!saved || typeof saved !== 'object') return defaults;
    const methods = saved.comment && saved.comment.methods && typeof saved.comment.methods === 'object'
      ? { ...defaults.comment.methods, ...saved.comment.methods }
      : defaults.comment.methods;
    return {
      ...defaults,
      ...saved,
      collection: { ...defaults.collection, ...(saved.collection && typeof saved.collection === 'object' ? saved.collection : {}) },
      comment: { ...defaults.comment, ...(saved.comment && typeof saved.comment === 'object' ? saved.comment : {}), methods },
      titleTopic: { ...defaults.titleTopic, ...(saved.titleTopic && typeof saved.titleTopic === 'object' ? saved.titleTopic : {}) }
    };
  }

  function cleanTsvCell(v) {
    return String(v == null ? '' : v).replace(/[\r\n\t]+/g, ' ').trim();
  }

  function formatRecordRowCopy(rec) {
    const dateVal = rec.dateStatus === 'verified' ? rec.publishedDate : '待获取';
    const urlVal = rec.shareUrlStatus === 'verified' ? rec.shareUrl : '待获取';
    return [
      cleanTsvCell(rec.projectName || rec.projectId),
      cleanTsvCell(rec.platformName || PLAT_NAMES[rec.platform] || rec.platform),
      cleanTsvCell(rec.accountLabel),
      cleanTsvCell(rec.title),
      cleanTsvCell(dateVal),
      cleanTsvCell(urlVal)
    ].join('\t');
  }

  function formatRecordsBatchTsv(list) {
    const header = ['项目', '批次', '平台', '账号', '作品标题', '发文日期(北京时间)', '作品分享链接', '状态'].join('\t');
    const lines = [header];
    for (const r of list || []) {
      const dateVal = r.dateStatus === 'verified' ? r.publishedDate : (r.isPublished ? '待获取' : '—');
      const urlVal = r.shareUrlStatus === 'verified' ? r.shareUrl : (r.isPublished ? '待获取' : '—');
      const statusText = r.followupNote ? `${r.recordStatusLabel}（${r.followupNote}）` : r.recordStatusLabel;
      lines.push([
        cleanTsvCell(r.projectName || r.projectId),
        cleanTsvCell(r.jobId),
        cleanTsvCell(r.platformName || PLAT_NAMES[r.platform] || r.platform),
        cleanTsvCell(r.accountLabel),
        cleanTsvCell(r.title),
        cleanTsvCell(dateVal),
        cleanTsvCell(urlVal),
        cleanTsvCell(statusText)
      ].join('\t'));
    }
    return lines.join('\n');
  }

  function fallbackDeriveRecord(job, item) {
    if (item && item.publishRecord && typeof item.publishRecord === 'object' && item.publishRecord.recordStatus) {
      return item.publishRecord;
    }
    const isSimulated = Boolean(job?.dryRun || item?.receipt?.simulated);
    const pubState = item?.steps?.publish?.state || item?.receipt?.receiptState || item?.status;
    const isPublished = !isSimulated && (item?.status === 'published' || (['comment_failed', 'commented_not_pinned', 'comment_unverified', 'pin_unverified'].includes(item?.status) && pubState === 'published'));
    const recordStatus = isSimulated ? 'simulated' : (isPublished ? 'published' : (item?.status === 'under_review' ? 'under_review' : (item?.status === 'draft' ? 'draft' : (item?.status === 'filled_awaiting_submit' ? 'awaiting_confirmation' : 'failed'))));
    return {
      recordKey: `${job?.id || ''}:${item?.itemId || ''}`,
      jobId: job?.id || '',
      itemId: item?.itemId || '',
      projectId: job?.projectId || '',
      projectName: job?.projectName || '',
      platform: item?.platform || '',
      platformName: item?.platformName || PLAT_NAMES[item?.platform] || item?.platform || '',
      accountId: item?.accountId || '',
      accountLabel: item?.accountLabel || '',
      verifiedIdentity: item?.verifiedIdentity || '',
      expectedIdentity: item?.expectedIdentity || '',
      edition: item?.edition || 'standard',
      editionLabel: item?.editionLabel || '',
      title: item?.title || '',
      isSimulated,
      isPublished,
      recordStatus,
      recordStatusLabel: (RECORD_STATUS_BADGE[recordStatus] || {}).text || recordStatus,
      canLookup: !isSimulated && (isPublished || recordStatus === 'under_review' || recordStatus === 'submitted' || recordStatus === 'unknown'),
      postId: item?.steps?.publish?.postId || item?.receipt?.postId || '',
      publishedAt: '',
      publishedDate: '',
      publishedTimeText: '',
      dateStatus: isPublished ? 'pending' : 'not_applicable',
      dateReason: isPublished ? '尚未从平台读取实际发文日期，请点击「补查记录」' : '作品未发布',
      shareUrl: '',
      shareUrlStatus: isPublished ? 'pending' : 'not_applicable',
      shareUrlReason: isPublished ? '尚未从平台读取作品分享链接，请点击「补查记录」' : '作品未发布',
      followupNote: '',
      batchCreatedAt: job?.createdAt || '',
      batchFinishedAt: job?.finishedAt || ''
    };
  }

  function dedupeRecordsForView(records) {
    const byWork = new Map();
    const out = [];
    const score = (r) => (r.isPublished ? 100 : 0) + (r.shareUrlStatus === 'verified' ? 40 : 0) + (r.dateStatus === 'verified' ? 20 : 0) + (r.postId ? 10 : 0);
    for (const r of records || []) {
      if (r.recordStatus === 'skipped_duplicate') continue;
      if (r.isPublished && r.postId) {
        const key = `${r.platform}:${r.accountId}:${r.postId}`;
        const prevIdx = byWork.get(key);
        if (prevIdx !== undefined) {
          if (score(r) > score(out[prevIdx])) out[prevIdx] = r;
          continue;
        }
        byWork.set(key, out.length);
      }
      out.push(r);
    }
    return out;
  }

  function fmtBytes(bytes) {
    const n = Number(bytes) || 0;
    if (!n) return '—';
    if (n >= 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + ' MB';
    return Math.round(n / 1024) + ' KB';
  }

  function PublishPage(props) {
    const React = props.React;
    const h = React.createElement;
    const { useState, useEffect, useMemo, useCallback, useRef } = React;
    const {
      api,
      artifactUrl,
      project,
      projects,
      onSelectProject,
      notify,
      fail,
      onLegacyDouyinFill
    } = props;

    useEffect(() => {
      ensureRecordsStyles();
    }, []);

    const [platforms, setPlatforms] = useState([]);
    const [accounts, setAccounts] = useState([]);
    const [bundle, setBundle] = useState(null);
    const [bundleError, setBundleError] = useState('');
    const [jobs, setJobs] = useState([]);
    const [allHistoryJobs, setAllHistoryJobs] = useState([]);
    const [loading, setLoading] = useState(false);

    // Independent Publish Records page state (DUAN-21)
    const [activeView, setActiveView] = useState('publish'); // 'publish' | 'records'
    const [recordsScope, setRecordsScope] = useState('all'); // 'current' | 'all'
    const [recordsBatchFilter, setRecordsBatchFilter] = useState('all');
    const [recordsPlatFilter, setRecordsPlatFilter] = useState('all');
    const [recordsStatusFilter, setRecordsStatusFilter] = useState('all'); // 'all' | 'published' | 'missing'
    const [recordsSearch, setRecordsSearch] = useState('');
    const [selectedRecordKeys, setSelectedRecordKeys] = useState({});
    const [busyLookupKeys, setBusyLookupKeys] = useState({});
    const [copiedKey, setCopiedKey] = useState('');
    const [autoJumpBanner, setAutoJumpBanner] = useState('');
    const [manualCopyModal, setManualCopyModal] = useState(null);
    const manualCopyTextareaRef = useRef(null);
    const watchedRunningJobsRef = useRef(new Set());
    const autoOpenedMemRef = useRef(readAutoOpenedMap());

    // Filter & expand state for Scheme A account list
    const [platFilter, setPlatFilter] = useState('all');
    const [expandedAccs, setExpandedAccs] = useState({});
    const [editingInlineTitle, setEditingInlineTitle] = useState(false);
    const [editingInlineComment, setEditingInlineComment] = useState(false);

    // Editable global publish metadata
    const [title, setTitle] = useState('');
    const [description, setDescription] = useState('');
    const [hashtagsText, setHashtagsText] = useState('');
    const [coverSource, setCoverSource] = useState('video_frame'); // 'video_frame' | 'fanqie_poster' | 'local_file'
    const [localCover, setLocalCover] = useState(null);
    const [localCoverBusy, setLocalCoverBusy] = useState(false);
    const localCoverInputRef = useRef(null);
    const [mode, setMode] = useState('fill');
    const [dryRun, setDryRun] = useState(false);
    const [allowDuplicate, setAllowDuplicate] = useState(false);

    // Per-account selection & per-target overrides
    const [selectedIds, setSelectedIds] = useState([]);
    const [targetOverrides, setTargetOverrides] = useState({});

    // Add / Edit account modal
    const [accountModal, setAccountModal] = useState(null);

    // Pre-publish confirmation modal
    const [confirmPlan, setConfirmPlan] = useState(null);
    const [confirmChecked, setConfirmChecked] = useState(false);
    const [submitting, setSubmitting] = useState(false);

    // Expanded logs per itemId
    const [openLogs, setOpenLogs] = useState({});
    const [dupChecked, setDupChecked] = useState({});
    const [busyAccountId, setBusyAccountId] = useState('');
    const [previewEdition, setPreviewEdition] = useState('standard');

    // Overhauled multi-select traffic options (DUAN-12):
    // Default = 合集引流 + 评论区文字引流 + 标题引流
    const [trafficImages, setTrafficImages] = useState(DEFAULT_TRAFFIC_IMAGES);
    const [trafficState, setTrafficState] = useState(() => makeDefaultTrafficState(''));
    const [previewTrafficImg, setPreviewTrafficImg] = useState(null);
    const trafficDirtyRef = useRef({ colName: false, colDesc: false, keyword: false });

    const activeProjectId = project?.id || '';
    const [optionsHydratedFor, setOptionsHydratedFor] = useState('');

    // 发布选项持久化：勾选账号、逐号参数（含星图任务关键词等）、引流选项、发布模式；
    // 离开/刷新页面或重新打开项目后自动恢复，发布前也会再保存一次。
    useEffect(() => {
      if (!activeProjectId) {
        setOptionsHydratedFor('');
        return;
      }
      const saved = readPublishOptions(activeProjectId) || {};
      setSelectedIds(Array.isArray(saved.selectedIds) ? saved.selectedIds.filter((id) => typeof id === 'string') : []);
      setTargetOverrides(saved.targetOverrides && typeof saved.targetOverrides === 'object' ? saved.targetOverrides : {});
      const defaultTraffic = makeDefaultTrafficState('');
      const savedTraffic = saved.trafficState && typeof saved.trafficState === 'object'
        ? mergeTrafficState(defaultTraffic, saved.trafficState)
        : defaultTraffic;
      setTrafficState(savedTraffic);
      const dirtySaved = saved.trafficDirty && typeof saved.trafficDirty === 'object' ? saved.trafficDirty : {};
      trafficDirtyRef.current = {
        colName: !!dirtySaved.colName,
        colDesc: !!dirtySaved.colDesc,
        keyword: !!dirtySaved.keyword
      };
      if (typeof saved.mode === 'string') setMode(saved.mode);
      if (typeof saved.dryRun === 'boolean') setDryRun(saved.dryRun);
      if (typeof saved.allowDuplicate === 'boolean') setAllowDuplicate(saved.allowDuplicate);
      if (typeof saved.coverSource === 'string') setCoverSource(saved.coverSource);
      setOptionsHydratedFor(activeProjectId);
    }, [activeProjectId]);

    const persistPublishOptions = useCallback(() => {
      if (!activeProjectId) return;
      writePublishOptions(activeProjectId, {
        selectedIds,
        targetOverrides,
        trafficState,
        trafficDirty: { ...(trafficDirtyRef.current || {}) },
        mode,
        dryRun,
        allowDuplicate,
        coverSource,
        savedAt: new Date().toISOString()
      });
    }, [activeProjectId, selectedIds, targetOverrides, trafficState, mode, dryRun, allowDuplicate, coverSource]);

    useEffect(() => {
      if (!activeProjectId || optionsHydratedFor !== activeProjectId) return;
      persistPublishOptions();
    }, [activeProjectId, optionsHydratedFor, persistPublishOptions]);

    // Close modals with Escape key
    useEffect(() => {
      const onKey = (e) => {
        if (e.key === 'Escape') {
          if (previewTrafficImg) setPreviewTrafficImg(null);
          else if (manualCopyModal) setManualCopyModal(null);
          else if (confirmPlan) setConfirmPlan(null);
          else if (accountModal) setAccountModal(null);
        }
      };
      window.addEventListener('keydown', onKey);
      return () => window.removeEventListener('keydown', onKey);
    }, [previewTrafficImg, manualCopyModal, confirmPlan, accountModal]);

    useEffect(() => {
      let alive = true;
      api('/publish/traffic-options').then((res) => {
        if (!alive) return;
        if (Array.isArray(res?.images) && res.images.length) {
          setTrafficImages(res.images);
        }
      }).catch(() => {
        // Fallback to built-in 5-image catalog when running against minimal mock backends
      });
      return () => { alive = false; };
    }, [api]);

    useEffect(() => {
      if (manualCopyModal && manualCopyTextareaRef.current) {
        try {
          manualCopyTextareaRef.current.focus();
          manualCopyTextareaRef.current.select();
        } catch {
          // ignore
        }
      }
    }, [manualCopyModal]);

    const loadAccountsAndPlatforms = useCallback(async () => {
      try {
        const res = await api('/publish/accounts');
        setPlatforms(Array.isArray(res.platforms) ? res.platforms : []);
        const list = Array.isArray(res.accounts) ? res.accounts : [];
        setAccounts(list);
        // If all accounts are sandbox accounts and user hasn't toggled dryRun, default dryRun on for safety
        if (list.length > 0 && list.every((a) => a.sandbox)) {
          setDryRun(true);
        }
      } catch (err) {
        fail('加载发布账号失败：' + err.message);
      }
    }, [api, fail]);

    const loadBundle = useCallback(async (pid) => {
      if (!pid) {
        setBundle(null);
        setBundleError('');
        return;
      }
      setLoading(true);
      setBundleError('');
      try {
        const res = await api(`/publish/project-bundle/${encodeURIComponent(pid)}`);
        setBundle(res);
        setTitle(res.publishMeta?.title || res.project?.name || '');
        setDescription(res.publishMeta?.description || '');
        setHashtagsText((res.publishMeta?.hashtags || []).join(', '));
        setLocalCover(res.localCover && res.localCover.exists ? res.localCover : null);
        setCoverSource((prev) => (
          (prev === 'fanqie_poster' && !res.fanqiePoster?.exists)
          || (prev === 'local_file' && !res.localCover?.exists)
            ? 'video_frame'
            : prev
        ));
        const eds = res.editions || {};
        const detectedAlias = String(eds.alias?.meta?.aliasName || res.editionSettings?.aliasConfig?.aliasName || '').replace(/[《》]/g, '').trim();
        if (detectedAlias) {
          setTrafficState((prev) => ({
            ...prev,
            collection: {
              ...prev.collection,
              name: trafficDirtyRef.current.colName && prev.collection.name ? prev.collection.name : detectedAlias,
              description: trafficDirtyRef.current.colDesc && prev.collection.description ? prev.collection.description : `《${detectedAlias}》精彩合集，持续更新中`
            },
            comment: {
              ...prev.comment,
              keywordText: trafficDirtyRef.current.keyword && prev.comment.keywordText ? prev.comment.keywordText : `${detectedAlias}🌹`
            }
          }));
        }
        setPreviewEdition((prev) => {
          if (eds[prev]?.exists) return prev;
          if (eds.starmap?.exists) return 'starmap';
          if (eds.alias?.exists) return 'alias';
          return 'standard';
        });
      } catch (err) {
        setBundle(null);
        setBundleError(err.message || '加载项目发布信息失败');
      } finally {
        setLoading(false);
      }
    }, [api]);

    const loadAllHistoryJobs = useCallback(async () => {
      try {
        const res = await api('/publish/jobs');
        setAllHistoryJobs(Array.isArray(res.jobs) ? res.jobs : []);
      } catch {
        // ignore transient errors
      }
    }, [api]);

    const loadJobs = useCallback(async (pid) => {
      try {
        const q = pid ? `?projectId=${encodeURIComponent(pid)}` : '';
        const res = await api(`/publish/jobs${q}`);
        const list = Array.isArray(res.jobs) ? res.jobs : [];
        setJobs(list);
        if (!pid) {
          setAllHistoryJobs(list);
        } else {
          void loadAllHistoryJobs();
        }
      } catch {
        // ignore transient poll errors
      }
    }, [api, loadAllHistoryJobs]);

    // Auto-switch to independent Publish Records page ONCE when a watched batch finishes
    // with >= 1 real (non-simulated) published work. Never repeats on back/refresh/restart.
    useEffect(() => {
      const combined = activeProjectId ? jobs : allHistoryJobs;
      const watched = watchedRunningJobsRef.current;
      for (const j of combined) {
        if (j.status === 'running') {
          watched.add(j.id);
        }
      }
      for (const j of combined) {
        if (!watched.has(j.id)) continue;
        if (j.status === 'running') continue;
        watched.delete(j.id);
        const summary = j.recordSummary || {};
        const eligible = Boolean(summary.eligibleForAutoOpenRecords && !j.dryRun && Number(summary.realPublishedCount || 0) > 0);
        if (!eligible) continue;
        const marker = String(j.finishedAt || j.updatedAt || 'done');
        const persisted = readAutoOpenedMap();
        if (autoOpenedMemRef.current[j.id] === marker || persisted[j.id] === marker) {
          continue;
        }
        autoOpenedMemRef.current[j.id] = marker;
        markBatchAutoOpened(j.id, marker);
        setRecordsScope('all');
        setRecordsBatchFilter(j.id);
        setRecordsPlatFilter('all');
        setRecordsStatusFilter('all');
        setActiveView('records');
        setAutoJumpBanner(
          `发布批次 ${j.id}（${j.projectName || '当前项目'}）已结束，共有 ${summary.realPublishedCount} 条作品真实发出，已自动切换至「发文记录」页。`
        );
        void loadAllHistoryJobs();
        break;
      }
    }, [jobs, allHistoryJobs, activeProjectId, loadAllHistoryJobs]);

    useEffect(() => {
      void loadAccountsAndPlatforms();
    }, [loadAccountsAndPlatforms]);

    useEffect(() => {
      void loadBundle(activeProjectId);
      void loadJobs(activeProjectId);
      setConfirmPlan(null);
      setConfirmChecked(false);
    }, [activeProjectId, loadBundle, loadJobs]);

    const hasRunningJob = useMemo(() => jobs.some((j) => j.status === 'running'), [jobs]);

    useEffect(() => {
      if (!hasRunningJob) return undefined;
      const timer = setInterval(() => {
        void loadJobs(activeProjectId);
        void loadAccountsAndPlatforms();
      }, 1500);
      return () => clearInterval(timer);
    }, [hasRunningJob, activeProjectId, loadJobs, loadAccountsAndPlatforms]);

    const accountsByPlatform = useMemo(() => {
      const map = { douyin: [], channels: [], kuaishou: [], xiaohongshu: [] };
      for (const acc of accounts) {
        if (!map[acc.platform]) map[acc.platform] = [];
        map[acc.platform].push(acc);
      }
      return map;
    }, [accounts]);

    const platMap = useMemo(() => {
      const m = {};
      for (const p of platforms) m[p.id] = p;
      return m;
    }, [platforms]);

    const visibleAccounts = useMemo(() => {
      if (platFilter === 'all') return accounts;
      return accounts.filter((a) => a.platform === platFilter);
    }, [accounts, platFilter]);

    const toggleSelect = (id) => {
      setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
    };

    const selectVisibleAll = () => {
      const list = visibleAccounts.map((a) => a.id);
      setSelectedIds((prev) => Array.from(new Set([...prev, ...list])));
    };

    const clearSelection = () => {
      if (platFilter === 'all') {
        setSelectedIds([]);
      } else {
        const set = new Set(visibleAccounts.map((a) => a.id));
        setSelectedIds((prev) => prev.filter((id) => !set.has(id)));
      }
    };

    const setOverride = (accountId, patch) => {
      setTargetOverrides((prev) => ({
        ...prev,
        [accountId]: { ...(prev[accountId] || {}), ...patch }
      }));
    };

    const openAddModal = (platformId) => {
      const pid = platformId && platformId !== 'all' ? platformId : 'douyin';
      const isDouyin = pid === 'douyin';
      const existingCount = (accountsByPlatform[pid] || []).length;
      setAccountModal({
        isEdit: false,
        platform: pid,
        label: isDouyin && existingCount === 0 ? '抖音主号（星图）' : '',
        role: isDouyin ? (existingCount === 0 ? 'main_starmap' : 'alias_promo') : 'normal',
        expectedIdentity: '',
        starmapEligible: isDouyin && existingCount === 0,
        allowAutoSubmit: true,
        defaultPromotionType: isDouyin ? (existingCount === 0 ? 'starmap' : 'alias') : 'none',
        defaultTaskName: '',
        defaultTaskAuthorized: false,
        notes: '',
        sandbox: dryRun
      });
    };

    const openEditModal = (acc) => {
      setAccountModal({
        isEdit: true,
        id: acc.id,
        platform: acc.platform,
        label: acc.label,
        role: acc.role,
        expectedIdentity: acc.expectedIdentity || '',
        starmapEligible: !!acc.starmapEligible,
        allowAutoSubmit: acc.allowAutoSubmit !== false,
        defaultPromotionType: acc.defaultPromotionType || (acc.platform === 'douyin' ? 'alias' : 'none'),
        defaultTaskName: acc.defaultTaskName || '',
        defaultTaskAuthorized: !!acc.defaultTaskAuthorized,
        notes: acc.notes || '',
        sandbox: !!acc.sandbox
      });
    };

    const saveAccountModal = async () => {
      if (!accountModal) return;
      try {
        if (accountModal.isEdit) {
          await api(`/publish/accounts/${encodeURIComponent(accountModal.id)}`, {
            method: 'PUT',
            body: JSON.stringify(accountModal)
          });
          notify('账号配置已更新');
        } else {
          await api('/publish/accounts', {
            method: 'POST',
            body: JSON.stringify(accountModal)
          });
          notify('已新增隔离账号');
        }
        setAccountModal(null);
        await loadAccountsAndPlatforms();
      } catch (err) {
        fail('保存账号失败：' + err.message);
      }
    };

    const removeAccount = async (acc) => {
      const ok = window.confirm(
        `确认在本地解除账号「${acc.label}」的关联吗？\n\n注意：删除仅解除本地关联（不会删除平台账号，也不会影响历史成片或素材）。`
      );
      if (!ok) return;
      try {
        const res = await api(`/publish/accounts/${encodeURIComponent(acc.id)}?removeLocalSession=1`, {
          method: 'DELETE'
        });
        setSelectedIds((prev) => prev.filter((id) => id !== acc.id));
        notify(res.message || '已解除本地账号关联');
        await loadAccountsAndPlatforms();
      } catch (err) {
        fail('删除账号失败：' + err.message);
      }
    };

    const checkAuth = async (acc) => {
      setBusyAccountId(acc.id);
      try {
        const res = await api(`/publish/accounts/${encodeURIComponent(acc.id)}/auth-check`, {
          method: 'POST',
          body: JSON.stringify({ sandbox: !!acc.sandbox })
        });
        notify(`${acc.label}：${res.account?.lastAuthMessage || '检测完成'}`);
        await loadAccountsAndPlatforms();
      } catch (err) {
        fail('登录状态检测失败：' + err.message);
      } finally {
        setBusyAccountId('');
      }
    };

    const reauthorize = async (acc) => {
      setBusyAccountId(acc.id);
      try {
        notify(`正在为「${acc.label}」打开独立官方登录窗口，请本人扫码完成验证…`);
        const res = await api(`/publish/accounts/${encodeURIComponent(acc.id)}/reauthorize`, {
          method: 'POST',
          body: JSON.stringify({ sandbox: !!acc.sandbox })
        });
        notify(`${acc.label}：${res.account?.lastAuthMessage || '授权完成'}`);
        await loadAccountsAndPlatforms();
      } catch (err) {
        fail('重新授权失败：' + err.message);
      } finally {
        setBusyAccountId('');
      }
    };

    const seed4x4SandboxAccounts = async () => {
      try {
        const defs = [
          { platform: 'douyin', label: '抖音主号-3.4w星图', role: 'main_starmap', expectedIdentity: '主号星图达人', starmapEligible: true, defaultPromotionType: 'starmap', defaultTaskName: '星图官方短剧任务', defaultTaskAuthorized: true },
          { platform: 'douyin', label: '抖音小号-1', role: 'alias_promo', expectedIdentity: '抖音解说小号1', starmapEligible: false, defaultPromotionType: 'alias', defaultTaskName: '番茄入库别名A', defaultTaskAuthorized: true },
          { platform: 'douyin', label: '抖音小号-2', role: 'alias_promo', expectedIdentity: '抖音解说小号2', starmapEligible: false, defaultPromotionType: 'alias', defaultTaskName: '番茄入库别名B', defaultTaskAuthorized: true },
          { platform: 'douyin', label: '抖音小号-3', role: 'alias_promo', expectedIdentity: '抖音解说小号3', starmapEligible: false, defaultPromotionType: 'alias', defaultTaskName: '番茄入库别名C', defaultTaskAuthorized: true }
        ];
        for (const [pid, pname] of [['channels', '视频号'], ['kuaishou', '快手'], ['xiaohongshu', '小红书']]) {
          for (let i = 1; i <= 4; i += 1) {
            defs.push({
              platform: pid,
              label: `${pname}矩阵-${i}`,
              role: 'normal',
              expectedIdentity: `${pname}达人${i}`,
              starmapEligible: false,
              defaultPromotionType: 'none',
              defaultTaskName: '',
              defaultTaskAuthorized: true
            });
          }
        }
        let created = 0;
        for (const d of defs) {
          if (accounts.some((a) => a.platform === d.platform && a.label === d.label)) continue;
          await api('/publish/accounts', {
            method: 'POST',
            body: JSON.stringify({ ...d, sandbox: true, authStatus: 'sandbox_logged_in', notes: '沙箱演示账号' })
          });
          created += 1;
        }
        setDryRun(true);
        notify(`已生成 ${created} 个沙箱模拟账号（4 平台 × 4 账号，已切换至沙箱模拟模式）`);
        await loadAccountsAndPlatforms();
      } catch (err) {
        fail('生成模拟账号失败：' + err.message);
      }
    };

    const defaultEditionForAccount = (acc, promoType) => {
      const eds = bundle?.editions || {};
      if (promoType === 'starmap') return eds.starmap?.exists ? 'starmap' : 'standard';
      if (promoType === 'alias') return (eds.alias?.exists || bundle?.hasMultipleEditions) ? 'alias' : 'standard';
      return eds.standard?.exists ? 'standard' : (eds.starmap?.exists ? 'starmap' : 'standard');
    };

    const serializeTrafficOptions = useCallback((aliasFallback = '') => {
      const cleanAlias = String(aliasFallback || '').replace(/[《》]/g, '').trim();
      const m = trafficState.comment?.methods || {};
      const anySub = !!(m.text || m.image || m.acrostic);
      const commentOn = !!(trafficState.comment?.enabled && anySub);
      const lines = String(trafficState.comment?.textRepliesText || '')
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter(Boolean);
      const cleanTopic = String(trafficState.titleTopic?.topic || '红果短剧').replace(/^#+/, '').trim() || '红果短剧';
      return {
        collection: {
          enabled: !!trafficState.collection?.enabled,
          name: String(trafficState.collection?.name || cleanAlias || '').trim(),
          description: String(trafficState.collection?.description || '').trim()
        },
        comment: {
          enabled: commentOn,
          pinEnabled: commentOn && !!trafficState.comment?.pinEnabled,
          keywordText: String(trafficState.comment?.keywordText || (cleanAlias ? `${cleanAlias}🌹` : '')).trim(),
          methods: {
            text: commentOn && !!m.text,
            image: commentOn && !!m.image,
            acrostic: commentOn && !!m.acrostic
          },
          textStyle: trafficState.comment?.textStyle || 'homophone',
          textReplies: lines,
          imageId: trafficState.comment?.imageId || DEFAULT_TRAFFIC_IMAGES[0].id,
          acrosticPreset: trafficState.comment?.acrosticPreset || 'poetic',
          acrosticText: String(trafficState.comment?.acrosticText || '').trim()
        },
        titleTopic: {
          enabled: !!trafficState.titleTopic?.enabled,
          topic: cleanTopic
        }
      };
    }, [trafficState]);

    const resolveTargetMeta = useCallback((acc) => {
      const ov = targetOverrides[acc.id] || {};
      const aliasEdPub = bundle?.editions?.alias?.publishMeta || {};
      const aliasMeta = bundle?.editions?.alias?.meta || {};
      const promotionType = ov.promotionType || acc.defaultPromotionType || (acc.starmapEligible ? 'starmap' : (acc.platform === 'douyin' ? 'alias' : 'none'));
      const edition = ov.edition || defaultEditionForAccount(acc, promotionType);
      const defaultTask = promotionType === 'alias'
        ? (aliasMeta.aliasName || bundle?.editionSettings?.aliasConfig?.aliasName || acc.defaultTaskName || '')
        : (promotionType === 'starmap'
            ? (bundle?.editionSettings?.starmapConfig?.taskName || acc.defaultTaskName || '')
            : (acc.defaultTaskName || ''));
      const taskName = ov.taskName !== undefined ? ov.taskName : defaultTask;
      const cleanContentAlias = cleanAliasForContent(taskName || aliasMeta.aliasName || bundle?.editionSettings?.aliasConfig?.aliasName || '');
      const dramaCategories = Array.isArray(bundle?.dramaMeta?.categories) ? bundle.dramaMeta.categories : [];
      const contentLocked = promotionType === 'alias' && (acc.platform === 'douyin' || acc.platform === 'channels');
      const platformContent = contentLocked
        ? (acc.platform === 'douyin'
            ? buildDouyinAliasContentState(cleanContentAlias, dramaCategories)
            : buildChannelsAliasContentState(cleanContentAlias, aliasEdPub.title || '', dramaCategories))
        : null;
      const tOpts = promotionType === 'alias' ? serializeTrafficOptions(taskName) : null;
      const commentEnabled = ov.commentEnabled !== undefined ? !!ov.commentEnabled : (promotionType === 'alias' && !!tOpts?.comment?.enabled);
      const pinEnabled = ov.pinEnabled !== undefined ? !!ov.pinEnabled : (promotionType === 'alias' && !!tOpts?.comment?.pinEnabled && commentEnabled);
      const commentText = ov.commentText !== undefined ? ov.commentText : (tOpts?.comment?.keywordText || (taskName ? `${taskName}🌹` : ''));
      const customTitle = contentLocked
        ? (platformContent?.title || '')
        : (ov.title !== undefined ? ov.title : (promotionType === 'alias' ? (aliasEdPub.title || '') : ''));
      const trafficSummary = promotionType === 'alias' ? summarizeTrafficState(trafficState, trafficImages) : '';
      const modeActionLabel = promotionType === 'starmap'
        ? '官方挂载'
        : (promotionType === 'alias' && acc.platform === 'douyin' && commentEnabled ? '新版引流' : (promotionType === 'alias' ? '别名引流' : '站内发布'));
      const roleEditionLabel = acc.role === 'main_starmap'
        ? `主号 · ${EDITION_LABELS[edition] || edition}`
        : (acc.role === 'alias_promo' ? `小号 · ${EDITION_LABELS[edition] || edition}` : (EDITION_LABELS[edition] || '普通版'));
      return {
        acc, ov, promotionType, edition, taskName, commentEnabled, pinEnabled, commentText, customTitle,
        contentLocked, contentScheme: platformContent?.scheme || '', platformContent,
        platformDescription: platformContent?.description || '', platformTags: platformContent?.hashtags || [],
        trafficOptions: tOpts, trafficSummary,
        modeActionLabel, roleEditionLabel,
        taskAuthorized: ov.taskAuthorized !== undefined ? !!ov.taskAuthorized : (promotionType === 'alias' && bundle?.editionSettings?.aliasConfig?.taskAuthorized ? true : !!acc.defaultTaskAuthorized),
        commercialDisclosureConfirmed: ov.commercialDisclosureConfirmed !== undefined ? !!ov.commercialDisclosureConfirmed : true
      };
    }, [targetOverrides, bundle, serializeTrafficOptions, trafficState, trafficImages]);

    const selectedResolved = useMemo(() => {
      return selectedIds
        .map((id) => accounts.find((a) => a.id === id))
        .filter(Boolean)
        .map(resolveTargetMeta);
    }, [selectedIds, accounts, resolveTargetMeta]);

    const buildTargetsPayload = () => {
      return selectedResolved.map((r) => {
        const tOpts = r.promotionType === 'alias' ? {
          ...r.trafficOptions,
          comment: {
            ...r.trafficOptions.comment,
            enabled: r.commentEnabled,
            pinEnabled: r.commentEnabled && r.pinEnabled,
            keywordText: r.commentText || r.trafficOptions.comment.keywordText
          }
        } : undefined;
        return {
          accountId: r.acc.id,
          promotionType: r.promotionType,
          edition: r.edition,
          taskName: r.taskName,
          taskAuthorized: r.taskAuthorized,
          commercialDisclosureConfirmed: r.commercialDisclosureConfirmed,
          title: r.contentLocked ? undefined : (r.customTitle || undefined),
          trafficOptions: tOpts,
          commentPlan: r.promotionType === 'alias' ? {
            enabled: r.commentEnabled,
            pinEnabled: r.pinEnabled,
            text: r.commentText,
            taskAllowsComment: r.ov.taskAllowsComment !== undefined ? !!r.ov.taskAllowsComment : true,
            manualOnly: !!r.ov.manualOnly
          } : { enabled: false, pinEnabled: false, text: '' }
        };
      });
    };

    const uploadLocalCover = async (file) => {
      if (!activeProjectId || !file) return;
      if (!/^image\/(jpeg|jpg|png|webp)$/i.test(String(file.type || ''))) {
        fail('仅支持 JPG、PNG 或 WEBP 图片作为本地封面');
        return;
      }
      if (file.size > 15 * 1024 * 1024) {
        fail('本地封面图片须在 15 MB 以内');
        return;
      }
      setLocalCoverBusy(true);
      try {
        const dataUrl = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result || ''));
          reader.onerror = () => reject(new Error('读取本地图片失败'));
          reader.readAsDataURL(file);
        });
        const res = await api(`/publish/project-bundle/${encodeURIComponent(activeProjectId)}/local-cover`, {
          method: 'POST',
          body: JSON.stringify({ dataUrl }),
          timeoutMs: 30000
        });
        const lc = res?.localCover;
        if (!lc || !lc.exists) throw new Error('后端未返回本地封面信息');
        setLocalCover({ ...lc, fileName: file.name || '本地图片' });
        setBundle((prev) => (prev ? { ...prev, localCover: lc } : prev));
        setCoverSource('local_file');
        notify('已选择本地封面：' + (file.name || '本地图片'));
      } catch (err) {
        fail('设置本地封面失败：' + (err.message || err));
      } finally {
        setLocalCoverBusy(false);
      }
    };

    const removeLocalCover = async () => {
      if (!activeProjectId) return;
      setLocalCoverBusy(true);
      try {
        const res = await api(`/publish/project-bundle/${encodeURIComponent(activeProjectId)}/local-cover`, { method: 'DELETE', timeoutMs: 30000 });
        const lc = res?.localCover && res.localCover.exists ? res.localCover : null;
        setLocalCover(lc);
        setBundle((prev) => (prev ? { ...prev, localCover: lc || { exists: false } } : prev));
        if (coverSource === 'local_file') setCoverSource('video_frame');
        notify('已移除本地封面');
      } catch (err) {
        fail('移除本地封面失败：' + (err.message || err));
      } finally {
        setLocalCoverBusy(false);
      }
    };

    const openConfirmation = async () => {
      if (!activeProjectId) {
        fail('请先选择一个已生成成片的项目');
        return;
      }
      persistPublishOptions();
      const targets = buildTargetsPayload();
      if (!targets.length) {
        fail('请至少勾选一个发布目标账号');
        return;
      }
      try {
        const plan = await api('/publish/preflight', {
          method: 'POST',
          body: JSON.stringify({
            projectId: activeProjectId,
            mode,
            dryRun,
            allowDuplicate,
            globalMeta: {
              title,
              description,
              hashtags: hashtagsText.split(/[,，\s#]+/).map((s) => s.trim()).filter(Boolean),
              coverSource
            },
            targets
          })
        });
        setConfirmPlan(plan);
        setConfirmChecked(false);
      } catch (err) {
        fail('发布前预检失败：' + err.message);
      }
    };

    const submitConfirmedPublish = async () => {
      if (!confirmPlan || !confirmPlan.readyToConfirm || !confirmChecked) return;
      persistPublishOptions();
      setSubmitting(true);
      try {
        const res = await api('/publish/jobs', {
          method: 'POST',
          body: JSON.stringify({
            projectId: confirmPlan.project.id,
            mode: confirmPlan.mode,
            dryRun: confirmPlan.dryRun,
            allowDuplicate,
            confirmationToken: confirmPlan.confirmationToken,
            globalMeta: {
              title,
              description,
              hashtags: hashtagsText.split(/[,，\s#]+/).map((s) => s.trim()).filter(Boolean),
              coverSource
            },
            targets: confirmPlan.targets.map((t) => ({
              accountId: t.accountId,
              promotionType: t.promotionType,
              edition: t.edition,
              taskName: t.taskName,
              taskAuthorized: !!t.taskAuthorized,
              commercialDisclosureConfirmed: t.commercialDisclosureConfirmed !== false,
              title: t.title,
              trafficOptions: t.trafficPlan || undefined,
              commentPlan: t.commentPlan
            }))
          })
        });
        setConfirmPlan(null);
        setConfirmChecked(false);
        if (res.job?.id && !res.job?.dryRun) {
          watchedRunningJobsRef.current.add(res.job.id);
        }
        const skippedAll = Array.isArray(res.job?.items) && res.job.items.length > 0 && res.job.items.every((i) => i.status === 'skipped_duplicate');
        if (skippedAll) {
          notify(`批次 ${res.job.id} 全部目标命中已发布/审核中去重已跳过（未打开浏览器）；如需强制重发，请勾选「忽略历史去重」后再发布`);
        } else {
          notify(`已创建发布批次 ${res.job.id}（共 ${res.job.items.length} 个目标账号）`);
        }
        await loadJobs(activeProjectId);
      } catch (err) {
        fail('启动发布失败：' + err.message);
      } finally {
        setSubmitting(false);
      }
    };

    const cancelJob = async (jobId) => {
      try {
        await api(`/publish/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST', body: '{}' });
        notify('已取消该发布批次');
        await loadJobs(activeProjectId);
      } catch (err) {
        fail('取消失败：' + err.message);
      }
    };

    const resumeJob = async (job) => {
      try {
        const needCheck = (job.items || []).some((i) => i.status === 'interrupted' && i.needsDuplicateCheck);
        const confirmedNoDuplicate = !!dupChecked[job.id];
        if (needCheck && !confirmedNoDuplicate) {
          fail('该批次有账号中断于提交阶段，请先到平台作品管理查重并勾选「已核实未重复」再恢复');
          return;
        }
        const res = await api(`/publish/jobs/${encodeURIComponent(job.id)}/resume`, {
          method: 'POST',
          body: JSON.stringify({ confirmedNoDuplicate })
        });
        notify(`已恢复 ${res.resumedCount} 个中断目标继续执行`);
        await loadJobs(activeProjectId);
      } catch (err) {
        fail('恢复失败：' + err.message);
      }
    };

    const cancelItem = async (jobId, itemId) => {
      try {
        await api(`/publish/jobs/${encodeURIComponent(jobId)}/items/${encodeURIComponent(itemId)}/cancel`, { method: 'POST', body: '{}' });
        notify('已取消该账号发布');
        await loadJobs(activeProjectId);
      } catch (err) {
        fail('取消失败：' + err.message);
      }
    };

    const duplicateCheckItem = async (jobId, item) => {
      try {
        const res = await api(`/publish/jobs/${encodeURIComponent(jobId)}/items/${encodeURIComponent(item.itemId)}/duplicate-check`, {
          method: 'POST',
          body: JSON.stringify({})
        });
        if (res.found) {
          notify(`查重发现「${item.accountLabel}」已存在同名作品，已补齐回执并阻止重复发片`);
        } else if (res.checked) {
          setDupChecked((prev) => ({ ...prev, [item.itemId]: true }));
          notify(`查重完成：「${item.accountLabel}」未发现重复作品，现可安全重试`);
        } else {
          fail(res.message || '自动查重未完成，请打开官方作品管理页手动核查');
        }
        await loadJobs(activeProjectId);
      } catch (err) {
        fail('查重失败：' + err.message);
      }
    };

    const queryCommentStatusItem = async (jobId, item) => {
      try {
        const res = await api(`/publish/jobs/${encodeURIComponent(jobId)}/items/${encodeURIComponent(item.itemId)}/query-comment`, {
          method: 'POST',
          body: JSON.stringify({})
        });
        if (res.found && res.pinned) {
          notify(`查询回读确认「${item.accountLabel}」评论 ${res.commentId} 已置顶，无需重发`);
        } else if (res.found) {
          notify(`查询确认「${item.accountLabel}」评论 ${res.commentId} 已存在但未置顶，现可点击「仅重试置顶」`);
        } else if (res.checked) {
          setDupChecked((prev) => ({ ...prev, [item.itemId]: true }));
          notify(`查询完成：「${item.accountLabel}」尚未发现目标评论，现已解锁安全重试`);
        } else {
          fail(res.message || '查询评论状态未完成，请前往作品页手动核查');
        }
        await loadJobs(activeProjectId);
      } catch (err) {
        fail('查询评论状态失败：' + err.message);
      }
    };

    const retryItem = async (jobId, item) => {
      const needCheck = item.status === 'submitted_unverified' || item.status === 'unknown' || item.receipt?.receiptState === 'unknown' || item.needsDuplicateCheck || item.needsCommentCheck || item.status === 'comment_unverified' || item.status === 'pin_unverified';
      const cleanAutoChecked = (item.duplicateChecked && item.duplicateCheckResult === 'not_found') || (item.commentChecked && item.commentCheckResult !== 'found_pinned');
      const confirmedNoDuplicate = !!dupChecked[item.itemId] || cleanAutoChecked;
      if (needCheck && !confirmedNoDuplicate) {
        fail('回执不明（状态未知），请先点击「先自动查重 / 查询评论状态」或手动核查并勾选确认后再重试');
        return;
      }
      try {
        await api(`/publish/jobs/${encodeURIComponent(jobId)}/items/${encodeURIComponent(item.itemId)}/retry`, {
          method: 'POST',
          body: JSON.stringify({ confirmedNoDuplicate })
        });
        const parentJob = jobs.find((j) => j.id === jobId);
        if (parentJob && !parentJob.dryRun) {
          watchedRunningJobsRef.current.add(jobId);
        }
        notify(item.status === 'commented_not_pinned'
          ? `已为「${item.accountLabel}」触发「仅重试置顶」（不重复发片或发评论）`
          : `已为「${item.accountLabel}」重新入队`);
        await loadJobs(activeProjectId);
      } catch (err) {
        fail('重试失败：' + err.message);
      }
    };

    const selectedRealHasSandbox = useMemo(() => {
      return !dryRun && selectedIds.some((id) => accounts.find((a) => a.id === id)?.sandbox);
    }, [dryRun, selectedIds, accounts]);

    // Find top highlighted receipt for A.png's warm amber bar
    const highlightReceipt = useMemo(() => {
      for (const job of jobs) {
        for (const item of job.items || []) {
          if (item.status === 'commented_not_pinned' || item.status === 'comment_failed' || item.status === 'failed' || item.status === 'unknown' || item.status === 'submitted_unverified' || item.status === 'comment_unverified' || item.status === 'pin_unverified') {
            return { job, item, isWarn: true };
          }
        }
      }
      if (jobs[0]?.items?.[0]) {
        return { job: jobs[0], item: jobs[0].items[0], isWarn: false };
      }
      return null;
    }, [jobs]);

    // Primary alias account among selected (for inline editing in right panel, matching A.png)
    const primaryAliasSel = useMemo(() => {
      return selectedResolved.find((r) => r.promotionType === 'alias') || null;
    }, [selectedResolved]);

    const autoCommentLabels = useMemo(() => {
      return selectedResolved
        .filter((r) => r.promotionType === 'alias' && r.acc.platform === 'douyin' && r.commentEnabled)
        .map((r) => r.acc.label);
    }, [selectedResolved]);

    // 引流设置只属于别名推广：仅选中别名分佣账号时才展示
    const hasAliasSelected = useMemo(() => {
      return selectedResolved.some((r) => r.promotionType === 'alias');
    }, [selectedResolved]);

    const activeDisplayTitle = primaryAliasSel
      ? (primaryAliasSel.contentLocked
          ? (primaryAliasSel.platformContent?.title || '（缺别名）')
          : (primaryAliasSel.customTitle || bundle?.editions?.alias?.publishMeta?.title || title || '（未填标题）'))
      : (title || '（未填标题）');
    const activeDisplayComment = primaryAliasSel
      ? (primaryAliasSel.commentText || bundle?.editions?.alias?.publishMeta?.commentDraft || '（未填号主评论）')
      : '';

    const copyTextWithFallback = useCallback(async (text, label, keyToken) => {
      const value = String(text || '');
      if (!value) {
        fail(`${label}暂无可复制内容`);
        return false;
      }
      let copied = false;
      try {
        if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
          await navigator.clipboard.writeText(value);
          copied = true;
        }
      } catch {
        copied = false;
      }
      if (!copied) {
        try {
          const ta = document.createElement('textarea');
          ta.value = value;
          ta.setAttribute('readonly', '');
          ta.style.position = 'fixed';
          ta.style.left = '-9999px';
          ta.style.top = '0';
          document.body.appendChild(ta);
          ta.focus();
          ta.select();
          copied = Boolean(document.execCommand && document.execCommand('copy'));
          document.body.removeChild(ta);
        } catch {
          copied = false;
        }
      }
      if (copied) {
        if (keyToken) {
          setCopiedKey(keyToken);
          setTimeout(() => setCopiedKey((prev) => (prev === keyToken ? '' : prev)), 1800);
        }
        notify(`已复制${label}`);
        return true;
      }
      // Clipboard failed -> open manual selection fallback modal automatically!
      setManualCopyModal({ title: `手动复制：${label}`, text: value });
      return false;
    }, [notify, fail]);

    const lookupPublishRecord = useCallback(async (record) => {
      const key = `${record.jobId}:${record.itemId}`;
      setBusyLookupKeys((prev) => ({ ...prev, [key]: true }));
      try {
        const res = await api(`/publish/jobs/${encodeURIComponent(record.jobId)}/items/${encodeURIComponent(record.itemId)}/duplicate-check`, {
          method: 'POST',
          body: JSON.stringify({ action: 'fetch_record' })
        });
        if (res.ok && res.found && res.postStatus === 'published') {
          const rec = res.publishRecord || {};
          if (rec.shareUrlStatus === 'verified' && rec.dateStatus === 'verified') {
            notify(`补查成功：「${record.accountLabel}」已取得发文日期 ${rec.publishedDate} 与真实分享链接`);
          } else {
            notify(res.message || `补查完成：「${record.accountLabel}」已核验，部分字段仍待获取`);
          }
        } else if (res.ambiguous) {
          fail(res.message || '作品管理页存在多条同名作品，已暂停自动选取防错配');
        } else if (res.ok && res.found) {
          notify(res.message || `补查完成：作品当前状态为「${res.postStatus}」（尚未公开发布）`);
        } else {
          fail(res.message || '补查未获取到发文记录，请检查登录态或稍后重试');
        }
        await loadJobs(activeProjectId);
        await loadAllHistoryJobs();
      } catch (err) {
        fail('补查记录失败：' + err.message);
      } finally {
        setBusyLookupKeys((prev) => {
          const next = { ...prev };
          delete next[key];
          return next;
        });
      }
    }, [api, notify, fail, loadJobs, loadAllHistoryJobs, activeProjectId]);

    const openRecordsPage = useCallback((batchId = 'all', scope = 'all') => {
      setAutoJumpBanner('');
      setRecordsScope(scope);
      setRecordsBatchFilter(batchId || 'all');
      setRecordsPlatFilter('all');
      setRecordsStatusFilter('all');
      setActiveView('records');
      void loadAllHistoryJobs();
      if (activeProjectId) void loadJobs(activeProjectId);
    }, [loadAllHistoryJobs, loadJobs, activeProjectId]);

    const sourceJobsForRecords = useMemo(() => {
      if (recordsScope === 'current' && activeProjectId) {
        return jobs;
      }
      return allHistoryJobs.length ? allHistoryJobs : jobs;
    }, [recordsScope, activeProjectId, jobs, allHistoryJobs]);

    const allDedupedRecords = useMemo(() => {
      const flat = [];
      for (const j of sourceJobsForRecords) {
        for (const item of j.items || []) {
          flat.push(fallbackDeriveRecord(j, item));
        }
      }
      return dedupeRecordsForView(flat);
    }, [sourceJobsForRecords]);

    const globalRealPublishedCount = useMemo(() => {
      const list = allHistoryJobs.length ? allHistoryJobs : jobs;
      const flat = [];
      for (const j of list) {
        for (const item of j.items || []) {
          flat.push(fallbackDeriveRecord(j, item));
        }
      }
      return dedupeRecordsForView(flat).filter((r) => r.isPublished && !r.isSimulated).length;
    }, [allHistoryJobs, jobs]);

    const globalPendingLinkCount = useMemo(() => {
      const list = allHistoryJobs.length ? allHistoryJobs : jobs;
      const flat = [];
      for (const j of list) {
        for (const item of j.items || []) {
          flat.push(fallbackDeriveRecord(j, item));
        }
      }
      return dedupeRecordsForView(flat).filter((r) => r.isPublished && !r.isSimulated && (r.shareUrlStatus !== 'verified' || r.dateStatus !== 'verified')).length;
    }, [allHistoryJobs, jobs]);

    const filteredRecords = useMemo(() => {
      const q = recordsSearch.trim().toLowerCase();
      return allDedupedRecords.filter((r) => {
        if (recordsBatchFilter !== 'all' && r.jobId !== recordsBatchFilter) return false;
        if (recordsPlatFilter !== 'all' && r.platform !== recordsPlatFilter) return false;
        if (recordsStatusFilter === 'published' && (!r.isPublished || r.isSimulated)) return false;
        if (recordsStatusFilter === 'missing' && !(r.isPublished && !r.isSimulated && (r.shareUrlStatus !== 'verified' || r.dateStatus !== 'verified'))) return false;
        if (q) {
          const hay = `${r.projectName} ${r.jobId} ${r.platformName} ${r.accountLabel} ${r.title} ${r.postId} ${r.shareUrl} ${r.publishedDate}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
    }, [allDedupedRecords, recordsBatchFilter, recordsPlatFilter, recordsStatusFilter, recordsSearch]);

    const recordGroups = useMemo(() => {
      const map = new Map();
      for (const r of filteredRecords) {
        if (!map.has(r.jobId)) {
          const jobRef = sourceJobsForRecords.find((j) => j.id === r.jobId) || {};
          map.set(r.jobId, {
            jobId: r.jobId,
            projectId: r.projectId,
            projectName: r.projectName || jobRef.projectName || r.projectId,
            mode: jobRef.mode || r.mode || 'publish',
            dryRun: Boolean(jobRef.dryRun || r.isSimulated),
            createdAt: jobRef.createdAt || r.batchCreatedAt || '',
            finishedAt: jobRef.finishedAt || r.batchFinishedAt || '',
            rows: []
          });
        }
        map.get(r.jobId).rows.push(r);
      }
      return Array.from(map.values());
    }, [filteredRecords, sourceJobsForRecords]);

    const recordKpis = useMemo(() => {
      const realPub = filteredRecords.filter((r) => r.isPublished && !r.isSimulated);
      const linkOk = realPub.filter((r) => r.shareUrlStatus === 'verified').length;
      const dateOk = realPub.filter((r) => r.dateStatus === 'verified').length;
      const pendingVerify = filteredRecords.filter((r) => !r.isSimulated && (r.recordStatus === 'under_review' || r.recordStatus === 'submitted' || r.recordStatus === 'unknown')).length;
      return {
        publishedCount: realPub.length,
        linkOk,
        linkPending: realPub.length - linkOk,
        dateOk,
        datePending: realPub.length - dateOk,
        pendingVerify
      };
    }, [filteredRecords]);

    const selectedVisiblePublishedRecords = useMemo(() => {
      const pub = filteredRecords.filter((r) => r.isPublished && !r.isSimulated);
      const picked = pub.filter((r) => selectedRecordKeys[r.recordKey]);
      return picked.length ? picked : pub;
    }, [filteredRecords, selectedRecordKeys]);

    const renderManualCopyModal = () => {
      if (!manualCopyModal) return null;
      return h('div', {
        className: 'pub-modal-mask',
        role: 'dialog',
        'aria-modal': 'true',
        'data-testid': 'manual-copy-modal',
        onClick: (e) => { if (e.target === e.currentTarget) setManualCopyModal(null); }
      },
        h('div', { className: 'pub-modal' },
          h('div', { className: 'vs-title' }, manualCopyModal.title || '手动复制兜底'),
          h('div', { className: 'hint', style: { marginBottom: 8 } }, '浏览器剪贴板写入受限，请直接按 Ctrl+C 复制下方已选中的文本，然后粘贴至表格或文档：'),
          h('textarea', {
            ref: manualCopyTextareaRef,
            className: 'pubrec-manual-ta',
            readOnly: true,
            value: manualCopyModal.text || '',
            onFocus: (e) => { try { e.target.select(); } catch { /* ignore */ } }
          }),
          h('div', { className: 'pub-modal-foot' },
            h('button', {
              type: 'button',
              className: 'fbtn ghost',
              onClick: () => {
                if (manualCopyTextareaRef.current) {
                  manualCopyTextareaRef.current.focus();
                  manualCopyTextareaRef.current.select();
                }
              }
            }, '全选文本'),
            h('button', { type: 'button', className: 'fbtn primary', onClick: () => setManualCopyModal(null) }, '关闭')
          )
        )
      );
    };

    // ── Independent Publish Records View (DUAN-21) ─────────────────────────
    if (activeView === 'records') {
      return h('div', { className: 'pubpage pubrec-page', 'data-testid': 'publish-records-page' },
        h('header', { className: 'pubrec-head' },
          h('div', { className: 'pubrec-head-left' },
            h('button', {
              type: 'button',
              className: 'fbtn ghost',
              'data-testid': 'records-back-btn',
              onClick: () => { setAutoJumpBanner(''); setActiveView('publish'); }
            }, '← 返回发布页'),
            h('div', null,
              h('h2', { className: 'pubrec-title' }, '发文记录'),
              h('div', { className: 'pubrec-sub' }, '仅展示经平台核验的实际发文日期（北京时间）与观众可打开的真实分享链接；补查仅只读查询，绝不触发发布、评论或置顶')
            )
          ),
          h('div', { className: 'pubrec-actions' },
            h('button', {
              type: 'button',
              className: `pubrec-pill ${recordsScope === 'all' ? 'on' : ''}`,
              onClick: () => { setRecordsScope('all'); void loadAllHistoryJobs(); }
            }, '全部项目历史'),
            activeProjectId ? h('button', {
              type: 'button',
              className: `pubrec-pill ${recordsScope === 'current' ? 'on' : ''}`,
              onClick: () => { setRecordsScope('current'); void loadJobs(activeProjectId); }
            }, '仅当前项目') : null,
            h('button', {
              type: 'button',
              className: 'mini',
              'data-testid': 'records-refresh-btn',
              onClick: () => { void loadAllHistoryJobs(); if (activeProjectId) void loadJobs(activeProjectId); notify('已刷新发文记录'); }
            }, '刷新'),
            h('button', {
              type: 'button',
              className: 'fbtn primary',
              'data-testid': 'records-batch-copy-btn',
              disabled: selectedVisiblePublishedRecords.length === 0,
              onClick: () => {
                const tsv = formatRecordsBatchTsv(selectedVisiblePublishedRecords);
                void copyTextWithFallback(tsv, `批量表格（${selectedVisiblePublishedRecords.length} 条已发布记录）`, 'batch-all');
              }
            }, copiedKey === 'batch-all' ? '✓ 已复制表格' : `批量复制表格 (${selectedVisiblePublishedRecords.length})`),
            h('button', {
              type: 'button',
              className: 'mini',
              disabled: selectedVisiblePublishedRecords.length === 0,
              title: '手动选取并复制批量表格（剪贴板受限时使用）',
              onClick: () => setManualCopyModal({
                title: `手动选取表格（${selectedVisiblePublishedRecords.length} 条已发布记录）`,
                text: formatRecordsBatchTsv(selectedVisiblePublishedRecords)
              })
            }, '手动选取')
          )
        ),

        autoJumpBanner ? h('div', { className: 'pubrec-banner', 'data-testid': 'records-auto-jump-banner' },
          h('span', null, '✓ ', autoJumpBanner),
          h('button', { type: 'button', className: 'linkbtn', onClick: () => setAutoJumpBanner('') }, '知道了')
        ) : null,

        h('div', { className: 'pubrec-kpis' },
          h('div', { className: 'pubrec-kpi' },
            h('div', { className: 'pubrec-kpi-label' }, '已发布作品（真实）'),
            h('div', { className: 'pubrec-kpi-val ok', 'data-testid': 'kpi-published-count' }, recordKpis.publishedCount),
            h('div', { className: 'pubrec-kpi-sub' }, '草稿 / 填表 / 失败 / 模拟 / 审核中不计入')
          ),
          h('div', { className: 'pubrec-kpi' },
            h('div', { className: 'pubrec-kpi-label' }, '观众分享链接'),
            h('div', { className: `pubrec-kpi-val ${recordKpis.linkPending > 0 ? 'warn' : 'ok'}`, 'data-testid': 'kpi-link-count' }, `${recordKpis.linkOk} / ${recordKpis.publishedCount}`),
            h('div', { className: 'pubrec-kpi-sub' }, recordKpis.linkPending > 0 ? `${recordKpis.linkPending} 条待获取（可单项补查）` : '已全部核验观众分享链接')
          ),
          h('div', { className: 'pubrec-kpi' },
            h('div', { className: 'pubrec-kpi-label' }, '实际发文日期（北京时间）'),
            h('div', { className: `pubrec-kpi-val ${recordKpis.datePending > 0 ? 'warn' : 'ok'}`, 'data-testid': 'kpi-date-count' }, `${recordKpis.dateOk} / ${recordKpis.publishedCount}`),
            h('div', { className: 'pubrec-kpi-sub' }, recordKpis.datePending > 0 ? `${recordKpis.datePending} 条待获取（不拿任务时间替代）` : '已全部按北京时间核验')
          ),
          h('div', { className: 'pubrec-kpi' },
            h('div', { className: 'pubrec-kpi-label' }, '审核中 / 待核验'),
            h('div', { className: 'pubrec-kpi-val info', 'data-testid': 'kpi-pending-verify' }, recordKpis.pendingVerify),
            h('div', { className: 'pubrec-kpi-sub' }, '审核通过后点「补查记录」即可转已发布')
          )
        ),

        h('div', { className: 'pubrec-filters' },
          h('div', { className: 'pubrec-filter-group' },
            ['all', 'douyin', 'channels', 'kuaishou', 'xiaohongshu'].map((pid) => h('button', {
              key: pid,
              type: 'button',
              className: `pubrec-pill ${recordsPlatFilter === pid ? 'on' : ''}`,
              onClick: () => setRecordsPlatFilter(pid)
            }, pid === 'all' ? '全部平台' : PLAT_NAMES[pid]))
          ),
          h('div', { className: 'pubrec-filter-group' },
            h('button', {
              type: 'button',
              className: `pubrec-pill ${recordsStatusFilter === 'all' ? 'on' : ''}`,
              onClick: () => setRecordsStatusFilter('all')
            }, '全部状态'),
            h('button', {
              type: 'button',
              className: `pubrec-pill ${recordsStatusFilter === 'published' ? 'on' : ''}`,
              onClick: () => setRecordsStatusFilter('published')
            }, '仅已发布'),
            h('button', {
              type: 'button',
              className: `pubrec-pill ${recordsStatusFilter === 'missing' ? 'on' : ''}`,
              onClick: () => setRecordsStatusFilter('missing')
            }, '待补查项'),
            h('select', {
              className: 'pubrec-select',
              'aria-label': '按批次筛选',
              value: recordsBatchFilter,
              onChange: (e) => setRecordsBatchFilter(e.target.value)
            },
              h('option', { value: 'all' }, `全部批次 (${sourceJobsForRecords.length})`),
              sourceJobsForRecords.map((j) => h('option', { key: j.id, value: j.id }, `${j.projectName || j.projectId} · ${j.id}${j.dryRun ? ' [模拟]' : ''}`))
            ),
            h('input', {
              type: 'text',
              className: 'pubrec-search',
              placeholder: '搜索作品标题 / 账号 / 链接…',
              value: recordsSearch,
              onChange: (e) => setRecordsSearch(e.target.value)
            })
          )
        ),

        recordGroups.length === 0
          ? h('div', { className: 'pane-card' },
              h('div', { className: 'strip-empty' }, '当前筛选条件下暂无发文记录。完成真实发布或切换「全部项目历史 / 全部状态」后可在此查看并一键复制。')
            )
          : recordGroups.map((grp) => {
              const grpPublished = grp.rows.filter((r) => r.isPublished && !r.isSimulated);
              return h('section', { key: grp.jobId, className: 'pubrec-batch-card', 'data-batch-id': grp.jobId },
                h('div', { className: 'pubrec-batch-head' },
                  h('div', null,
                    h('b', null, grp.projectName), ' · ',
                    h('code', null, grp.jobId), ' · ',
                    grp.dryRun
                      ? h('span', { className: 'pub-badge muted' }, '沙箱模拟（不计入真实发文）')
                      : h('span', { className: 'pub-badge info' }, `${grp.mode} 模式 · 已发布 ${grpPublished.length} / ${grp.rows.length}`)
                  ),
                  h('div', { className: 'pubrec-actions' },
                    grpPublished.length > 0 ? h('button', {
                      type: 'button',
                      className: `pubrec-copy-btn ${copiedKey === `batch:${grp.jobId}` ? 'copied' : ''}`,
                      onClick: () => void copyTextWithFallback(formatRecordsBatchTsv(grpPublished), `批次 ${grp.jobId} 表格（${grpPublished.length} 条）`, `batch:${grp.jobId}`)
                    }, copiedKey === `batch:${grp.jobId}` ? '✓ 已复制本批' : `复制本批表格 (${grpPublished.length})`) : null
                  )
                ),
                h('div', { className: 'pubrec-table-wrap' },
                  h('table', { className: 'pubrec-table' },
                    h('thead', null,
                      h('tr', null,
                        h('th', { style: { width: 28 } }, ''),
                        h('th', null, '平台 / 账号'),
                        h('th', null, '作品与发布状态'),
                        h('th', null, '实际发文日期（北京时间）'),
                        h('th', null, '作品分享链接（观众可打开）'),
                        h('th', null, '操作')
                      )
                    ),
                    h('tbody', null,
                      grp.rows.map((rec) => {
                        const badge = RECORD_STATUS_BADGE[rec.recordStatus] || { text: rec.recordStatusLabel || rec.recordStatus, cls: 'muted' };
                        const lookupKey = `${rec.jobId}:${rec.itemId}`;
                        const isLookingUp = !!busyLookupKeys[lookupKey];
                        const canSelect = rec.isPublished && !rec.isSimulated;
                        return h('tr', {
                          key: rec.recordKey,
                          className: rec.isPublished ? '' : 'pubrec-row-nonpub',
                          'data-record-key': rec.recordKey,
                          'data-record-status': rec.recordStatus,
                          'data-platform': rec.platform
                        },
                          h('td', null,
                            canSelect ? h('input', {
                              type: 'checkbox',
                              checked: !!selectedRecordKeys[rec.recordKey],
                              'aria-label': `勾选导出 ${rec.platformName} ${rec.accountLabel}`,
                              onChange: (e) => setSelectedRecordKeys((prev) => ({ ...prev, [rec.recordKey]: e.target.checked }))
                            }) : null
                          ),
                          h('td', null,
                            h('div', { style: { display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' } },
                              h('span', { className: 'pub-chip' }, rec.platformName || PLAT_NAMES[rec.platform] || rec.platform),
                              h('b', null, rec.accountLabel)
                            ),
                            h('div', { className: 'hint', style: { marginTop: 3 } },
                              '身份：', rec.verifiedIdentity || rec.expectedIdentity || '—',
                              rec.editionLabel ? ` · ${rec.editionLabel}` : ''
                            ),
                            rec.followupNote ? h('div', { className: 'pubrec-followup-tag' }, rec.followupNote) : null
                          ),
                          h('td', null,
                            h('div', { style: { fontWeight: 600, marginBottom: 4 } }, rec.title || '（未命名作品）'),
                            h('div', { style: { display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' } },
                              h('span', { className: `pub-badge ${badge.cls}` }, badge.text),
                              rec.lastLookupStatus === 'rejected' ? h('div', { className: 'pubrec-reason' }, rec.lastLookupMessage || '审核未通过') : null,
                              rec.postId ? h('code', { style: { fontSize: 11 } }, `ID: ${rec.postId}`) : null
                            )
                          ),
                          h('td', null,
                            rec.dateStatus === 'verified'
                              ? h('div', null,
                                  h('div', { className: 'pubrec-date-val', 'data-testid': `record-date-${rec.itemId}` }, rec.publishedDate),
                                  rec.publishedTimeText && rec.publishedTimeText !== rec.publishedDate
                                    ? h('div', { className: 'pubrec-date-sub' }, `${rec.publishedTimeText.slice(11)} 北京时间${rec.dateSource === 'publish_confirmed_at' ? ' · 发布当日' : ''}`)
                                    : h('div', { className: 'pubrec-date-sub' }, rec.dateSource === 'publish_confirmed_at' ? '北京时间 · 发布当日' : '北京时间'),
                                  h('button', {
                                    type: 'button',
                                    className: `pubrec-copy-btn ${copiedKey === `date:${rec.recordKey}` ? 'copied' : ''}`,
                                    style: { marginTop: 6 },
                                    'data-testid': `copy-date-${rec.itemId}`,
                                    onClick: () => void copyTextWithFallback(rec.publishedDate, `发文日期（${rec.publishedDate}）`, `date:${rec.recordKey}`)
                                  }, copiedKey === `date:${rec.recordKey}` ? '✓ 已复制' : '复制日期')
                                )
                              : h('div', { className: 'pubrec-pending-box' },
                                  h('span', { className: `pub-badge ${rec.isPublished ? 'warn' : 'muted'}`, 'data-testid': `record-date-${rec.itemId}` }, rec.isPublished ? '待获取' : '—'),
                                  rec.dateReason ? h('div', { className: 'pubrec-reason' }, rec.dateReason) : null
                                )
                          ),
                          h('td', null,
                            rec.shareUrlStatus === 'verified'
                              ? h('div', null,
                                  h('div', { className: 'pubrec-url-box', 'data-testid': `record-url-${rec.itemId}` }, rec.shareUrl),
                                  h('div', { style: { marginTop: 6, display: 'flex', gap: 6, flexWrap: 'wrap' } },
                                    h('button', {
                                      type: 'button',
                                      className: `pubrec-copy-btn ${copiedKey === `url:${rec.recordKey}` ? 'copied' : ''}`,
                                      'data-testid': `copy-url-${rec.itemId}`,
                                      onClick: () => void copyTextWithFallback(rec.shareUrl, `分享链接（${rec.accountLabel}）`, `url:${rec.recordKey}`)
                                    }, copiedKey === `url:${rec.recordKey}` ? '✓ 已复制' : '复制链接')
                                  )
                                )
                              : h('div', { className: 'pubrec-pending-box' },
                                  h('span', { className: `pub-badge ${rec.isPublished ? 'warn' : 'muted'}`, 'data-testid': `record-url-${rec.itemId}` }, rec.isPublished ? '待获取' : '—'),
                                  rec.shareUrlReason ? h('div', { className: 'pubrec-reason' }, rec.shareUrlReason) : null
                                )
                          ),
                          h('td', null,
                            h('div', { className: 'pubrec-row-acts' },
                              rec.isPublished && !rec.isSimulated ? h('button', {
                                type: 'button',
                                className: `pubrec-copy-btn ${copiedKey === `row:${rec.recordKey}` ? 'copied' : ''}`,
                                'data-testid': `copy-row-${rec.itemId}`,
                                onClick: () => void copyTextWithFallback(formatRecordRowCopy(rec), `本行记录（${rec.accountLabel}）`, `row:${rec.recordKey}`)
                              }, copiedKey === `row:${rec.recordKey}` ? '✓ 已复制本行' : '复制本行') : null,
                              rec.canLookup ? h('button', {
                                type: 'button',
                                className: 'pubrec-copy-btn',
                                disabled: isLookingUp,
                                'data-testid': `lookup-record-${rec.itemId}`,
                                title: '仅只读查询对应账号官方作品页，不触发发布、评论或置顶',
                                onClick: () => void lookupPublishRecord(rec)
                              }, isLookingUp ? '补查中…' : (rec.recordStatus === 'under_review' || rec.recordStatus === 'submitted' || rec.recordStatus === 'unknown' ? '查发布状态与链接' : '单项补查')) : null
                            )
                          )
                        );
                      })
                    )
                  )
                )
              );
            }),

        previewTrafficImg ? h('div', {
        className: 'pub-modal-mask',
        role: 'dialog',
        'aria-modal': 'true',
        'data-testid': 'traffic-img-preview-modal',
        onClick: (e) => { if (e.target === e.currentTarget) setPreviewTrafficImg(null); }
      },
        h('div', { className: 'pub-modal', style: { maxWidth: 460, textAlign: 'center' } },
          h('div', { className: 'vs-title' }, `引流图片预览 · ${previewTrafficImg.name}`),
          h('img', {
            src: previewTrafficImg.relativeUrl,
            alt: previewTrafficImg.name,
            style: { width: '100%', maxWidth: 380, aspectRatio: '1 / 1', borderRadius: 14, border: '1px solid #cbd5e1', margin: '8px auto', display: 'block' }
          }),
          previewTrafficImg.description ? h('div', { className: 'hint', style: { marginBottom: 10 } }, previewTrafficImg.description) : null,
          h('div', { className: 'pub-modal-foot', style: { justifyContent: 'center' } },
            h('button', {
              type: 'button',
              className: 'fbtn primary',
              onClick: () => {
                setTrafficState((prev) => ({
                  ...prev,
                  comment: {
                    ...prev.comment,
                    enabled: true,
                    imageId: previewTrafficImg.id,
                    methods: { ...(prev.comment?.methods || {}), image: true }
                  }
                }));
                setPreviewTrafficImg(null);
              }
            }, '选用这张引流图'),
            h('button', { type: 'button', className: 'fbtn ghost', onClick: () => setPreviewTrafficImg(null) }, '关闭')
          )
        )
      ) : null,

      renderManualCopyModal()
      );
    }

    const eds = bundle?.editions || {};
    const availableEdKeys = ['standard', 'starmap', 'alias'].filter((k) => eds[k]?.exists);
    const activeEdKey = eds[previewEdition]?.exists ? previewEdition : (availableEdKeys[0] || 'standard');
    const activeEd = eds[activeEdKey] || { edition: 'standard', label: '普通版', video: bundle?.video, cover: bundle?.cover, publishMeta: bundle?.publishMeta };
    const activeVid = activeEd.video || bundle?.video;
    const activeCov = activeEd.cover || bundle?.cover;

    return h('div', { className: 'pubpage' },
      // 独立「发文记录」主动入口条（支持随时进入与查看历史，不影响原方案 A 两栏布局）
      h('div', { className: 'pubrec-entry-bar' },
        h('div', { className: 'pubrec-entry-meta' },
          h('b', null, '发文记录与分享链接'),
          h('span', null, `已记录真实发布 ${globalRealPublishedCount} 条`),
          globalPendingLinkCount > 0
            ? h('span', { className: 'pub-badge warn' }, `${globalPendingLinkCount} 条日期/链接待补查`)
            : null
        ),
        h('button', {
          type: 'button',
          className: 'mini soft',
          'data-testid': 'open-publish-records-btn',
          onClick: () => openRecordsPage('all', 'all')
        }, '打开发文记录 →')
      ),
      bundleError ? h('div', { className: 'inlinewarn', style: { marginTop: 0 } }, bundleError) : null,
      !activeProjectId ? h('div', { className: 'pane-card' },
        h('div', { className: 'strip-empty' }, '请先在顶部选择已出片项目，或先在「导入素材 / 审阅稿件」完成成片后再进入四平台发布。')
      ) : null,

      // 1. 方案 A 主体两栏：左「选择账号 X / Y」 + 右「发布前确认 / N 个账号」
      h('div', { className: 'a-pub-split' },
        // 左栏：账号选择与四平台矩阵
        h('section', { className: 'a-pub-left-card', 'aria-label': '选择发布账号' },
          h('div', { className: 'a-col-head' },
            h('h2', { className: 'a-col-title' }, `选择账号 ${selectedIds.length} / ${accounts.length}`),
            h('div', { className: 'pub-head-acts' },
              h('button', { type: 'button', className: 'linkbtn', onClick: () => openAddModal(platFilter) }, '+ 添加账号'),
              h('button', { type: 'button', className: 'linkbtn', disabled: !visibleAccounts.length, onClick: selectVisibleAll }, '全选'),
              h('button', { type: 'button', className: 'linkbtn', disabled: !selectedIds.length, onClick: clearSelection }, '清空'),
              h('button', { type: 'button', className: 'mini', onClick: seed4x4SandboxAccounts }, '4×4 沙箱'),
              h('button', {
                type: 'button',
                className: 'mini',
                onClick: () => { void loadAccountsAndPlatforms(); void loadBundle(activeProjectId); void loadJobs(activeProjectId); }
              }, '刷新')
            )
          ),

          // 平台筛选胶囊（抖音 / 视频号 / 快手 / 小红书）
          h('div', { className: 'a-plat-filters', role: 'tablist', 'aria-label': '按平台筛选账号' },
            h('button', {
              type: 'button',
              className: `a-plat-filter ${platFilter === 'all' ? 'on' : ''}`,
              onClick: () => setPlatFilter('all')
            }, `全部 (${accounts.length})`),
            ['douyin', 'channels', 'kuaishou', 'xiaohongshu'].map((pid) => {
              const pInfo = platMap[pid];
              const cnt = (accountsByPlatform[pid] || []).length;
              return h('button', {
                key: pid,
                type: 'button',
                className: `a-plat-filter ${platFilter === pid ? 'on' : ''}`,
                title: pInfo?.statusLabel || '',
                onClick: () => setPlatFilter(pid)
              }, `${pInfo?.name || PLAT_NAMES[pid]} (${cnt})`);
            })
          ),

          selectedRealHasSandbox ? h('div', { className: 'inlinewarn', style: { marginTop: 0 } },
            '已勾选包含「沙箱模拟账号」的目标，真实发布模式下禁止使用模拟账号；请勾选右侧「沙箱模拟模式」或取消勾选模拟账号。'
          ) : null,

          visibleAccounts.length === 0
            ? h('div', { className: 'strip-empty' },
                platFilter === 'all'
                  ? '暂无平台账号，点击上方「+ 添加账号」添加隔离会话账号，或点「4×4 沙箱」生成模拟矩阵。'
                  : `暂无${PLAT_NAMES[platFilter] || platFilter}账号，点击「+ 添加账号」添加（支持 3–4 个及以上）。`
              )
            : h('div', { className: 'a-acc-rows' },
                visibleAccounts.map((acc) => {
                  const checked = selectedIds.includes(acc.id);
                  const r = resolveTargetMeta(acc);
                  const auth = AUTH_META[acc.authStatus] || AUTH_META.unauthorized;
                  const plat = platMap[acc.platform] || { name: PLAT_NAMES[acc.platform] || acc.platform };
                  const busyThis = busyAccountId === acc.id;
                  const canStarmap = acc.platform === 'douyin' && acc.role === 'main_starmap' && acc.starmapEligible;
                  const isMainDouyin = acc.platform === 'douyin' && acc.role === 'main_starmap';
                  const isOpen = !!expandedAccs[acc.id];
                  return h('div', { key: acc.id, className: `a-acc-row-wrap ${checked ? 'selected' : ''}` },
                    h('div', { className: 'a-acc-row' },
                      h('input', {
                        type: 'checkbox',
                        checked,
                        'aria-label': `选择账号 ${plat.name} ${acc.label}`,
                        onChange: () => toggleSelect(acc.id)
                      }),
                      h('span', { className: 'a-acc-plat' }, plat.name || PLAT_NAMES[acc.platform]),
                      h('span', { className: 'a-acc-label', title: `${acc.label}（身份：${acc.verifiedIdentity || acc.expectedIdentity || '未绑定'}）` }, acc.label),
                      h('span', { className: 'a-acc-role', title: r.roleEditionLabel }, r.roleEditionLabel),
                      h('div', { className: 'a-acc-right' },
                        h('span', { className: `a-acc-mode-tag ${r.modeActionLabel !== '手动评论' ? 'active' : ''}` }, r.modeActionLabel),
                        h('span', { className: `pub-badge ${auth.cls}` }, auth.text),
                        h('button', {
                          type: 'button',
                          className: 'linkbtn',
                          onClick: () => setExpandedAccs((prev) => ({ ...prev, [acc.id]: !prev[acc.id] }))
                        }, isOpen ? '收起' : '参数')
                      )
                    ),
                    // 次级状态与快捷操作行
                    h('div', { className: 'a-acc-subbar' },
                      h('span', null,
                        acc.sandbox ? h('span', { className: 'pub-chip sandbox', style: { marginRight: 6 } }, '沙箱') : null,
                        '身份：', acc.verifiedIdentity || acc.expectedIdentity || '未绑定昵称',
                        ' · 会话 ', h('code', null, acc.profileKey)
                      ),
                      h('span', { className: 'pub-head-acts', style: { gap: 4 } },
                        h('button', { type: 'button', className: 'linkbtn', disabled: busyThis, onClick: () => checkAuth(acc) }, busyThis ? '检测中…' : '检测登录'),
                        h('button', { type: 'button', className: 'linkbtn', disabled: busyThis, onClick: () => reauthorize(acc) }, '重新授权'),
                        h('button', { type: 'button', className: 'linkbtn', onClick: () => openEditModal(acc) }, '编辑'),
                        h('button', { type: 'button', className: 'linkbtn danger-txt', onClick: () => removeAccount(acc) }, '移除')
                      )
                    ),
                    // 展开的单账号覆写参数（完整保留 DUAN-13/15/20 逐号配置能力）
                    isOpen ? h('div', { className: 'a-acc-detail' },
                      h('div', { className: 'pub-ov-row' },
                        h('span', { className: 'hint' }, '推广模式'),
                        h('select', {
                          value: r.promotionType,
                          onChange: (e) => {
                            const nextPromo = e.target.value;
                            setOverride(acc.id, {
                              promotionType: nextPromo,
                              edition: defaultEditionForAccount(acc, nextPromo),
                              commentEnabled: nextPromo === 'alias' && acc.platform === 'douyin'
                            });
                          }
                        },
                          canStarmap ? h('option', { value: 'starmap' }, '星图任务挂载（仅主号）') : null,
                          !isMainDouyin ? h('option', { value: 'alias' }, acc.platform === 'douyin' ? '别名推广（番茄入库别名）' : '别名推广（逐号确认后提交，可能拒审）') : null,
                          h('option', { value: 'none' }, '站内合规发布（无站外导流）')
                        )
                      ),
                      h('div', { className: 'pub-ov-row' },
                        h('span', { className: 'hint' }, '成片版本'),
                        h('select', {
                          value: r.edition,
                          onChange: (e) => setOverride(acc.id, { edition: e.target.value })
                        },
                          h('option', { value: 'starmap' }, '星图版（官方挂载）'),
                          h('option', { value: 'alias' }, '别名分佣版（顶部《别名》+左侧贴字）'),
                          h('option', { value: 'standard' }, '普通版（原行为 final.mp4）')
                        )
                      ),
                      r.promotionType !== 'none' ? h('div', { className: 'pub-ov-row' },
                        h('span', { className: 'hint' }, r.promotionType === 'starmap' ? '星图任务' : '入库别名'),
                        h('input', {
                          type: 'text',
                          value: r.taskName,
                          placeholder: r.promotionType === 'starmap' ? '必填：星图官方任务关键词' : '必填：番茄达人中心审核入库别名',
                          onChange: (e) => setOverride(acc.id, { taskName: e.target.value })
                        })
                      ) : null,
                      r.promotionType === 'alias' && r.contentLocked ? h('div', {
                        className: 'pub-ov-row',
                        'data-testid': `platform-content-${acc.id}`
                      },
                        h('span', { className: 'hint' }, acc.platform === 'douyin' ? '分佣主标题（自动）' : '视频号短标题（自动）'),
                        h('div', { style: { flex: 1, minWidth: 0 } },
                          h('div', { style: { fontWeight: 600, marginBottom: 3 } }, r.platformContent?.title || '（缺少已入库别名）'),
                          h('div', { className: 'hint', style: { whiteSpace: 'pre-wrap' } },
                            acc.platform === 'douyin'
                              ? `副标题（只放标签）：${r.platformContent?.description || ''}`
                              : `视频描述：${r.platformContent?.description || ''}`
                          ),
                          h('div', { className: 'hint', style: { marginTop: 3 } },
                            acc.platform === 'douyin'
                              ? '规则：主标题固定《别名名称》，第一个标签固定 #红果短剧，其余为短剧/题材标签'
                              : '规则：视频号独立发布内容（短标题 + 视频描述），不自动写入 #红果短剧 等站外导流词'
                          )
                        )
                      ) : (r.promotionType === 'alias' ? h('div', { className: 'pub-ov-row' },
                        h('span', { className: 'hint' }, '分佣标题'),
                        h('input', {
                          type: 'text',
                          value: r.customTitle,
                          placeholder: '追剧感受模板（不在标题硬加搜索指令）',
                          onChange: (e) => setOverride(acc.id, { title: e.target.value })
                        })
                      ) : null),
                      r.promotionType === 'alias' ? h(React.Fragment, null,
                        h('label', { className: 'pub-radio' },
                          h('input', {
                            type: 'checkbox',
                            checked: r.commentEnabled,
                            onChange: (e) => setOverride(acc.id, { commentEnabled: e.target.checked, pinEnabled: e.target.checked })
                          }),
                          ' 发布确认后由本账号发表评论并置顶核验'
                        ),
                        r.commentEnabled ? h('div', { className: 'pub-ov-row' },
                          h('span', { className: 'hint' }, '关键词主评'),
                          h('input', {
                            type: 'text',
                            value: r.commentText,
                            placeholder: '别名关键词主评论（如：凤鸣长安🌹），楼中楼引流由右侧多选项控制',
                            onChange: (e) => setOverride(acc.id, { commentText: e.target.value })
                          })
                        ) : null,
                        plat.commentPinNote ? h('div', { className: 'hint' }, '规则/权限：', plat.commentPinNote) : null
                      ) : null,
                      r.promotionType !== 'none' ? h('label', { className: 'pub-radio' },
                        h('input', {
                          type: 'checkbox',
                          checked: r.taskAuthorized,
                          onChange: (e) => setOverride(acc.id, { taskAuthorized: e.target.checked })
                        }),
                        r.promotionType === 'starmap' ? ' 已领星图任务并核对 40+ 涉老合规' : ' 已核验番茄任务有效期 / 渠道 / 入库别名'
                      ) : null,
                      h('label', { className: 'pub-radio' },
                        h('input', {
                          type: 'checkbox',
                          checked: r.commercialDisclosureConfirmed,
                          onChange: (e) => setOverride(acc.id, { commercialDisclosureConfirmed: e.target.checked })
                        }),
                        ' 保留平台要求的商业声明、版权信息与 AI 声明'
                      )
                    ) : null
                  );
                })
              )
        ),

        // 右栏：发布前确认 / N 个账号 (精准对齐 A.png 右侧卡片)
        h('aside', { className: 'a-pub-right-card', 'aria-label': '发布前确认' },
          h('div', { className: 'a-col-head' },
            h('h2', { className: 'a-col-title' }, `发布前确认 / ${selectedResolved.length} 个账号`),
            bundle ? h('span', { className: `pub-badge ${dryRun ? 'info' : 'warn'}` }, dryRun ? '沙箱模拟' : '真实平台') : null
          ),

          selectedResolved.length === 0
            ? h('div', { className: 'strip-empty' }, '请在左侧勾选需要发布的账号。未选账号不会发布。')
            : h(React.Fragment, null,
                h('div', { className: 'a-confirm-list' },
                  selectedResolved.map((r) => {
                    const summaryDesc = r.promotionType === 'starmap'
                      ? `${r.taskName || '星图任务'} · 官方挂载，不评论`
                      : (r.promotionType === 'alias'
                          ? `别名任务 · 《${r.taskName || '未填别名'}》 · ${r.trafficSummary || '未选引流'}`
                          : `${EDITION_LABELS[r.edition] || '普通版'} · 站内合规发布，手动评论`);
                    return h('div', { key: r.acc.id, className: 'a-confirm-item' },
                      h('b', null, r.acc.label), '  ', summaryDesc
                    );
                  })
                ),

                // 可内联编辑的标题与号主评论（对齐 A.png 的「标题 ... 编辑」和「号主评论 ... 编辑」）
                h('div', { className: 'a-inline-edit-row' },
                  h('span', { className: 'a-inline-edit-k' }, primaryAliasSel?.contentLocked ? (primaryAliasSel.acc.platform === 'douyin' ? '主标题' : '短标题') : '标题'),
                  editingInlineTitle && !primaryAliasSel?.contentLocked
                    ? h('div', { style: { flex: 1, display: 'flex', gap: 6 } },
                        h('input', {
                          type: 'text',
                          className: 'ti',
                          style: { height: 34 },
                          value: primaryAliasSel ? (primaryAliasSel.customTitle || title) : title,
                          maxLength: 55,
                          onChange: (e) => {
                            if (primaryAliasSel) setOverride(primaryAliasSel.acc.id, { title: e.target.value });
                            else setTitle(e.target.value);
                          }
                        }),
                        h('button', { type: 'button', className: 'mini soft', onClick: () => setEditingInlineTitle(false) }, '完成')
                      )
                    : h('div', { className: 'a-inline-edit-v' },
                        activeDisplayTitle, ' ',
                        primaryAliasSel?.contentLocked
                          ? h('span', { className: 'hint' }, primaryAliasSel.acc.platform === 'douyin' ? '（分佣自动：主标题《别名》+ 副标题仅标签）' : '（视频号独立内容自动生成）')
                          : h('button', { type: 'button', className: 'linkbtn', onClick: () => setEditingInlineTitle(true) }, '编辑')
                      )
                ),

                primaryAliasSel ? h('div', { className: 'a-inline-edit-row' },
                  h('span', { className: 'a-inline-edit-k' }, '关键词主评'),
                  editingInlineComment
                    ? h('div', { style: { flex: 1, display: 'flex', gap: 6 } },
                        h('input', {
                          type: 'text',
                          className: 'ti',
                          style: { height: 34 },
                          value: primaryAliasSel.commentText,
                          onChange: (e) => {
                            trafficDirtyRef.current.keyword = true;
                            setTrafficState((prev) => ({ ...prev, comment: { ...prev.comment, keywordText: e.target.value } }));
                            setOverride(primaryAliasSel.acc.id, { commentText: e.target.value });
                          }
                        }),
                        h('button', { type: 'button', className: 'mini soft', onClick: () => setEditingInlineComment(false) }, '完成')
                      )
                    : h('div', { className: 'a-inline-edit-v' },
                        activeDisplayComment, ' ',
                        h('button', { type: 'button', className: 'linkbtn', onClick: () => setEditingInlineComment(true) }, '编辑')
                      )
                ) : null,

                // 核对清单（对齐 A.png 蓝色 √ 核对行）
                h('div', { className: 'a-check-lines' },
                  h('div', { className: 'a-check-line' }, '√ 已核对身份、成片、商业及 AI 声明'),
                  hasAliasSelected ? h('div', { className: 'a-check-line' },
                    autoCommentLabels.length
                      ? `√ ${autoCommentLabels.join('、')} 将按下方所选引流方式执行（${summarizeTrafficState(trafficState, trafficImages)}）`
                      : '√ 当前所选账号均不触发自动评论区引流'
                  ) : null
                ),

                selectedResolved.filter((r) => r.contentLocked).length ? h('div', {
                  className: 'pane-card',
                  'data-testid': 'platform-content-preview',
                  style: { marginTop: 8, marginBottom: 4, padding: '10px 12px', background: '#f8fbff', border: '1px solid #dbeafe', borderRadius: 10 }
                },
                  h('div', { style: { fontWeight: 700, fontSize: 13, marginBottom: 6 } }, '平台发布内容（按平台自动生成，与发布前确认一致）'),
                  selectedResolved.filter((r) => r.contentLocked).map((r) => h('div', {
                    key: `content-${r.acc.id}`,
                    'data-testid': `content-preview-${r.acc.platform}-${r.acc.id}`,
                    style: { marginBottom: 8, paddingBottom: 6, borderBottom: '1px dashed #dbeafe' }
                  },
                    h('div', { className: 'hint', style: { fontWeight: 600, marginBottom: 2 } },
                      `${PLAT_NAMES[r.acc.platform] || r.acc.platform} · ${r.acc.label} · ${r.acc.platform === 'douyin' ? '抖音分佣内容' : '视频号独立发布内容'}`
                    ),
                    h('div', null, h('b', null, r.acc.platform === 'douyin' ? '主标题：' : '短标题：'), r.platformContent?.title || '（缺少已入库别名）'),
                    h('div', { className: 'hint', style: { whiteSpace: 'pre-wrap', marginTop: 2 } },
                      r.acc.platform === 'douyin' ? '副标题（仅标签）：' : '视频描述：',
                      r.platformContent?.description || ''
                    ),
                    h('div', { className: 'hint', style: { marginTop: 2 } },
                      '标签：', (r.platformContent?.hashtags || []).map((tag) => `#${tag}`).join(' ')
                    )
                  ))
                ) : null
              ),

          // ── 引流选项面板（仅别名推广出现；多选：合集引流 + 评论区[文字/图片/藏头诗] + 标题引流） ──
          (() => {
            if (!hasAliasSelected) return null;
            const cMethods = trafficState.comment?.methods || {};
            const anyCommentSub = !!(cMethods.text || cMethods.image || cMethods.acrostic);
            const commentGroupChecked = !!(trafficState.comment?.enabled && anyCommentSub);
            const cleanTopicVal = String(trafficState.titleTopic?.topic || '').replace(/^#+/, '').trim();
            const topicDirectiveInvalid = trafficState.titleTopic?.enabled && DIRECTIVE_TOPIC_RE.test(cleanTopicVal);
            const toggleCommentSub = (key, nextVal) => {
              setTrafficState((prev) => {
                const nextMethods = { ...(prev.comment?.methods || {}), [key]: !!nextVal };
                const anyOn = !!(nextMethods.text || nextMethods.image || nextMethods.acrostic);
                return {
                  ...prev,
                  comment: {
                    ...prev.comment,
                    enabled: anyOn,
                    methods: nextMethods
                  }
                };
              });
            };
            const toggleCommentGroup = (checked) => {
              setTrafficState((prev) => {
                const prevM = prev.comment?.methods || {};
                const hasAny = !!(prevM.text || prevM.image || prevM.acrostic);
                return {
                  ...prev,
                  comment: {
                    ...prev.comment,
                    enabled: !!checked,
                    methods: checked
                      ? (hasAny ? prevM : { text: true, image: false, acrostic: false })
                      : { text: false, image: false, acrostic: false }
                  }
                };
              });
            };
            const resetDefaultTraffic = () => {
              const aliasFallback = String(bundle?.editions?.alias?.meta?.aliasName || bundle?.editionSettings?.aliasConfig?.aliasName || primaryAliasSel?.taskName || '').trim();
              trafficDirtyRef.current = { colName: false, colDesc: false, keyword: false };
              setTrafficState(makeDefaultTrafficState(aliasFallback));
              notify('已恢复默认引流选项：合集引流 + 评论区文字引流 + 标题引流');
            };
            return h('section', { className: 'trf-panel', 'data-testid': 'traffic-options-panel', 'aria-label': '引流选项设置' },
              h('div', { className: 'trf-head' },
                h('div', null,
                  h('div', { className: 'trf-title' }, '引流选项（支持多选 · 仅别名分佣号生效）'),
                  h('div', { className: 'trf-summary', 'data-testid': 'traffic-summary-text' }, summarizeTrafficState(trafficState, trafficImages))
                ),
                h('button', { type: 'button', className: 'linkbtn', 'data-testid': 'traffic-reset-default', onClick: resetDefaultTraffic }, '恢复默认')
              ),

              // 1. 合集引流
              h('div', { className: `trf-item ${trafficState.collection?.enabled ? 'on' : ''}` },
                h('label', { className: 'trf-check-row' },
                  h('input', {
                    type: 'checkbox',
                    'data-testid': 'traffic-opt-collection',
                    checked: !!trafficState.collection?.enabled,
                    onChange: (e) => setTrafficState((prev) => ({
                      ...prev,
                      collection: { ...prev.collection, enabled: e.target.checked }
                    }))
                  }),
                  h('span', { className: 'trf-item-name' }, '合集引流'),
                  h('span', { className: 'trf-tag' }, '默认开启'),
                  h('span', { className: 'trf-desc' }, '归入同别名作品合集，形成主页稳定入口')
                ),
                trafficState.collection?.enabled ? h('div', { className: 'trf-subbox' },
                  h('div', { className: 'trf-field-grid' },
                    h('input', {
                      type: 'text',
                      className: 'ti trf-input',
                      'data-testid': 'traffic-collection-name',
                      value: trafficState.collection?.name || '',
                      maxLength: 40,
                      placeholder: '合集标题（默认取别名名称）',
                      onChange: (e) => {
                        trafficDirtyRef.current.colName = true;
                        setTrafficState((prev) => ({ ...prev, collection: { ...prev.collection, name: e.target.value } }));
                      }
                    }),
                    h('input', {
                      type: 'text',
                      className: 'ti trf-input',
                      'data-testid': 'traffic-collection-desc',
                      value: trafficState.collection?.description || '',
                      maxLength: 120,
                      placeholder: '合集简介（可选，不含真实剧名）',
                      onChange: (e) => {
                        trafficDirtyRef.current.colDesc = true;
                        setTrafficState((prev) => ({ ...prev, collection: { ...prev.collection, description: e.target.value } }));
                      }
                    })
                  )
                ) : null
              ),

              // 2. 评论区引流（含文字引流法、图片引流法、藏头诗引流法）
              h('div', { className: `trf-item ${commentGroupChecked ? 'on' : ''}` },
                h('label', { className: 'trf-check-row' },
                  h('input', {
                    type: 'checkbox',
                    'data-testid': 'traffic-opt-comment',
                    checked: commentGroupChecked,
                    onChange: (e) => toggleCommentGroup(e.target.checked)
                  }),
                  h('span', { className: 'trf-item-name' }, '评论区引流'),
                  h('span', { className: 'trf-tag' }, '三法可多选'),
                  h('span', { className: 'trf-desc' }, '先评关键词并置顶，再用所选方法回复该评论')
                ),
                h('div', { className: 'trf-subbox' },
                  h('div', { className: 'trf-keyword-row' },
                    h('span', { className: 'hint', style: { whiteSpace: 'nowrap' } }, '关键词主评'),
                    h('input', {
                      type: 'text',
                      className: 'ti trf-input',
                      'data-testid': 'traffic-comment-keyword',
                      value: trafficState.comment?.keywordText || '',
                      maxLength: 100,
                      placeholder: '例如：凤鸣长安🌹',
                      onChange: (e) => {
                        trafficDirtyRef.current.keyword = true;
                        setTrafficState((prev) => ({ ...prev, comment: { ...prev.comment, keywordText: e.target.value } }));
                      }
                    }),
                    h('label', { className: 'pub-radio', style: { whiteSpace: 'nowrap' } },
                      h('input', {
                        type: 'checkbox',
                        'data-testid': 'traffic-comment-pin',
                        checked: !!trafficState.comment?.pinEnabled,
                        onChange: (e) => setTrafficState((prev) => ({
                          ...prev,
                          comment: { ...prev.comment, pinEnabled: e.target.checked }
                        }))
                      }),
                      ' 置顶核验'
                    )
                  ),

                  // 2a. 文字引流法
                  h('div', { className: `trf-submethod ${cMethods.text ? 'on' : ''}` },
                    h('div', { className: 'trf-submethod-head' },
                      h('label', { className: 'trf-check-row' },
                        h('input', {
                          type: 'checkbox',
                          'data-testid': 'traffic-opt-comment-text',
                          checked: !!cMethods.text,
                          onChange: (e) => toggleCommentSub('text', e.target.checked)
                        }),
                        h('span', { className: 'trf-sub-name' }, '文字引流法'),
                        h('span', { className: 'trf-tag' }, '默认开启'),
                        h('span', { className: 'trf-desc' }, '单字拆字 + 三朵小花逐条回复关键词主评')
                      ),
                      cMethods.text ? h('div', { className: 'trf-preset-pills' },
                        Object.values(TRAFFIC_TEXT_PRESETS).map((pr) => h('button', {
                          key: pr.id,
                          type: 'button',
                          className: `trf-pill ${trafficState.comment?.textStyle === pr.id ? 'on' : ''}`,
                          onClick: () => setTrafficState((prev) => ({
                            ...prev,
                            comment: { ...prev.comment, textStyle: pr.id, textRepliesText: pr.lines.join('\n') }
                          }))
                        }, pr.id === 'homophone' ? '谐音表情版' : '纯单字版'))
                      ) : null
                    ),
                    cMethods.text ? h('textarea', {
                      className: 'ta trf-ta',
                      'data-testid': 'traffic-text-replies',
                      rows: 4,
                      value: trafficState.comment?.textRepliesText || '',
                      onChange: (e) => setTrafficState((prev) => ({
                        ...prev,
                        comment: { ...prev.comment, textRepliesText: e.target.value }
                      })),
                      placeholder: '每行一条回复，例如：\n红🌹🌹🌹\n🍎🌹🌹🌹\n短🌹🌹🌹\n剧🌹🌹🌹'
                    }) : null
                  ),

                  // 2b. 图片引流法（5 张教学视频风格卡通图标引流图直接陈列供选择）
                  h('div', { className: `trf-submethod ${cMethods.image ? 'on' : ''}` },
                    h('label', { className: 'trf-check-row' },
                      h('input', {
                        type: 'checkbox',
                        'data-testid': 'traffic-opt-comment-image',
                        checked: !!cMethods.image,
                        onChange: (e) => toggleCommentSub('image', e.target.checked)
                      }),
                      h('span', { className: 'trf-sub-name' }, '图片引流法'),
                      h('span', { className: 'trf-desc' }, '用所选引流图回复关键词主评（5 张可选，点图即选）')
                    ),
                    h('div', { className: 'trf-img-grid', 'data-testid': 'traffic-image-grid' },
                      trafficImages.map((img) => {
                        const isPicked = (trafficState.comment?.imageId || DEFAULT_TRAFFIC_IMAGES[0].id) === img.id;
                        return h('div', {
                          key: img.id,
                          className: `trf-img-card ${isPicked ? 'picked' : ''} ${cMethods.image ? 'active-mode' : ''}`,
                          'data-testid': `traffic-img-card-${img.id}`,
                          role: 'button',
                          tabIndex: 0,
                          onClick: () => {
                            setTrafficState((prev) => ({
                              ...prev,
                              comment: {
                                ...prev.comment,
                                enabled: true,
                                imageId: img.id,
                                methods: { ...(prev.comment?.methods || {}), image: true }
                              }
                            }));
                          },
                          onKeyDown: (e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              setTrafficState((prev) => ({
                                ...prev,
                                comment: {
                                  ...prev.comment,
                                  enabled: true,
                                  imageId: img.id,
                                  methods: { ...(prev.comment?.methods || {}), image: true }
                                }
                              }));
                            }
                          }
                        },
                          h('div', { className: 'trf-img-thumb-wrap' },
                            h('img', {
                              src: img.relativeUrl,
                              alt: img.name,
                              className: 'trf-img-thumb'
                            }),
                            isPicked && cMethods.image ? h('span', { className: 'trf-img-check' }, '✓') : null,
                            h('button', {
                              type: 'button',
                              className: 'trf-img-zoom',
                              title: `放大查看 ${img.name}`,
                              onClick: (e) => {
                                e.stopPropagation();
                                setPreviewTrafficImg(img);
                              }
                            }, '🔍')
                          ),
                          h('div', { className: 'trf-img-name' }, img.name)
                        );
                      })
                    )
                  ),

                  // 2c. 藏头诗引流法
                  h('div', { className: `trf-submethod ${cMethods.acrostic ? 'on' : ''}` },
                    h('div', { className: 'trf-submethod-head' },
                      h('label', { className: 'trf-check-row' },
                        h('input', {
                          type: 'checkbox',
                          'data-testid': 'traffic-opt-comment-acrostic',
                          checked: !!cMethods.acrostic,
                          onChange: (e) => toggleCommentSub('acrostic', e.target.checked)
                        }),
                        h('span', { className: 'trf-sub-name' }, '藏头诗引流法'),
                        h('span', { className: 'trf-desc' }, '每行首字竖读即「红果短剧」')
                      ),
                      cMethods.acrostic ? h('div', { className: 'trf-preset-pills' },
                        Object.values(TRAFFIC_ACROSTIC_PRESETS).map((pr) => h('button', {
                          key: pr.id,
                          type: 'button',
                          className: `trf-pill ${trafficState.comment?.acrosticPreset === pr.id ? 'on' : ''}`,
                          onClick: () => setTrafficState((prev) => ({
                            ...prev,
                            comment: { ...prev.comment, acrosticPreset: pr.id, acrosticText: pr.text }
                          }))
                        }, pr.id === 'poetic' ? '追剧诗意版' : '视频同款直白版'))
                      ) : null
                    ),
                    cMethods.acrostic ? h('textarea', {
                      className: 'ta trf-ta',
                      'data-testid': 'traffic-acrostic-text',
                      rows: 5,
                      value: trafficState.comment?.acrosticText || '',
                      onChange: (e) => setTrafficState((prev) => ({
                        ...prev,
                        comment: { ...prev.comment, acrosticText: e.target.value }
                      }))
                    }) : null
                  )
                )
              ),

              // 3. 标题引流
              h('div', { className: `trf-item ${trafficState.titleTopic?.enabled ? 'on' : ''}` },
                h('label', { className: 'trf-check-row' },
                  h('input', {
                    type: 'checkbox',
                    'data-testid': 'traffic-opt-title-topic',
                    checked: !!trafficState.titleTopic?.enabled,
                    onChange: (e) => setTrafficState((prev) => ({
                      ...prev,
                      titleTopic: { ...prev.titleTopic, enabled: e.target.checked }
                    }))
                  }),
                  h('span', { className: 'trf-item-name' }, '标题引流'),
                  h('span', { className: 'trf-tag' }, '默认开启'),
                  h('span', { className: 'trf-desc' }, '发布时在标题/描述自动附带纯平台名话题')
                ),
                trafficState.titleTopic?.enabled ? h('div', { className: 'trf-subbox' },
                  h('div', { className: 'trf-topic-row' },
                    h('span', { className: 'trf-hash' }, '#'),
                    h('input', {
                      type: 'text',
                      className: 'ti trf-input',
                      'data-testid': 'traffic-title-topic-input',
                      value: trafficState.titleTopic?.topic || '',
                      maxLength: 24,
                      placeholder: '红果短剧',
                      onChange: (e) => setTrafficState((prev) => ({
                        ...prev,
                        titleTopic: { ...prev.titleTopic, topic: e.target.value.replace(/^#+/, '') }
                      }))
                    }),
                    h('span', { className: 'hint' }, '仅写纯平台名，禁写 #来红果短剧看')
                  ),
                  topicDirectiveInvalid ? h('div', { className: 'pub-err', style: { marginTop: 4 } }, '话题不能含引导指令（如「来红果短剧看」），请改为纯平台名「红果短剧」') : null
                ) : null
              )
            );
          })(),

          // 封面来源选择：第 5 步确认成片封面（含更换后的自定义封面）/ 番茄页面原剧封面 / 本地文件
          bundle ? (() => {
            const localCoverPath = coverSource === 'local_file' && localCover?.relativePath ? localCover.relativePath : '';
            const fanqieCoverPath = coverSource === 'fanqie_poster' && bundle.fanqiePoster?.exists ? (bundle.fanqiePoster.relativePath || '') : '';
            const selectedCoverEditions = selectedResolved.map((r) => r.edition);
            const coverEditionKey = selectedCoverEditions.includes(activeEdKey)
              ? activeEdKey
              : (selectedCoverEditions.includes(previewEdition) ? previewEdition : (selectedCoverEditions[0] || activeEdKey));
            const coverEditionInfo = (bundle.editions || {})[coverEditionKey] || null;
            const coverEditionLabel = EDITION_LABELS[coverEditionKey] || coverEditionKey;
            const coverEditionCustom = !!(coverEditionInfo?.cover?.custom);
            const editionCoverPath = coverSource === 'video_frame'
              ? (coverEditionInfo?.cover?.relativePath || bundle.cover?.relativePath || '')
              : '';
            const previewPath = localCoverPath || fanqieCoverPath || editionCoverPath;
            const previewVersion = localCoverPath ? (localCover?.fingerprint || '') : '';
            return h('div', {
              'data-testid': 'publish-cover-source-box',
              style: {
                display: 'flex',
                alignItems: 'center',
                gap: 10,
                padding: '8px 10px',
                borderRadius: 10,
                background: '#f8fbff',
                border: '1px solid #dbeafe'
              }
            },
              previewPath ? h('img', {
                key: `${previewPath}:${previewVersion}`,
                src: artifactUrl(bundle.project.id, previewPath) + (previewVersion ? `?v=${encodeURIComponent(previewVersion)}` : ''),
                alt: '当前发布封面',
                title: '当前发布封面预览',
                'data-testid': 'publish-cover-preview',
                style: { width: 40, height: 54, objectFit: 'cover', borderRadius: 6, border: '1px solid #cbd5e1', flexShrink: 0 }
              }) : null,
              h('div', { style: { flex: 1, minWidth: 0 } },
                h('div', { style: { fontSize: 12, fontWeight: 600, color: '#0f172a', marginBottom: 4 } }, '发布封面来源'),
                h('div', { style: { display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'center' } },
                  h('label', { className: 'pub-radio' },
                    h('input', {
                      type: 'radio',
                      name: 'pubCoverSource',
                      'data-testid': 'cover-source-video',
                      checked: coverSource === 'video_frame',
                      onChange: () => setCoverSource('video_frame')
                    }),
                    ' 第 5 步确认成片封面（默认）'
                  ),
                  bundle.fanqiePoster?.exists ? h('label', { className: 'pub-radio' },
                    h('input', {
                      type: 'radio',
                      name: 'pubCoverSource',
                      'data-testid': 'cover-source-fanqie',
                      checked: coverSource === 'fanqie_poster',
                      onChange: () => setCoverSource('fanqie_poster')
                    }),
                    ' 番茄页面原剧封面'
                  ) : null,
                  h('label', { className: 'pub-radio' },
                    h('input', {
                      type: 'radio',
                      name: 'pubCoverSource',
                      'data-testid': 'cover-source-local',
                      checked: coverSource === 'local_file',
                      onChange: () => {
                        if (localCover?.exists) setCoverSource('local_file');
                        else if (localCoverInputRef.current) localCoverInputRef.current.click();
                      }
                    }),
                    ' 本地文件'
                  )
                ),
                h('input', {
                  ref: localCoverInputRef,
                  type: 'file',
                  accept: 'image/jpeg,image/png,image/webp',
                  'data-testid': 'publish-local-cover-input',
                  style: { display: 'none' },
                  onChange: (e) => {
                    const file = e.target.files && e.target.files[0];
                    e.target.value = '';
                    if (file) void uploadLocalCover(file);
                  }
                }),
                coverSource === 'local_file' && localCover?.exists ? h('div', { style: { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 4 } },
                  h('span', { className: 'hint', 'data-testid': 'publish-local-cover-name' }, `已选本地封面：${localCover.fileName || '本地图片'}`),
                  h('button', {
                    type: 'button',
                    className: 'linkbtn',
                    disabled: localCoverBusy,
                    onClick: () => { if (localCoverInputRef.current) localCoverInputRef.current.click(); }
                  }, localCoverBusy ? '处理中…' : '更换本地图片'),
                  h('button', {
                    type: 'button',
                    className: 'linkbtn',
                    disabled: localCoverBusy,
                    onClick: () => { void removeLocalCover(); }
                  }, '移除')
                ) : null,
                coverSource !== 'local_file' && localCover?.exists ? h('div', { className: 'hint', style: { marginTop: 4 } }, '已保存本地封面图，选择「本地文件」即可切换使用。') : null,
                h('div', { className: 'hint', style: { marginTop: 4 } }, `默认使用第 5 步「确认成片」已确认的封面（当前：${coverEditionLabel}${coverEditionCustom ? ' · 自定义封面' : ''}）；选择本地文件仅用于本次发布上传封面，不改动成片与已确认的封面。支持 JPG/PNG/WEBP，15 MB 以内。`),
                coverSource === 'fanqie_poster' ? h('div', { className: 'hint', style: { marginTop: 3, color: '#b45309' } }, '提示：原剧海报图面可能含原剧名，别名分佣发布请确认当期任务规则允许；上传时自动转为平台兼容 PNG 格式。') : null
              )
            );
          })() : null,
          // 执行方式与沙箱开关（保留全部安全门控）
          h('div', { className: 'pub-mode-bar' },
            h('label', { className: 'pub-radio' },
              h('input', { type: 'radio', name: 'pubMode', checked: mode === 'fill', onChange: () => setMode('fill') }),
              ' 填表待确认 (fill)'
            ),
            h('label', { className: 'pub-radio' },
              h('input', { type: 'radio', name: 'pubMode', checked: mode === 'draft', onChange: () => setMode('draft') }),
              ' 存草稿 (draft)'
            ),
            h('label', { className: 'pub-radio' },
              h('input', { type: 'radio', name: 'pubMode', checked: mode === 'publish', onChange: () => setMode('publish') }),
              ' 完整提交 (publish)'
            )
          ),
          h('div', { style: { display: 'flex', gap: 12, flexWrap: 'wrap' } },
            h('label', { className: 'pub-radio' },
              h('input', { type: 'checkbox', checked: dryRun, onChange: (e) => setDryRun(e.target.checked) }),
              ' 沙箱模拟（不操作真实账号）'
            ),
            h('label', { className: 'pub-radio' },
              h('input', { type: 'checkbox', checked: allowDuplicate, onChange: (e) => setAllowDuplicate(e.target.checked) }),
              ' 忽略历史去重'
            )
          ),

          // 主确认按钮（点击先走 /publish/preflight 预检并弹出最终核对弹窗，绝不误触真实发布）
          h('button', {
            type: 'button',
            className: 'fbtn primary full',
            disabled: !activeProjectId || !bundle?.video || !selectedIds.length || selectedRealHasSandbox,
            onClick: openConfirmation
          }, selectedIds.length ? `确认发布至 ${selectedIds.length} 个账号` : '请先在左侧勾选账号'),

          // 折叠区：成片版本与公共文案编辑（成片确认已在「5 确认成片」完成，这里不再重复确认）
          bundle ? h('details', { className: 'a-details' },
            h('summary', null, `成片版本与公共文案（当前：${EDITION_LABELS[activeEdKey] || activeEdKey}${activeEd?.stale ? ' · 已失效' : ''}）`),
            h('div', { className: 'a-details-body' },
              availableEdKeys.length > 0 ? h('div', { className: 'pub-ed-tabs' },
                ['standard', 'starmap', 'alias'].map((k) => {
                  const info = eds[k];
                  if (!info?.exists && k !== 'standard' && !bundle.hasMultipleEditions) return null;
                  return h('button', {
                    key: k,
                    type: 'button',
                    className: `pub-ed-tab ${activeEdKey === k ? 'on' : ''} ${info?.stale ? 'stale' : ''}`,
                    disabled: !info?.exists,
                    onClick: () => setPreviewEdition(k)
                  },
                    EDITION_LABELS[k] || k, ' ',
                    !info?.exists
                      ? h('span', { className: 'pub-badge muted' }, '未导出')
                      : (info.stale ? h('span', { className: 'pub-badge bad' }, '已失效') : null)
                  );
                })
              ) : null,
              activeVid ? h('div', { className: 'pub-confirm-bar' },
                h('div', { className: 'pub-video-meta' },
                  h('div', null, h('b', null, `${EDITION_LABELS[activeEdKey] || activeEdKey} · ${activeVid.name}`), ' · ', fmtBytes(activeVid.size)),
                  activeEd.stale ? h('div', { className: 'pub-err' }, activeEd.staleReason) : null
                )
              ) : null,
              h('label', { className: 'pub-lbl' }, '话题标签（逗号分隔）'),
              h('input', {
                type: 'text',
                className: 'ti',
                value: hashtagsText,
                onChange: (e) => setHashtagsText(e.target.value),
                placeholder: '例如：短剧解说, 反转剧情'
              }),
              h('label', { className: 'pub-lbl' }, '作品描述'),
              h('textarea', {
                className: 'ta',
                style: { minHeight: 64 },
                value: description,
                maxLength: 900,
                onChange: (e) => setDescription(e.target.value),
                placeholder: '输入作品描述（保留商业与 AI 声明）'
              })
            )
          ) : null
        )
      ),

      // 2. 暖橙色上批回执/异常快修条（精准对齐 A.png 底部暖橙条）
      highlightReceipt ? (() => {
        const { job, item, isWarn } = highlightReceipt;
        const pLabel = item.steps?.publish?.stateLabel || (RECEIPT_STATE_META[item.receipt?.receiptState]?.text) || '已提交';
        const cLabel = item.steps?.comment ? (COMMENT_STEP_META[item.steps.comment.state]?.text || item.steps.comment.state) : '';
        const pinLabel = item.steps?.pin ? (item.steps.pin.state === 'commented_not_pinned' ? '未置顶' : (PIN_STEP_META[item.steps.pin.state]?.text || item.steps.pin.state)) : '';
        const chain = [pLabel, cLabel && cLabel !== '不适用' ? cLabel : '', pinLabel && pinLabel !== '不适用' ? pinLabel : ''].filter(Boolean).join('  →  ');
        const reason = item.steps?.pin?.reason || item.steps?.comment?.reason || item.errorMessage || item.receipt?.summary || '';
        const retryText = item.status === 'commented_not_pinned'
          ? '仅重试置顶'
          : (item.status === 'comment_failed' ? '仅补评论与置顶' : '重试该账号');
        return h('div', { className: `a-receipt-alert ${isWarn ? '' : 'ok'}` },
          h('div', { style: { minWidth: 0, flex: 1 } },
            h('div', { className: 'a-receipt-alert-title' },
              `上批回执 / ${item.platformName || PLAT_NAMES[item.platform]} ${item.accountLabel}   ${chain}`
            ),
            reason ? h('div', { className: 'a-receipt-alert-desc' }, reason) : null
          ),
          RETRYABLE_SET.has(item.status) ? h('button', {
            type: 'button',
            className: 'fbtn soft',
            onClick: () => retryItem(job.id, item)
          }, retryText) : null
        );
      })() : null,

      // 3. 底部规则提示与原抖音单号入口（对齐 A.png 最底行）
      h('div', { className: 'a-pub-foot-hints' },
        h('span', null, '未选账号不会发布  ·  普通版需另行确认  ·  身份或任务权限未核实时暂停执行'),
        onLegacyDouyinFill && bundle?.video ? h('button', {
          type: 'button',
          className: 'mini',
          title: '保留原单账号抖音填表流程（不经过多账号队列）',
          onClick: () => onLegacyDouyinFill()
        }, '原抖音单号填表') : null
      ),

      // 4. 完整发布批次与三步回执记录（完整保留 DUAN-15/20 查重/查询评论/重试/恢复/日志）
      h('div', { className: 'pane-card' },
        h('div', { className: 'vs-title pub-head-row' },
          h('span', null, `发布进度与三步回执记录（共 ${jobs.length} 批）`),
          h('button', { type: 'button', className: 'mini', onClick: () => loadJobs(activeProjectId) }, '刷新记录')
        ),
        jobs.length === 0
          ? h('div', { className: 'strip-empty' }, '暂无发布批次记录。勾选账号并确认发布后，这里实时展示每个账号的 ① 发布 / ② 号主评论 / ③ 置顶核验 回执。')
          : h('div', { className: 'pub-job-list' },
              jobs.slice(0, 12).map((job) => {
                const c = job.counts || {};
                const hasInterrupted = (job.items || []).some((i) => i.status === 'interrupted');
                const hasSubmitInterrupted = (job.items || []).some((i) => i.status === 'interrupted' && i.needsDuplicateCheck);
                return h('div', { key: job.id, className: 'pub-job-card' },
                  h('div', { className: 'pub-job-head' },
                    h('div', null,
                      h('b', null, job.projectName), ' · ', h('code', null, job.id), ' · ',
                      h('span', { className: `pub-badge ${job.dryRun ? 'warn' : 'info'}` }, job.dryRun ? '沙箱模拟' : '真实执行'), ' ',
                      h('span', { className: 'pub-chip' }, job.mode === 'publish' ? 'publish 提交' : (job.mode === 'draft' ? 'draft 草稿' : 'fill 填表'))
                    ),
                    h('div', { className: 'pub-head-acts' },
                      (!job.dryRun && job.status !== 'running' && ((job.recordSummary?.realPublishedCount || 0) > 0 || (job.recordSummary?.pendingVerifyCount || 0) > 0))
                        ? h('button', { type: 'button', className: 'mini soft', onClick: () => openRecordsPage(job.id, 'all') }, '发文记录 →')
                        : null,
                      job.status === 'running' ? h('button', { type: 'button', className: 'mini danger', onClick: () => cancelJob(job.id) }, '取消整批') : null,
                      hasInterrupted ? h('button', { type: 'button', className: 'fbtn primary', onClick: () => resumeJob(job) }, '重启恢复继续') : null
                    )
                  ),
                  hasSubmitInterrupted ? h('label', { className: 'pub-radio', style: { marginBottom: 6 } },
                    h('input', {
                      type: 'checkbox',
                      checked: !!dupChecked[job.id],
                      onChange: (e) => setDupChecked((prev) => ({ ...prev, [job.id]: e.target.checked }))
                    }),
                    ' 我已在对应平台作品管理核查，确认中断于提交阶段的账号未重复发布'
                  ) : null,
                  h('div', { className: 'hint', style: { marginBottom: 8 } },
                    `共 ${c.total || 0} 项 · 已完成 ${c.published || 0} · 已评论未置顶 ${c.commentedNotPinned || 0} · 审核中 ${c.underReview || 0} · 已提交 ${c.submitted || 0} · 草稿 ${c.draft || 0} · 待确认 ${c.awaitingConfirmation || 0} · 失败 ${(c.failed || 0) + (c.commentFailed || 0)} · 未知 ${c.unknown || 0}`
                  ),
                  h('div', { className: 'pub-item-list' },
                    (job.items || []).map((item) => {
                      const sm = STATUS_META[item.status] || { text: item.status, cls: 'muted' };
                      const rm = item.receipt?.receiptState ? RECEIPT_STATE_META[item.receipt.receiptState] : null;
                      const colStep = item.steps?.collection || null;
                      const colMeta = colStep ? (COLLECTION_STEP_META[colStep.state] || { text: colStep.state, cls: 'muted' }) : null;
                      const cStep = item.steps?.comment || null;
                      const pStep = item.steps?.pin || null;
                      const cMeta = cStep ? (COMMENT_STEP_META[cStep.state] || { text: cStep.state, cls: 'muted' }) : null;
                      const pMeta = pStep ? (PIN_STEP_META[pStep.state] || { text: pStep.state, cls: 'muted' }) : null;
                      const showLog = !!openLogs[item.itemId];
                      const needDupCheck = item.status === 'submitted_unverified' || item.status === 'unknown' || item.receipt?.receiptState === 'unknown' || item.needsDuplicateCheck;
                      const needCommentQuery = item.needsCommentCheck || item.status === 'comment_unverified' || item.status === 'pin_unverified';
                      const retryLabel = item.status === 'commented_not_pinned'
                        ? '仅重试置顶'
                        : (item.status === 'comment_failed' ? '仅补评论与置顶' : '重试');
                      return h('div', { key: item.itemId, className: 'pub-item-row' },
                        h('div', { className: 'pub-item-main' },
                          h('div', { className: 'pub-item-title' },
                            h('span', { className: 'pub-chip' }, item.platformName),
                            h('b', null, item.accountLabel),
                            item.edition ? h('span', { className: 'pub-chip gold' }, EDITION_LABELS[item.edition] || item.edition) : null,
                            h('span', { className: `pub-badge ${sm.cls}` }, sm.text),
                            rm ? h('span', { className: 'pub-chip' }, '回执:', rm.text) : null,
                            h('span', { className: 'hint' }, STAGE_LABELS[item.stage] || item.stage, ' · ', item.progress || 0, '%'),
                            item.attempts ? h('span', { className: 'hint' }, `第 ${item.attempts} 次`) : null
                          ),
                          h('div', { className: 'pbar', style: { margin: '6px 0' } },
                            h('i', { style: { width: `${Math.max(0, Math.min(100, Number(item.progress) || 0))}%` } })
                          ),
                          h('div', { className: 'hint' },
                            '推广：', PROMO_LABELS[item.promotionType] || item.promotionType,
                            item.taskName ? `（${item.taskName}）` : '',
                            ' · 身份：', item.verifiedIdentity || item.expectedIdentity || '—',
                            ' · 标题：', item.title
                          ),
                          item.steps ? h('div', { className: 'pub-steps-bar' },
                            h('div', { className: 'pub-step-pill' },
                              h('span', { className: 'pub-step-k' }, '① 发布'),
                              h('span', { className: `pub-badge ${rm ? rm.cls : 'muted'}` }, item.steps.publish?.stateLabel || (rm ? rm.text : '待发布')),
                              item.steps.publish?.postId ? h('code', null, item.steps.publish.postId) : null
                            ),
                            colStep && colStep.state !== 'not_applicable' ? h('div', { className: 'pub-step-pill' },
                              h('span', { className: 'pub-step-k' }, '合集引流'),
                              h('span', { className: `pub-badge ${colMeta ? colMeta.cls : 'muted'}` }, colMeta ? colMeta.text : colStep.state),
                              colStep.collectionName ? h('code', null, colStep.collectionName) : null,
                              colStep.reason ? h('span', { className: 'hint' }, colStep.reason) : null
                            ) : null,
                            h('div', { className: 'pub-step-pill' },
                              h('span', { className: 'pub-step-k' }, '② 评论引流'),
                              h('span', { className: `pub-badge ${cMeta ? cMeta.cls : 'muted'}` }, cMeta ? cMeta.text : '不适用'),
                              cStep?.commentId ? h('code', null, cStep.commentId) : null,
                              cStep?.reason ? h('span', { className: 'hint' }, cStep.reason) : null
                            ),
                            h('div', { className: 'pub-step-pill' },
                              h('span', { className: 'pub-step-k' }, '③ 置顶核验'),
                              h('span', { className: `pub-badge ${pMeta ? pMeta.cls : 'muted'}` }, pMeta ? pMeta.text : '不适用'),
                              pStep?.verifiedByReadback ? h('span', { className: 'hint', style: { color: 'var(--green)', fontWeight: 700 } }, '✓ 回读已确认置顶') : null,
                              pStep?.reason ? h('span', { className: 'hint' }, pStep.reason) : null
                            )
                          ) : null,
                          item.receipt?.summary ? h('div', { className: 'pub-receipt' },
                            item.receipt.simulated ? '[沙箱回执] ' : '[回执] ',
                            item.receipt.summary,
                            item.receipt.postId ? ` · 作品ID: ${item.receipt.postId}` : ''
                          ) : null,
                          (cStep?.state === 'manual_only' || pStep?.state === 'manual_only' || pStep?.state === 'commented_not_pinned' || pStep?.state === 'existing_pin_preserved') && (cStep?.manualGuideUrl || pStep?.manualGuideUrl) ? h('div', { className: 'hint', style: { marginTop: 4 } },
                            '手动操作入口：', h('code', null, pStep?.manualGuideUrl || cStep?.manualGuideUrl),
                            cStep?.commentText ? h('button', {
                              type: 'button',
                              className: 'linkbtn',
                              style: { marginLeft: 8 },
                              onClick: () => {
                                if (navigator.clipboard) navigator.clipboard.writeText(cStep.commentText).catch(() => {});
                                notify('已复制确认评论正文，可到作品页本人粘贴发表并置顶');
                              }
                            }, '复制评论正文') : null
                          ) : null,
                          item.errorMessage && item.errorMessage !== item.receipt?.summary ? h('div', { className: 'pub-err' }, item.errorMessage) : null,
                          (needDupCheck || needCommentQuery) ? h('div', { style: { display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginTop: 6 } },
                            needDupCheck ? h('button', { type: 'button', className: 'mini', onClick: () => duplicateCheckItem(job.id, item) }, '先自动查重') : null,
                            needCommentQuery ? h('button', { type: 'button', className: 'mini', onClick: () => queryCommentStatusItem(job.id, item) }, '先查询评论/置顶状态') : null,
                            h('label', { className: 'pub-radio' },
                              h('input', {
                                type: 'checkbox',
                                checked: !!dupChecked[item.itemId] || (item.duplicateChecked && item.duplicateCheckResult === 'not_found') || (item.commentChecked && item.commentCheckResult !== 'found_pinned'),
                                onChange: (e) => setDupChecked((prev) => ({ ...prev, [item.itemId]: e.target.checked }))
                              }),
                              needCommentQuery ? ' 已核查作品评论/置顶状态，允许补跑' : ' 已到平台作品管理查重，确认未重复后允许重试'
                            )
                          ) : null,
                          showLog ? h('pre', { className: 'log' }, (item.logs || []).join('\n') || '（无日志）') : null
                        ),
                        h('div', { className: 'pub-item-acts' },
                          (item.status === 'queued' || item.status === 'running')
                            ? h('button', { type: 'button', className: 'mini danger', onClick: () => cancelItem(job.id, item.itemId) }, '取消')
                            : null,
                          RETRYABLE_SET.has(item.status)
                            ? h('button', { type: 'button', className: 'mini soft', onClick: () => retryItem(job.id, item) }, retryLabel)
                            : null,
                          h('button', {
                            type: 'button',
                            className: 'linkbtn',
                            onClick: () => setOpenLogs((prev) => ({ ...prev, [item.itemId]: !prev[item.itemId] }))
                          }, showLog ? '收起日志' : '日志')
                        )
                      );
                    })
                  )
                );
              })
            )
      ),

      // 新增/编辑账号弹窗
      accountModal ? h('div', {
        className: 'pub-modal-mask',
        role: 'dialog',
        'aria-modal': 'true',
        onClick: (e) => { if (e.target === e.currentTarget) setAccountModal(null); }
      },
        h('div', { className: 'pub-modal' },
          h('div', { className: 'vs-title' }, accountModal.isEdit ? '编辑本地账号配置' : '新增平台账号（隔离会话）'),
          h('div', { className: 'pub-form-grid' },
            !accountModal.isEdit ? h(React.Fragment, null,
              h('label', null, '所属平台'),
              h('select', {
                value: accountModal.platform,
                onChange: (e) => {
                  const pid = e.target.value;
                  const isDy = pid === 'douyin';
                  setAccountModal({
                    ...accountModal,
                    platform: pid,
                    role: isDy ? 'alias_promo' : 'normal',
                    starmapEligible: false,
                    defaultPromotionType: isDy ? 'alias' : 'none'
                  });
                }
              },
                h('option', { value: 'douyin' }, '抖音'),
                h('option', { value: 'channels' }, '视频号'),
                h('option', { value: 'kuaishou' }, '快手'),
                h('option', { value: 'xiaohongshu' }, '小红书')
              )
            ) : null,
            h('label', null, '账号备注名'),
            h('input', {
              type: 'text',
              value: accountModal.label,
              onChange: (e) => setAccountModal({ ...accountModal, label: e.target.value }),
              placeholder: '例如：抖音主号-3.4w粉 / 快手小号1'
            }),
            h('label', null, '账号定位'),
            h('select', {
              value: accountModal.role,
              onChange: (e) => {
                const role = e.target.value;
                const isMain = accountModal.platform === 'douyin' && role === 'main_starmap';
                setAccountModal({
                  ...accountModal,
                  role,
                  starmapEligible: isMain ? accountModal.starmapEligible : false,
                  defaultPromotionType: isMain ? 'starmap' : (accountModal.platform === 'douyin' ? 'alias' : 'none')
                });
              }
            },
              accountModal.platform === 'douyin' ? h('option', { value: 'main_starmap' }, '抖音主号（支持星图任务挂载）') : null,
              h('option', { value: 'alias_promo' }, '小号 / 矩阵号（别名推广）'),
              h('option', { value: 'normal' }, '普通发布号')
            ),
            accountModal.platform === 'douyin' && accountModal.role === 'main_starmap' ? h(React.Fragment, null,
              h('label', null, '星图资格确认'),
              h('label', { className: 'pub-radio' },
                h('input', {
                  type: 'checkbox',
                  checked: !!accountModal.starmapEligible,
                  onChange: (e) => setAccountModal({ ...accountModal, starmapEligible: e.target.checked })
                }),
                ' 该主号已满足星图粉丝与任务挂载资格'
              )
            ) : null,
            h('label', null, '期望登录昵称'),
            h('input', {
              type: 'text',
              value: accountModal.expectedIdentity,
              onChange: (e) => setAccountModal({ ...accountModal, expectedIdentity: e.target.value }),
              placeholder: '用于防切错号校验，发布前自动核对当前登录昵称'
            }),
            h('label', null, '默认任务 / 别名'),
            h('input', {
              type: 'text',
              value: accountModal.defaultTaskName,
              onChange: (e) => setAccountModal({ ...accountModal, defaultTaskName: e.target.value }),
              placeholder: accountModal.role === 'main_starmap' ? '默认星图任务关键词' : '默认短剧别名备注'
            }),
            h('label', null, '备注说明'),
            h('input', {
              type: 'text',
              value: accountModal.notes,
              onChange: (e) => setAccountModal({ ...accountModal, notes: e.target.value }),
              placeholder: '如受众人群、运营分组等（请勿填密码/Cookie）'
            }),
            !accountModal.isEdit ? h(React.Fragment, null,
              h('label', null, '账号类型'),
              h('label', { className: 'pub-radio' },
                h('input', {
                  type: 'checkbox',
                  checked: !!accountModal.sandbox,
                  onChange: (e) => setAccountModal({ ...accountModal, sandbox: e.target.checked })
                }),
                ' 设为沙箱模拟账号（仅用于离线联调与回执验证，禁止真实发片）'
              )
            ) : null
          ),
          h('div', { className: 'hint', style: { marginTop: 10 } }, '安全说明：凭据不入明文文件或日志；扫码与平台验证由本人亲自完成；删除账号仅解除本地关联。'),
          h('div', { className: 'pub-modal-foot' },
            h('button', { type: 'button', className: 'fbtn ghost', onClick: () => setAccountModal(null) }, '取消'),
            h('button', { type: 'button', className: 'fbtn primary', onClick: saveAccountModal }, '保存账号')
          )
        )
      ) : null,

      // 发布前最终核对弹窗（安全门控：绝不跳过人工核对）
      confirmPlan ? h('div', {
        className: 'pub-modal-mask',
        role: 'dialog',
        'aria-modal': 'true',
        onClick: (e) => { if (e.target === e.currentTarget) setConfirmPlan(null); }
      },
        h('div', { className: 'pub-modal wide' },
          h('div', { className: 'vs-title pub-head-row' },
            h('span', null, `发布前最终核对（${confirmPlan.dryRun ? '沙箱模拟' : '真实平台'} · ${confirmPlan.mode === 'publish' ? 'publish 提交' : (confirmPlan.mode === 'draft' ? 'draft 草稿' : 'fill 填表')}）`),
            h('span', { className: 'hint' }, `共 ${confirmPlan.summary.total} 个目标 · 已接入 ${confirmPlan.summary.integratedCount} · 阻断 ${confirmPlan.summary.blockedCount}`)
          ),
          !confirmPlan.videoConfirmed ? h('div', { className: 'inlinewarn', style: { marginBottom: 10 } }, '所选目标包含尚未在「5 确认成片」页确认或已失效的成片版本，禁止启动发布。请先到「5 确认成片」页确认对应版本成片（已失效的请重新导出）。') : null,
          confirmPlan.summary.total > 0 && confirmPlan.summary.duplicateSkipCount === confirmPlan.summary.total ? h('div', { className: 'inlinewarn', style: { marginBottom: 10 } }, '当前所选账号此前均已发布/审核中，直接确认将被去重跳过（不会打开浏览器）；如确需重新发布，请关闭弹窗勾选「忽略历史去重」后再点发布。') : null,
          h('div', { className: 'pub-confirm-summary' },
            (confirmPlan.targets?.[0]?.coverRelativePath || confirmPlan.cover?.relativePath) ? h('img', {
              className: 'pubcover',
              src: artifactUrl(confirmPlan.project.id, confirmPlan.targets?.[0]?.coverRelativePath || confirmPlan.cover.relativePath),
              alt: '封面'
            }) : null,
            h('div', null,
              h('div', null,
                h('b', null, '项目：'), confirmPlan.project.name,
                ' · 星图 ', confirmPlan.summary.starmapCount || 0, ' 号 / 别名分佣 ', confirmPlan.summary.aliasCount || 0, ' 号 / 计划自动评论 ', confirmPlan.summary.autoCommentCount || 0, ' 号'
              ),
              h('div', { className: 'hint' }, '逐号核对说明：混选星图与分佣账号时严格按账号匹配对应版本成片；星图号绝不触发分佣评论与置顶；分佣号仅在确认作品已发布并取得作品标识后才执行评论与置顶回读核验。')
            )
          ),
          h('div', { className: 'pub-confirm-table-wrap' },
            h('table', { className: 'mtab' },
              h('thead', null,
                h('tr', null,
                  h('th', null, '平台 / 账号身份'),
                  h('th', null, '版本与成片'),
                  h('th', null, '任务 / 别名与标题'),
                  h('th', null, '引流与置顶计划'),
                  h('th', null, '预检结果')
                )
              ),
              h('tbody', null,
                confirmPlan.targets.map((t) => h('tr', { key: t.accountId },
                  h('td', null,
                    h('div', null, h('b', null, t.platformName), ' · ', t.accountLabel),
                    h('div', { className: 'hint' }, '身份：', t.verifiedIdentity || t.expectedIdentity || '未指定', ' · ', t.profileKey),
                    h('div', { className: 'hint' }, '登录：', (AUTH_META[t.authStatus] || {}).text || t.authStatus)
                  ),
                  h('td', null,
                    h('div', null, h('span', { className: 'pub-chip gold' }, EDITION_LABELS[t.edition] || t.edition)),
                    h('div', { className: 'hint' }, t.videoName, ' · ', h('code', null, String(t.videoFingerprint || '').slice(0, 10))),
                    t.editionTopTitle ? h('div', { className: 'hint' }, '顶标 ', t.editionTopTitle, t.editionLeftBadge ? ` · 左贴 ${t.editionLeftBadge}` : ' · 无左贴') : null
                  ),
                  h('td', null,
                    h('div', null, PROMO_LABELS[t.promotionType] || t.promotionType, t.taskName ? `（${t.taskName}）` : ''),
                    t.contentScheme ? h('div', { style: { marginTop: 3 } },
                      h('span', { className: 'pub-chip' },
                        t.contentScheme === 'douyin_alias'
                          ? '抖音分佣内容：主标题《别名》+ 副标题仅标签'
                          : '视频号独立内容：短标题《别名》+ 视频描述'
                      )
                    ) : null,
                    h('div', { style: { marginTop: 3, fontWeight: 600 } },
                      t.contentScheme === 'channels_alias' ? '短标题：' : (t.contentScheme === 'douyin_alias' ? '主标题：' : ''),
                      t.title
                    ),
                    t.description ? h('div', { className: 'hint', style: { whiteSpace: 'pre-wrap', marginTop: 2 } },
                      t.contentScheme === 'channels_alias' ? '视频描述：' : (t.contentScheme === 'douyin_alias' ? '副标题（仅标签）：' : '描述：'),
                      t.description
                    ) : null,
                    (t.hashtags || []).length ? h('div', { className: 'hint', style: { marginTop: 2 } },
                      '标签：', (t.hashtags || []).map((tag) => `#${tag}`).join(' ')
                    ) : null,
                    h('div', { className: 'hint', style: { marginTop: 2 } }, t.commercialDisclosureConfirmed ? '✓ 保留商业/AI声明' : '❌ 缺少商业声明')
                  ),
                  h('td', null,
                    t.trafficPlan ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: 4 } },
                      t.trafficPlan.collection?.enabled ? h('div', null,
                        h('span', { className: 'pub-chip' }, `合集：${t.trafficPlan.collection.name || t.taskName || '待命名'}`)
                      ) : null,
                      t.trafficPlan.titleTopic?.enabled ? h('div', null,
                        h('span', { className: 'pub-chip' }, `标题话题：#${t.trafficPlan.titleTopic.topic || '红果短剧'}`)
                      ) : null,
                      !t.commentPlan?.enabled
                        ? h('div', { className: 'hint' }, '评论区引流：未启用')
                        : h('div', null,
                            h('div', null,
                              h('span', {
                                className: `pub-badge ${t.commentPlan.mode === 'blocked_by_rule' ? 'warn' : (t.commentPlan.mode === 'manual_only' ? 'info' : 'ok')}`
                              }, t.commentPlan.mode === 'blocked_by_rule'
                                ? '规则禁止自动评论'
                                : (t.commentPlan.mode === 'manual_only'
                                    ? '仅手动引导'
                                    : (t.commentPlan.pinEnabled ? '关键词置顶+子回复' : '关键词+子回复')))
                            ),
                            t.commentPlan.text ? h('div', { className: 'hint', style: { marginTop: 2 } }, '主评：「', t.commentPlan.text, '」') : null,
                            t.commentPlan.methodSummary ? h('div', { className: 'hint' }, '子回复：', t.commentPlan.methodSummary) : null,
                            t.commentPlan.methods?.image && t.commentPlan.imageRelativeUrl ? h('img', {
                              src: t.commentPlan.imageRelativeUrl,
                              alt: t.commentPlan.imageName || '引流图',
                              style: { width: 42, height: 42, borderRadius: 6, border: '1px solid #cbd5e1', marginTop: 3, objectFit: 'cover' }
                            }) : null
                          )
                    ) : (!t.commentPlan?.enabled
                      ? h('div', { className: 'hint' }, '不执行（', t.commentPlan?.reason || '星图/普通版不触发', '）')
                      : h('div', null,
                          h('div', null,
                            h('span', {
                              className: `pub-badge ${t.commentPlan.mode === 'blocked_by_rule' ? 'warn' : (t.commentPlan.mode === 'manual_only' ? 'info' : 'ok')}`
                            }, t.commentPlan.mode === 'blocked_by_rule'
                              ? '规则禁止'
                              : (t.commentPlan.mode === 'manual_only'
                                  ? '仅手动引导'
                                  : (t.commentPlan.pinEnabled ? '发布后评论+置顶核验' : '发布后仅评论')))
                          ),
                          t.commentPlan.text ? h('div', { className: 'hint', style: { marginTop: 2 } }, '「', t.commentPlan.text, '」') : null,
                          h('div', { className: 'hint' }, t.commentPlan.reason)
                        ))
                  ),
                  h('td', null,
                    t.blockers.length
                      ? t.blockers.map((b, i) => h('div', { key: i, className: 'pub-err' }, '❌ ', b.message))
                      : t.willSkipDuplicate
                        ? h('div', { className: 'hint' }, '⏭ 去重命中，将自动跳过')
                        : h('div', { style: { color: 'var(--green)', fontWeight: 700 } }, '✅ 可进入队列'),
                    t.warnings.map((w, i) => h('div', { key: i, className: 'hint', style: { color: 'var(--gold-2)' } }, '• ', w)),
                    (t.promotionHints || []).map((ph, i) => h('div', { key: 'h' + i, className: 'hint' }, 'ℹ ', ph))
                  )
                ))
              )
            )
          ),
          h('label', { className: 'pub-radio', style: { marginTop: 12 } },
            h('input', {
              type: 'checkbox',
              checked: confirmChecked,
              disabled: !confirmPlan.readyToConfirm,
              onChange: (e) => setConfirmChecked(e.target.checked)
            }),
            ' 我已逐条确认以上目标账号身份、匹配成片版本、标题、商业声明、评论正文与置顶计划，同意逐账号执行'
          ),
          h('div', { className: 'pub-modal-foot' },
            h('button', { type: 'button', className: 'fbtn ghost', onClick: () => setConfirmPlan(null) }, '返回修改'),
            h('button', {
              type: 'button',
              className: 'fbtn primary',
              disabled: !confirmPlan.readyToConfirm || !confirmChecked || submitting,
              onClick: submitConfirmedPublish
            }, submitting ? '提交中…' : (confirmPlan.dryRun ? '确认并启动沙箱发布' : '确认并开始逐账号发布'))
          )
        )
      ) : null,

      previewTrafficImg ? h('div', {
        className: 'pub-modal-mask',
        role: 'dialog',
        'aria-modal': 'true',
        'data-testid': 'traffic-img-preview-modal',
        onClick: (e) => { if (e.target === e.currentTarget) setPreviewTrafficImg(null); }
      },
        h('div', { className: 'pub-modal', style: { maxWidth: 460, textAlign: 'center' } },
          h('div', { className: 'vs-title' }, `引流图片预览 · ${previewTrafficImg.name}`),
          h('img', {
            src: previewTrafficImg.relativeUrl,
            alt: previewTrafficImg.name,
            style: { width: '100%', maxWidth: 380, aspectRatio: '1 / 1', borderRadius: 14, border: '1px solid #cbd5e1', margin: '8px auto', display: 'block' }
          }),
          previewTrafficImg.description ? h('div', { className: 'hint', style: { marginBottom: 10 } }, previewTrafficImg.description) : null,
          h('div', { className: 'pub-modal-foot', style: { justifyContent: 'center' } },
            h('button', {
              type: 'button',
              className: 'fbtn primary',
              onClick: () => {
                setTrafficState((prev) => ({
                  ...prev,
                  comment: {
                    ...prev.comment,
                    enabled: true,
                    imageId: previewTrafficImg.id,
                    methods: { ...(prev.comment?.methods || {}), image: true }
                  }
                }));
                setPreviewTrafficImg(null);
              }
            }, '选用这张引流图'),
            h('button', { type: 'button', className: 'fbtn ghost', onClick: () => setPreviewTrafficImg(null) }, '关闭')
          )
        )
      ) : null,

      renderManualCopyModal()
    );
  }

  window.__AIV_PUBLISH_PAGE__ = {
    PublishPage,
    ROLE_LABELS,
    PROMO_LABELS,
    RECEIPT_STATE_META,
    AUTH_META,
    STATUS_META,
    STAGE_LABELS,
    buildDouyinAliasContentState,
    buildChannelsAliasContentState
  };
})();
