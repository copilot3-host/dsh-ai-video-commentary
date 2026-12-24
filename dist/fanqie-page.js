// 番茄达人中心 · 别名推广 独立页面模块 (DUAN-22 + 封面缩略图/上线时间/达人中心同款类型筛选)
// 挂载至 window.__AIV_FANQIE_PAGE__.FanqiePage，由主入口在 #fanqie 传入标准 props。
// 沿用 DUAN-17 浅蓝白界面与 DUAN-20 别名分版配置，不覆盖 dist/app.js 或 styles.css。

(function () {
  const AUTH_BADGE = {
    logged_in: { text: '已登录', cls: 'ok' },
    needs_login: { text: '未登录（需扫码）', cls: 'warn' },
    expired: { text: '登录已过期', cls: 'bad' },
    needs_verification: { text: '需本人安全验证', cls: 'warn' },
    unknown: { text: '待检查登录', cls: '' }
  };

  const APP_STATUS_META = {
    none: { text: '未申请', cls: '' },
    not_applied: { text: '未申请', cls: '' },
    prefilled: { text: '已填表待提交', cls: 'info' },
    apply_failed: { text: '提交失败', cls: 'warn' },
    alias_unsupported: { text: '平台暂不支持该剧申请新别名', cls: 'bad' },
    unconfirmed: { text: '提交未确认', cls: 'warn' },
    pending_review: { text: '审核中（待获批）', cls: 'warn' },
    approved: { text: '已获批授权', cls: 'ok' },
    rejected: { text: '已驳回', cls: 'bad' },
    duplicate_alias: { text: '别名重名/已被使用，需换名', cls: 'bad' },
    not_allowed: { text: '不支持解说混剪', cls: 'bad' },
    permission_denied: { text: '权限不足', cls: 'bad' },
    expired: { text: '任务已失效', cls: 'bad' }
  };

  // 每次从达人中心获取的剧集数（官方列表每批 10 条，按此数量自动连续下拉加载）
  const FETCH_SIZE_OPTIONS = [30, 60, 100, 200];

  const DL_STATUS_META = {
    idle: { text: '待下载', cls: '' },
    downloading: { text: '下载中…', cls: 'info' },
    done: { text: '已完成并校验', cls: 'ok' },
    partial: { text: '部分失败（可续办）', cls: 'warn' },
    interrupted: { text: '重启中断（可续办）', cls: 'warn' },
    failed: { text: '下载失败', cls: 'bad' },
    blocked: { text: '未获授权已拦截', cls: 'bad' },
    missing_files: { text: '本地文件缺失', cls: 'warn' }
  };

  // 与番茄达人中心 (kol.fanqieopen.com/page/content) 完全一致的栏目与筛选规则预设
  const DEFAULT_FILTER_PRESETS = {
    drama: {
      subTabs: ['爆款榜', '新剧榜', '高潜榜', '全部内容'],
      bySubTab: {
        爆款榜: {
          genders: ['男频', '女频', '通用'],
          categories: ['反转', '总裁', '逆袭', '都市脑洞', '现代言情', '都市日常', '家庭', '剧情', '报仇', '战神归来'],
          recommendTags: ['高消费', '高热度', '易跑出', '编辑推荐'],
          creationStatuses: [],
          publishTimeRanges: [],
          sorts: []
        },
        新剧榜: {
          genders: ['男频', '女频', '通用'],
          categories: [],
          recommendTags: ['独家新剧', '最新付费转免费'],
          creationStatuses: [],
          publishTimeRanges: [],
          sorts: []
        },
        高潜榜: {
          genders: ['男频', '女频', '通用'],
          categories: [],
          recommendTags: [],
          creationStatuses: [],
          publishTimeRanges: ['近一周上架', '近一个月上架', '上架一个月以上'],
          sorts: ['平台排序', '热度排序', '最新上架']
        },
        全部内容: {
          genders: ['男频', '女频', '通用'],
          categories: ['职场婚恋', '都市脑洞', '乡村', '都市日常'],
          recommendTags: [],
          creationStatuses: ['连载中', '已完结'],
          publishTimeRanges: ['近期上架'],
          sorts: ['收入排序', '最新上架']
        }
      }
    },
    comic: {
      subTabs: ['爆款榜', '全部内容'],
      bySubTab: {
        爆款榜: {
          genders: ['男频', '女频', '通用'],
          categories: ['反转', '总裁', '逆袭', '都市脑洞', '现代言情', '都市日常', '家庭', '剧情', '报仇', '战神归来'],
          recommendTags: ['高消费', '高热度', '易跑出', '编辑推荐'],
          creationStatuses: [],
          publishTimeRanges: [],
          sorts: []
        },
        全部内容: {
          genders: ['男频', '女频', '通用'],
          categories: ['职场婚恋', '都市脑洞', '乡村', '都市日常'],
          recommendTags: [],
          creationStatuses: [],
          publishTimeRanges: ['近一周上架', '近一个月上架', '上架一个月以上'],
          sorts: ['收入排序', '最新上架']
        }
      }
    }
  };

  const EMPTY_FILTERS = {
    gender: '',
    category: '',
    recommendTag: '',
    creationStatus: '',
    publishTimeRange: '',
    sortBy: ''
  };

  function fmtBytes(n) {
    const v = Number(n) || 0;
    if (v <= 0) return '0 B';
    if (v < 1024) return `${v} B`;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
    return `${(v / (1024 * 1024)).toFixed(2)} MB`;
  }

  function formatOnlineTime(raw) {
    const s = String(raw || '').trim();
    if (!s || s === '0' || s === '-') return '';
    // YYYY-MM-DD HH:mm:ss -> 展示到分钟，悬停看秒；纯日期原样展示
    const m = s.match(/^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})(?::\d{2})?$/);
    if (m) return `${m[1]} ${m[2]}`;
    return s;
  }

  function sanitizeLegacyItem(it) {
    if (!it || typeof it !== 'object') return null;
    if (it.title === '排名' && String(it.category || '').includes('封面')) return null;
    if (/^\d{1,3}$/.test(String(it.title || '').trim()) && it.category && !/^(热门|封面)/.test(it.category)) {
      return {
        ...it,
        rank: Number(it.title) || it.rank || 0,
        title: it.category,
        category: ''
      };
    }
    return it;
  }

  function formatEpRange(nums) {
    const sorted = [...new Set((nums || []).map(Number).filter((n) => Number.isInteger(n) && n > 0))].sort((a, b) => a - b);
    if (!sorted.length) return '';
    const out = [];
    let s = sorted[0];
    let p = sorted[0];
    for (let i = 1; i < sorted.length; i += 1) {
      if (sorted[i] === p + 1) {
        p = sorted[i];
      } else {
        out.push(s === p ? `${s}` : `${s}-${p}`);
        s = sorted[i];
        p = sorted[i];
      }
    }
    out.push(s === p ? `${s}` : `${s}-${p}`);
    return out.join(',');
  }

  function parseEpRange(text, maxEp) {
    const out = new Set();
    for (const part of String(text || '').split(/[,，、;；\s]+/)) {
      const m = part.match(/^(\d{1,4})(?:[-~至到](\d{1,4}))?$/);
      if (!m) continue;
      const a = Number(m[1]);
      const b = Number(m[2] || a);
      for (let i = Math.max(1, Math.min(a, b)); i <= Math.min(maxEp || 200, Math.max(a, b)); i += 1) {
        out.add(i);
      }
    }
    return [...out].sort((a, b) => a - b);
  }

  function genderBadgeCls(g) {
    if (g === '男频') return 'male';
    if (g === '女频') return 'female';
    if (g === '通用') return 'common';
    return '';
  }

  function FanqiePage(props) {
    const React = props.React;
    const h = React.createElement;
    const { useState, useEffect, useCallback, useMemo } = React;
    const {
      api,
      notify = () => {},
      fail = () => {},
      project,
      projects = [],
      running = false,
      goTab,
      openProject,
      onProjectReady,
      sourceDir
    } = props;

    const [state, setState] = useState(null);
    const [loadingState, setLoadingState] = useState(true);
    const [busyAction, setBusyAction] = useState('');
    const [contentType, setContentType] = useState('drama');
    const [subTab, setSubTab] = useState('爆款榜');
    const [filters, setFilters] = useState({ ...EMPTY_FILTERS });
    const [keyword, setKeyword] = useState('');
    const [pageNum, setPageNum] = useState(1);
    const [fetchSize, setFetchSizeRaw] = useState(() => {
      try {
        const saved = Number(window.localStorage?.getItem('aiv.fanqie.fetchSize'));
        return FETCH_SIZE_OPTIONS.includes(saved) ? saved : 60;
      } catch {
        return 60;
      }
    });
    const setFetchSize = (n) => {
      const v = FETCH_SIZE_OPTIONS.includes(Number(n)) ? Number(n) : 60;
      setFetchSizeRaw(v);
      try { window.localStorage?.setItem('aiv.fanqie.fetchSize', String(v)); } catch { /* ignore */ }
    };
    const [selectedTaskId, setSelectedTaskId] = useState('');
    const [aliasDraft, setAliasDraft] = useState('');
    const [validation, setValidation] = useState(null);
    const [epInput, setEpInput] = useState('1-5');
    const [lastBanner, setLastBanner] = useState(null);
    const [brokenCovers, setBrokenCovers] = useState({});

    const loadState = useCallback(async ({ silent = false } = {}) => {
      if (!silent) setLoadingState(true);
      try {
        const res = await api('/fanqie/state');
        setState(res);
        if (res.catalog?.contentType) setContentType(res.catalog.contentType);
        if (res.catalog?.subTab) setSubTab(res.catalog.subTab);
        if (res.catalog?.filters && typeof res.catalog.filters === 'object') {
          setFilters((prev) => ({ ...prev, ...res.catalog.filters }));
        }
        if (res.catalog?.page) setPageNum(res.catalog.page);
        if (res.activeTaskId) {
          setSelectedTaskId((prev) => prev || res.activeTaskId);
        }
      } catch (err) {
        if (!silent) fail('读取番茄达人中心状态失败：' + (err.message || err));
      } finally {
        if (!silent) setLoadingState(false);
      }
    }, [api, fail]);

    useEffect(() => {
      void loadState();
    }, [loadState]);

    const cleanTasks = useMemo(() => {
      return (state?.tasks || []).map(sanitizeLegacyItem).filter(Boolean);
    }, [state?.tasks]);

    const activeTask = useMemo(() => {
      if (selectedTaskId) {
        const hit = cleanTasks.find((t) => t.taskId === selectedTaskId);
        if (hit) return hit;
      }
      const fallback = state?.activeTask ? sanitizeLegacyItem(state.activeTask) : null;
      return fallback || cleanTasks[0] || null;
    }, [cleanTasks, state?.activeTask, selectedTaskId]);

    useEffect(() => {
      if (activeTask) {
        setAliasDraft(activeTask.aliasName || '');
        setEpInput(formatEpRange(activeTask.selectedEpisodes || [1, 2, 3, 4, 5]));
      }
    }, [activeTask?.taskId, activeTask?.aliasName]);

    // 下载进行中时轻量轮询进度
    useEffect(() => {
      if (activeTask?.download?.status !== 'downloading') return undefined;
      const timer = setInterval(() => {
        void loadState({ silent: true });
      }, 1200);
      return () => clearInterval(timer);
    }, [activeTask?.download?.status, loadState]);

    const auth = state?.auth || { loggedIn: false, state: 'unknown', message: '' };
    const authBadge = AUTH_BADGE[auth.state] || AUTH_BADGE.unknown;
    const catalog = state?.catalog || { items: [], page: 1, totalPages: 1, totalCount: 0 };

    const presetsRoot = state?.filterPresets || DEFAULT_FILTER_PRESETS;
    const typePreset = presetsRoot[contentType] || DEFAULT_FILTER_PRESETS.drama;
    const effectiveSubTab = typePreset.subTabs.includes(subTab) ? subTab : '爆款榜';
    const subPreset = typePreset.bySubTab?.[effectiveSubTab] || DEFAULT_FILTER_PRESETS.drama.bySubTab['爆款榜'];

    // 当当前 catalog 与当前选定大类+栏目一致时，优先使用从达人中心实时提取的筛选项
    const liveAvail = (catalog.contentType === contentType && (catalog.subTab || '爆款榜') === effectiveSubTab && catalog.availableFilters)
      ? catalog.availableFilters
      : null;

    const filterSchema = useMemo(() => ({
      subTabs: liveAvail?.subTabs?.length ? liveAvail.subTabs : typePreset.subTabs,
      genders: liveAvail?.genders?.length ? liveAvail.genders : (subPreset.genders || []),
      categories: liveAvail?.categories?.length ? liveAvail.categories : (subPreset.categories || []),
      recommendTags: liveAvail?.recommendTags?.length ? liveAvail.recommendTags : (subPreset.recommendTags || []),
      creationStatuses: liveAvail?.creationStatuses?.length ? liveAvail.creationStatuses : (subPreset.creationStatuses || []),
      publishTimeRanges: liveAvail?.publishTimeRanges?.length ? liveAvail.publishTimeRanges : (subPreset.publishTimeRanges || []),
      sorts: liveAvail?.sorts?.length ? liveAvail.sorts : (subPreset.sorts || [])
    }), [liveAvail, typePreset, subPreset]);

    const hasActiveFilters = Boolean(
      filters.gender || filters.category || filters.recommendTag || filters.creationStatus || filters.publishTimeRange || filters.sortBy
    );

    const sanitizedCatalogItems = useMemo(() => {
      return (catalog.items || []).map(sanitizeLegacyItem).filter(Boolean);
    }, [catalog.items]);

    // 若后台进程尚未重启加载新版筛选路由（无 filtersApplied 回执），前端对当前页做兼容过滤兜底
    const serverAppliedFilters = Boolean(catalog.filtersApplied);
    const remainingBatch = Math.min(fetchSize, Math.max(0, 300 - sanitizedCatalogItems.length));
    const displayCatalogItems = useMemo(() => {
      if (serverAppliedFilters || !hasActiveFilters) return sanitizedCatalogItems;
      return sanitizedCatalogItems.filter((it) => {
        if (filters.gender && it.gender && it.gender !== filters.gender) return false;
        if (filters.category) {
          const catPool = [...(it.categories || []), it.category || ''].join(' ');
          if (catPool && !catPool.includes(filters.category)) return false;
        }
        if (filters.recommendTag) {
          const recPool = (it.recommendTags || []).join(' ');
          if (recPool && !recPool.includes(filters.recommendTag)) return false;
        }
        if (filters.creationStatus && it.serialStatus && it.serialStatus !== filters.creationStatus) return false;
        return true;
      });
    }, [sanitizedCatalogItems, serverAppliedFilters, hasActiveFilters, filters]);

    const renderCoverThumb = (item, size = 'md') => {
      const coverUrl = String(item?.cover || '').trim();
      const showImg = Boolean(coverUrl && !brokenCovers[coverUrl]);
      const rank = Number(item?.rank || 0);
      const shortTitle = String(item?.title || '短剧').replace(/^[《【\s]+/, '').slice(0, 2) || '短剧';
      const typeTag = (item?.contentType === 'comic' || item?.contentTypeLabel === '红果漫剧') ? '漫剧' : '短剧';

      return h('div', {
        className: `fq-cover-wrap ${size} ${showImg ? '' : 'fallback'}`,
        'data-fq-item-cover': showImg ? 'img' : 'placeholder'
      },
        showImg
          ? h('img', {
              className: 'fq-cover-img',
              src: coverUrl,
              alt: item?.title || '封面',
              referrerPolicy: 'no-referrer',
              loading: 'lazy',
              onError: () => setBrokenCovers((prev) => ({ ...prev, [coverUrl]: true }))
            })
          : h('div', { className: 'fq-cover-placeholder' },
              h('span', { className: 'fq-cover-ph-tag' }, typeTag),
              h('span', { className: 'fq-cover-ph-txt' }, shortTitle)
            ),
        rank > 0 && size !== 'sm'
          ? h('span', { className: `fq-cover-rank ${rank <= 3 ? 'top' : ''}` }, `TOP ${rank}`)
          : null
      );
    };

    const handleCheckAuth = async () => {
      setBusyAction('auth-check');
      try {
        const res = await api('/fanqie/auth/check', { method: 'POST', timeoutMs: 65000, body: JSON.stringify({}) });
        await loadState({ silent: true });
        if (res.auth?.loggedIn) {
          notify(res.auth.message || '番茄达人中心登录会话有效');
          setLastBanner({ cls: 'ok', text: res.auth.message });
        } else {
          setLastBanner({ cls: 'warn', text: res.auth?.message || '尚未登录，请点击「打开官方登录窗口」亲自扫码' });
        }
      } catch (err) {
        fail('检查登录状态失败：' + (err.message || err));
      } finally {
        setBusyAction('');
      }
    };

    const handleStartLogin = async () => {
      setBusyAction('auth-login');
      setLastBanner({ cls: 'warn', text: '正在打开独立的番茄达人中心官方浏览器窗口，请本人扫码或完成安全验证…' });
      try {
        const res = await api('/fanqie/auth/login', {
          method: 'POST',
          timeoutMs: 280000,
          body: JSON.stringify({ contentType, timeout: 240 })
        });
        await loadState({ silent: true });
        if (res.ok && res.auth?.loggedIn) {
          notify(res.auth.message || '已完成官方登录，可以继续获取可推广任务');
          setLastBanner({ cls: 'ok', text: '登录已恢复，可继续刷新内容库任务。' });
        } else {
          setLastBanner({ cls: 'warn', text: res.auth?.message || '登录尚未完成，可随时再次打开窗口续办。' });
        }
      } catch (err) {
        fail('打开官方登录窗口失败：' + (err.message || err));
      } finally {
        setBusyAction('');
      }
    };

    const handleRefreshTasks = async (
      nextType = contentType,
      nextKw = keyword,
      nextPage = pageNum,
      nextSubTab = effectiveSubTab,
      nextFilters = filters,
      nextMaxItems = fetchSize
    ) => {
      setBusyAction('refresh');
      const targetPreset = (presetsRoot[nextType] || DEFAULT_FILTER_PRESETS.drama);
      const validSubTab = targetPreset.subTabs.includes(nextSubTab) ? nextSubTab : '爆款榜';
      const maxItems = Math.max(10, Math.min(300, Number(nextMaxItems) || 60));
      setContentType(nextType);
      setSubTab(validSubTab);
      setFilters(nextFilters);
      setPageNum(nextPage);
      try {
        const res = await api('/fanqie/tasks/refresh', {
          method: 'POST',
          timeoutMs: Math.min(310000, 100000 + maxItems * 900),
          body: JSON.stringify({
            contentType: nextType,
            subTab: validSubTab,
            filters: nextFilters,
            keyword: nextKw,
            page: nextPage,
            maxItems
          })
        });
        await loadState({ silent: true });
        if (!res.ok) {
          setLastBanner({ cls: 'warn', text: res.error || '刷新任务未完成，请先登录或完成验证后继续' });
          return;
        }
        const activeFilterSummary = [
          validSubTab,
          nextFilters.gender,
          nextFilters.category,
          nextFilters.recommendTag,
          nextFilters.creationStatus,
          nextFilters.publishTimeRange,
          nextFilters.sortBy
        ].filter(Boolean).join(' · ');
        const gotCount = (res.catalog?.items || []).length;
        const totalTxt = Number(res.catalog?.totalCount) > 0 ? `，达人中心共 ${res.catalog.totalCount} 条` : '';
        notify(`已获取「${nextType === 'comic' ? '红果漫剧' : '红果短剧'}${activeFilterSummary ? ' · ' + activeFilterSummary : ''}」${gotCount} 条${totalTxt}${res.catalog?.hasMore && gotCount < 300 ? '，可继续「加载更多」' : ''}`);
        if (
          !res.catalog?.filtersApplied &&
          (nextFilters.gender || nextFilters.category || nextFilters.recommendTag || nextFilters.creationStatus || nextFilters.publishTimeRange || validSubTab !== '爆款榜')
        ) {
          setLastBanner({
            cls: 'warn',
            text: '检测到桌面端后台服务尚未重启加载新版达人中心筛选通道，当前已对本页结果做本地筛选；完全退出并重开工作台后即可直连达人中心全库筛选。'
          });
        } else {
          setLastBanner(null);
        }
      } catch (err) {
        fail('获取内容库任务失败：' + (err.message || err));
      } finally {
        setBusyAction('');
      }
    };

    const handleSwitchContentType = (nextType) => {
      const targetPreset = presetsRoot[nextType] || DEFAULT_FILTER_PRESETS.drama;
      const nextSub = targetPreset.subTabs.includes(effectiveSubTab) ? effectiveSubTab : '爆款榜';
      const nextSubCfg = targetPreset.bySubTab?.[nextSub] || DEFAULT_FILTER_PRESETS.drama.bySubTab['爆款榜'];
      const nextFilters = {
        ...EMPTY_FILTERS,
        gender: filters.gender,
        category: (nextSubCfg.categories || []).includes(filters.category) ? filters.category : ''
      };
      void handleRefreshTasks(nextType, keyword, 1, nextSub, nextFilters);
    };

    const handleSwitchSubTab = (nextSub) => {
      const nextSubCfg = typePreset.bySubTab?.[nextSub] || DEFAULT_FILTER_PRESETS.drama.bySubTab['爆款榜'];
      const nextFilters = {
        ...EMPTY_FILTERS,
        gender: filters.gender,
        category: (nextSubCfg.categories || []).includes(filters.category) ? filters.category : ''
      };
      void handleRefreshTasks(contentType, keyword, 1, nextSub, nextFilters);
    };

    const handlePickFilter = (key, val) => {
      const nextVal = filters[key] === val ? '' : val;
      const nextFilters = { ...filters, [key]: nextVal };
      void handleRefreshTasks(contentType, keyword, 1, effectiveSubTab, nextFilters);
    };

    const handleResetFilters = () => {
      const reset = { ...EMPTY_FILTERS };
      void handleRefreshTasks(contentType, keyword, 1, effectiveSubTab, reset);
    };

    const handleSelectCatalogItem = async (item) => {
      setBusyAction('inspect');
      setSelectedTaskId(item.taskId);
      try {
        const res = await api('/fanqie/tasks/inspect', {
          method: 'POST',
          timeoutMs: 95000,
          body: JSON.stringify({
            taskId: item.taskId,
            bookId: item.bookId || item.taskId,
            rank: item.rank || 0,
            contentType: item.contentType || contentType,
            dramaTitle: item.title,
            detailUrl: item.detailUrl || '',
            cover: item.cover || '',
            onlineTime: item.onlineTime || '',
            gender: item.gender || '',
            categories: item.categories || [],
            category: item.category || '',
            serialStatus: item.serialStatus || '',
            recommendTags: item.recommendTags || [],
            episodeCount: item.episodeCount || 10
          })
        });
        await loadState({ silent: true });
        if (!res.ok) {
          setLastBanner({ cls: 'warn', text: res.error || '读取任务别名规则失败' });
          return;
        }
        setValidation(res.validation || null);
        if (res.task?.aliasName) setAliasDraft(res.task.aliasName);
        if (res.existingApplication) {
          setLastBanner({
            cls: res.existingApplication.status === 'approved' ? 'ok' : 'warn',
            text: `申词记录中已查到该剧申请：别名「${res.existingApplication.aliasName || '-'}」，状态「${APP_STATUS_META[res.existingApplication.status]?.text || res.existingApplication.status}」，已自动避免重复申领。`
          });
        } else {
          setLastBanner(null);
          notify(`已读取「${item.title}」的别名规则并生成常用汉字候选`);
        }
      } catch (err) {
        fail('读取任务详情与别名规则失败：' + (err.message || err));
      } finally {
        setBusyAction('');
      }
    };

    const syncTaskDraft = async (patch) => {
      if (!activeTask) return;
      if (patch?.regenerate) setBusyAction('suggest');
      try {
        const res = await api('/fanqie/alias/suggest', {
          method: 'POST',
          body: JSON.stringify({ taskId: activeTask.taskId, ...patch })
        });
        setValidation(res.validation || null);
        if (res.task?.aliasName !== undefined) setAliasDraft(res.task.aliasName);
        await loadState({ silent: true });
        if (res && res.ok === false) {
          setLastBanner({ cls: 'warn', text: res.error || '更新配置未生效' });
        } else if (patch?.regenerate && res?.ok) {
          const fresh = Array.isArray(res.task?.candidateAliases) ? res.task.candidateAliases : [];
          const freshText = fresh.map((c) => `${c.alias}（${c.length}字）`).join('、');
          notify(`已生成新一批别名（${fresh.length} 个，4-5字不等）`);
          setLastBanner({ cls: 'ok', text: `已生成新一批别名：${freshText || '请稍后重试'}` });
        } else if (patch?.recoverAlias && res?.ok) {
          notify(`已补填平台核准别名「${res.task?.aliasName || patch.aliasName}」`);
          setLastBanner({ cls: 'ok', text: `已补填并保存平台核准别名「${res.task?.aliasName || patch.aliasName}」，现在可以下载授权素材。` });
        }
      } catch (err) {
        fail('更新候选配置失败：' + (err.message || err));
      } finally {
        if (patch?.regenerate) setBusyAction('');
      }
    };

    const handleApplyAlias = async ({ autoSwapOnDuplicate = false } = {}) => {
      if (!activeTask) return;
      setBusyAction('apply');
      try {
        const res = await api('/fanqie/alias/apply', {
          method: 'POST',
          timeoutMs: 130000,
          body: JSON.stringify({
            taskId: activeTask.taskId,
            aliasName: aliasDraft,
            selectedEpisodes: activeTask.selectedEpisodes,
            selectedChannels: activeTask.selectedChannels,
            submit: true,
            autoSwapOnDuplicate
          })
        });
        await loadState({ silent: true });
        if (res.validation) setValidation(res.validation);
        if (!res.ok) {
          setLastBanner({
            cls: res.code === 'duplicate_alias' ? 'warn' : 'bad',
            text: res.error || '申请未通过'
          });
          return;
        }
        const stText = APP_STATUS_META[res.task?.applicationStatus]?.text || res.task?.applicationStatus;
        if (res.alreadyApplied) {
          setLastBanner({ cls: 'ok', text: `已先查询申词记录：该任务已有申请（别名「${res.task?.aliasName}」，状态：${stText}），未重复提交。` });
          notify('已查到现有申词记录，未重复提交');
        } else {
          setLastBanner({
            cls: res.task?.applicationStatus === 'approved' ? 'ok' : 'warn',
            text: `已提交别名「${res.task?.aliasName}」（发文类型已回读确认：${res.task?.publishType || '解说混剪'}），当前真实状态：${stText}。${res.task?.reviewNote || ''}`
          });
          notify(`别名申请已提交：${stText}`);
        }
      } catch (err) {
        fail('申请别名失败：' + (err.message || err));
      } finally {
        setBusyAction('');
      }
    };

    const handleRefreshStatus = async () => {
      if (!activeTask) return;
      setBusyAction('status');
      try {
        const res = await api('/fanqie/alias/status', {
          method: 'POST',
          timeoutMs: 95000,
          body: JSON.stringify({ taskId: activeTask.taskId })
        });
        await loadState({ silent: true });
        if (!res.ok) {
          setLastBanner({ cls: 'warn', text: res.error || '查询审核状态失败' });
          return;
        }
        const stText = APP_STATUS_META[res.task?.applicationStatus]?.text || res.task?.applicationStatus;
        if (res.task?.aliasName) setAliasDraft(res.task.aliasName);
        setLastBanner({
          cls: res.task?.applicationStatus === 'approved' ? 'ok' : 'warn',
          text: `真实审核状态已刷新：${stText}${res.task?.aliasName ? ` · 别名「${res.task.aliasName}」` : ''}${res.task?.publishType ? ` · ${res.task.publishType}` : ''}${res.task?.reviewNote ? `（${res.task.reviewNote}）` : ''}`
        });
        notify(`已刷新申词状态：${stText}${res.task?.aliasName ? `（${res.task.aliasName}）` : ''}`);
      } catch (err) {
        fail('刷新审核状态失败：' + (err.message || err));
      } finally {
        setBusyAction('');
      }
    };

    const handleDownload = async (retryFailedOnly = false) => {
      if (!activeTask) return;
      setBusyAction('download');
      try {
        const endpoint = retryFailedOnly ? '/fanqie/downloads/retry' : '/fanqie/downloads/start';
        const res = await api(endpoint, {
          method: 'POST',
          timeoutMs: 310000,
          body: JSON.stringify({
            taskId: activeTask.taskId,
            episodes: activeTask.selectedEpisodes
          })
        });
        await loadState({ silent: true });
        if (!res.ok) {
          setLastBanner({
            cls: res.partial ? 'warn' : 'bad',
            text: res.error || res.task?.download?.message || '部分剧集下载失败，可点击「失败续办」仅重试失败集'
          });
          return;
        }
        setLastBanner({ cls: 'ok', text: res.task?.download?.message || '授权素材下载完成并已通过完整性校验' });
        notify('授权素材下载并校验完成');
      } catch (err) {
        fail('下载素材失败：' + (err.message || err));
      } finally {
        setBusyAction('');
      }
    };

    const handleImportProject = async () => {
      if (!activeTask) return;
      setBusyAction('import');
      try {
        const res = await api('/fanqie/projects/import', {
          method: 'POST',
          timeoutMs: 90000,
          body: JSON.stringify({ taskId: activeTask.taskId })
        });
        await loadState({ silent: true });
        if (!res.ok) {
          setLastBanner({ cls: 'bad', text: res.error || '导入工作台项目失败' });
          return;
        }
        notify(`已导入 ${res.importedCount} 集素材到解说项目（别名分佣版），正在跳转解说设置…`);
        setLastBanner({ cls: 'ok', text: `已创建/关联解说项目 ${res.projectId}（集序：${(res.episodeOrder || []).join(', ')}，别名版隔离配置完成）。` });
        if (typeof onProjectReady === 'function') {
          await onProjectReady(res.projectId);
        } else if (typeof openProject === 'function') {
          await openProject(res.projectId);
          if (typeof goTab === 'function') goTab('basic');
        }
      } catch (err) {
        fail('导入项目失败：' + (err.message || err));
      } finally {
        setBusyAction('');
      }
    };

    const handleOpenDir = async () => {
      if (!activeTask) return;
      try {
        const res = await api('/fanqie/open-dir', {
          method: 'POST',
          body: JSON.stringify({ taskId: activeTask.taskId })
        });
        if (res.ok) notify(`已打开番茄隔离素材目录：${res.dir}`);
      } catch (err) {
        fail('打开素材目录失败：' + (err.message || err));
      }
    };

    const toggleEpisode = (epNo) => {
      if (!activeTask) return;
      const cur = new Set(activeTask.selectedEpisodes || []);
      if (cur.has(epNo)) {
        if (cur.size <= 1) return;
        cur.delete(epNo);
      } else {
        cur.add(epNo);
      }
      const next = [...cur].sort((a, b) => a - b);
      setEpInput(formatEpRange(next));
      void syncTaskDraft({ selectedEpisodes: next });
    };

    const applyQuickEpisodes = (count) => {
      if (!activeTask) return;
      const total = Math.max(1, Number(activeTask.episodeCount) || 10);
      const n = Math.min(total, count);
      const next = Array.from({ length: n }, (_, i) => i + 1);
      setEpInput(formatEpRange(next));
      void syncTaskDraft({ selectedEpisodes: next });
    };

    const toggleChannel = (ch) => {
      if (!activeTask) return;
      const cur = new Set(activeTask.selectedChannels || []);
      if (cur.has(ch)) {
        if (cur.size <= 1) return;
        cur.delete(ch);
      } else {
        cur.add(ch);
      }
      void syncTaskDraft({ selectedChannels: [...cur] });
    };

    const renderFilterRow = (label, filterKey, options, testAttr) => {
      if (!options || !options.length) return null;
      const currentVal = filters[filterKey] || '';
      return h('div', { className: 'fq-filter-row', 'data-fq-ui-filter-group': testAttr || filterKey },
        h('span', { className: 'fq-filter-label' }, label),
        h('div', { className: 'fq-filter-pills' },
          h('button', {
            type: 'button',
            className: `fq-filter-pill ${!currentVal ? 'active' : ''}`,
            disabled: Boolean(busyAction),
            onClick: () => {
              if (!currentVal) return;
              const nextFilters = { ...filters, [filterKey]: '' };
              void handleRefreshTasks(contentType, keyword, 1, effectiveSubTab, nextFilters);
            }
          }, '全部'),
          options.map((opt) =>
            h('button', {
              key: opt,
              type: 'button',
              className: `fq-filter-pill ${currentVal === opt ? 'active' : ''}`,
              disabled: Boolean(busyAction),
              onClick: () => handlePickFilter(filterKey, opt)
            }, opt)
          )
        )
      );
    };

    const appMeta = APP_STATUS_META[activeTask?.applicationStatus || 'none'] || APP_STATUS_META.none;
    const dlMeta = DL_STATUS_META[activeTask?.download?.status || 'idle'] || DL_STATUS_META.idle;
    const submitted = ['pending_review', 'approved'].includes(activeTask?.applicationStatus) || activeTask?.applyState === 'submitting';
    const needsAliasRecovery = submitted && !String(activeTask?.aliasName || '').trim();
    const isApproved = activeTask?.applicationStatus === 'approved' && Boolean(activeTask?.authorized);
    const orderedDlEps = useMemo(() => {
      if (!activeTask) return [];
      const eps = activeTask.selectedEpisodes || [];
      const map = activeTask.download?.episodes || {};
      return eps.map((no) => map[String(no)] || { episodeNo: no, status: 'queued', percent: 0, bytes: 0, verified: false, error: '' });
    }, [activeTask]);
    const verifiedCount = orderedDlEps.filter((e) => e.status === 'done' && e.verified).length;
    const hasFailedDl = orderedDlEps.some((e) => e.status === 'failed' || e.status === 'interrupted');

    return h('div', { className: 'fq-page', 'data-fq-page': '1' },
      // 顶部标题与独立持久会话栏
      h('div', { className: 'fq-header' },
        h('div', { className: 'fq-title-block' },
          h('div', { className: 'fq-title-row' },
            h('h2', { className: 'fq-title' }, '番茄达人中心 · 别名推广'),
            h('span', { className: `fq-badge ${authBadge.cls}` }, auth.loggedIn ? `已登录：${auth.nickname || '持久会话有效'}` : authBadge.text),
            running ? h('span', { className: 'fq-badge info' }, '工作台渲染运行中') : null
          ),
          h('div', { className: 'fq-subtitle' },
            '独立持久浏览器会话 · 同步达人中心频道/内容分类筛选 · 展示封面缩略图与上线时间 · 常用字别名与「解说混剪」申领（与星图物理隔离）'
          )
        ),
        h('div', { className: 'fq-session-bar' },
          h('button', {
            type: 'button',
            className: 'fq-btn sm',
            disabled: Boolean(busyAction),
            onClick: handleCheckAuth
          }, busyAction === 'auth-check' ? '检查中…' : '检查登录状态'),
          h('button', {
            type: 'button',
            className: 'fq-btn sm soft',
            disabled: Boolean(busyAction),
            onClick: handleStartLogin
          }, busyAction === 'auth-login' ? '等待官方扫码…' : (auth.loggedIn ? '重登 / 切换会话' : '打开官方登录窗口')),
          !auth.loggedIn ? h('button', {
            type: 'button',
            className: 'fq-btn sm primary',
            disabled: Boolean(busyAction),
            onClick: () => handleRefreshTasks(contentType, keyword, pageNum, effectiveSubTab, filters)
          }, '已完成登录，继续') : null
        )
      ),

      // 会话暂停/恢复提醒或操作回执条
      (!auth.loggedIn && (auth.state === 'needs_login' || auth.state === 'expired' || auth.state === 'needs_verification'))
        ? h('div', { className: 'fq-banner warn' },
            h('span', null, auth.message || '番茄达人中心尚未登录或需本人完成安全验证。请点击「打开官方登录窗口」亲自扫码/验证，完成后点击「已完成登录，继续」。'),
            h('div', { className: 'fq-actions' },
              h('button', { type: 'button', className: 'fq-btn sm warn', disabled: Boolean(busyAction), onClick: handleStartLogin }, '打开官方登录窗口'),
              h('button', { type: 'button', className: 'fq-btn sm primary', disabled: Boolean(busyAction), onClick: () => handleRefreshTasks(contentType, keyword, pageNum, effectiveSubTab, filters) }, '已完成登录，继续')
            )
          )
        : null,

      lastBanner
        ? h('div', { className: `fq-banner ${lastBanner.cls || ''}` },
            h('span', null, lastBanner.text),
            h('button', { type: 'button', className: 'fq-btn sm', onClick: () => setLastBanner(null) }, '收起')
          )
        : null,

      loadingState
        ? h('div', { className: 'fq-empty' }, '正在加载番茄达人中心任务与本地恢复状态…')
        : h('div', { className: 'fq-grid' },
            // 左栏：内容库自动取任务（含同款类型筛选、封面缩略图与上线时间） + 可续办历史任务
            h('div', { className: 'fq-col' },
              h('div', { className: 'fq-card' },
                h('div', { className: 'fq-card-head' },
                  h('h3', { className: 'fq-card-title' },
                    h('span', { className: 'fq-step-num' }, '1'),
                    '官方内容库取任务'
                  ),
                  h('div', { className: 'fq-seg' },
                    h('button', {
                      type: 'button',
                      className: `fq-seg-btn ${contentType === 'drama' ? 'active' : ''}`,
                      disabled: Boolean(busyAction),
                      onClick: () => handleSwitchContentType('drama')
                    }, '红果短剧'),
                    h('button', {
                      type: 'button',
                      className: `fq-seg-btn ${contentType === 'comic' ? 'active' : ''}`,
                      disabled: Boolean(busyAction),
                      onClick: () => handleSwitchContentType('comic')
                    }, '红果漫剧')
                  )
                ),

                // 达人中心同款筛选面板：榜单栏目 + 男频/女频/通用 + 内容分类 + 推荐原因/连载状态/上架时间/排序
                h('div', { className: 'fq-filter-panel', 'data-fq-filter-panel': '1' },
                  h('div', { className: 'fq-subtab-bar', 'data-fq-ui-subtabs': '1' },
                    h('div', { className: 'fq-subtabs' },
                      (filterSchema.subTabs || ['爆款榜']).map((st) =>
                        h('button', {
                          key: st,
                          type: 'button',
                          className: `fq-subtab-btn ${effectiveSubTab === st ? 'active' : ''}`,
                          disabled: Boolean(busyAction),
                          onClick: () => handleSwitchSubTab(st)
                        }, st)
                      )
                    ),
                    hasActiveFilters
                      ? h('button', {
                          type: 'button',
                          className: 'fq-filter-reset',
                          disabled: Boolean(busyAction),
                          onClick: handleResetFilters
                        }, '重置筛选')
                      : null
                  ),
                  renderFilterRow('频道/性别', 'gender', filterSchema.genders, 'gender'),
                  renderFilterRow('内容分类', 'category', filterSchema.categories, 'category'),
                  renderFilterRow(effectiveSubTab === '新剧榜' ? '新剧标签' : '推荐原因', 'recommendTag', filterSchema.recommendTags, 'recommendTag'),
                  renderFilterRow('连载状态', 'creationStatus', filterSchema.creationStatuses, 'creationStatus'),
                  renderFilterRow('上架时间', 'publishTimeRange', filterSchema.publishTimeRanges, 'publishTimeRange'),
                  filterSchema.sorts && filterSchema.sorts.length
                    ? h('div', { className: 'fq-filter-row', 'data-fq-ui-filter-group': 'sortBy' },
                        h('span', { className: 'fq-filter-label' }, '排序方式'),
                        h('div', { className: 'fq-filter-pills' },
                          filterSchema.sorts.map((srt, idx) => {
                            const activeSort = filters.sortBy ? filters.sortBy === srt : idx === 0;
                            return h('button', {
                              key: srt,
                              type: 'button',
                              className: `fq-filter-pill ${activeSort ? 'active' : ''}`,
                              disabled: Boolean(busyAction),
                              onClick: () => {
                                const nextFilters = { ...filters, sortBy: idx === 0 ? '' : srt };
                                void handleRefreshTasks(contentType, keyword, 1, effectiveSubTab, nextFilters);
                              }
                            }, srt);
                          })
                        )
                      )
                    : null
                ),

                h('div', { className: 'fq-search-row' },
                  h('input', {
                    className: 'fq-input',
                    value: keyword,
                    placeholder: '输入剧名 / 作者 / BookID 搜索内容库',
                    onChange: (e) => setKeyword(e.target.value),
                    onKeyDown: (e) => { if (e.key === 'Enter') void handleRefreshTasks(contentType, keyword, 1, effectiveSubTab, filters); }
                  }),
                  h('label', { className: 'fq-fetch-size', title: '达人中心列表每批 10 条，工作台会自动连续下拉加载到所选数量；数量越多获取越慢' },
                    h('span', null, '每次获取'),
                    h('select', {
                      className: 'fq-select',
                      value: String(fetchSize),
                      disabled: Boolean(busyAction),
                      'data-fq-fetch-size': String(fetchSize),
                      onChange: (e) => setFetchSize(Number(e.target.value) || 60)
                    },
                      FETCH_SIZE_OPTIONS.map((n) => h('option', { key: n, value: String(n) }, `${n} 条`))
                    )
                  ),
                  h('button', {
                    type: 'button',
                    className: 'fq-btn primary',
                    disabled: Boolean(busyAction),
                    onClick: () => handleRefreshTasks(contentType, keyword, 1, effectiveSubTab, filters)
                  }, busyAction === 'refresh' ? '获取中…' : '自动获取/刷新')
                ),
                h('div', { className: 'fq-note' },
                  '入口：',
                  h('code', null, `kol.fanqieopen.com/page/content?tab_type=${contentType === 'comic' ? '16' : '6'}`),
                  ` · 栏目：${effectiveSubTab}`,
                  catalog.updatedAt ? ` · 刷新于 ${catalog.updatedAt.slice(0, 19).replace('T', ' ')}` : ''
                ),
                displayCatalogItems.length
                  ? h('div', { className: 'fq-task-list' },
                      displayCatalogItems.map((item) => {
                        const isSel = activeTask?.taskId === item.taskId;
                        const saved = cleanTasks.find((t) => t.taskId === item.taskId);
                        const savedMeta = saved ? (APP_STATUS_META[saved.applicationStatus] || null) : null;
                        const timeFmt = formatOnlineTime(item.onlineTime);
                        const catTags = Array.isArray(item.categories) && item.categories.length
                          ? item.categories.slice(0, 4)
                          : (item.category ? item.category.split(/\s*·\s*/).filter(Boolean).slice(0, 4) : []);
                        const recTags = Array.isArray(item.recommendTags) ? item.recommendTags.slice(0, 2) : [];

                        return h('div', {
                          key: item.taskId,
                          className: `fq-task-item ${isSel ? 'selected' : ''}`,
                          'data-fq-catalog-card': item.taskId,
                          onClick: () => handleSelectCatalogItem(item)
                        },
                          renderCoverThumb(item, 'md'),
                          h('div', { className: 'fq-task-body' },
                            h('div', { className: 'fq-task-top' },
                              h('span', { className: 'fq-task-name', title: item.title }, item.title),
                              h('span', { className: `fq-badge ${item.permissionDenied ? 'bad' : 'info'}` }, item.permissionDenied ? '无权限' : (item.taskStatus || '可推广'))
                            ),
                            h('div', { className: 'fq-task-tags' },
                              item.gender
                                ? h('span', { className: `fq-tag ${genderBadgeCls(item.gender)}`, 'data-fq-item-gender': item.gender }, item.gender)
                                : null,
                              catTags.map((ct) =>
                                h('span', { key: ct, className: 'fq-tag cat', 'data-fq-item-category': ct }, ct)
                              ),
                              recTags.map((rt) =>
                                h('span', { key: rt, className: 'fq-tag hot' }, rt)
                              )
                            ),
                            h('div', { className: 'fq-task-meta' },
                              h('span', null, item.contentTypeLabel || (contentType === 'comic' ? '红果漫剧' : '红果短剧')),
                              h('span', null, `· 共 ${item.episodeCount || '?'} 集${item.serialStatus ? `（${item.serialStatus}）` : ''}`),
                              item.bookId && !String(item.bookId).startsWith('fq-')
                                ? h('span', null, `· ID ${item.bookId}`)
                                : null,
                              item.commissionNote ? h('span', null, `· ${item.commissionNote}`) : null
                            ),
                            h('div', {
                              className: 'fq-task-time',
                              'data-fq-item-online-time': item.onlineTime || '',
                              title: item.onlineTime ? `官方上架/上线时间：${item.onlineTime}` : '当前栏目卡片未标注具体上线时间'
                            },
                              h('span', { className: 'fq-time-label' }, '上线时间：'),
                              h('span', { className: `fq-time-val ${timeFmt ? '' : 'muted'}` }, timeFmt || '平台未标注')
                            ),
                            savedMeta && saved.applicationStatus !== 'none'
                              ? h('div', { className: 'fq-task-meta' },
                                  h('span', { className: `fq-badge ${savedMeta.cls}` }, `${savedMeta.text}${saved.aliasName ? `：${saved.aliasName}` : ''}`)
                                )
                              : null
                          )
                        );
                      })
                    )
                  : h('div', { className: 'fq-empty' },
                      sanitizedCatalogItems.length && hasActiveFilters
                        ? '当前页暂无符合该筛选条件的任务，可点击「自动获取/刷新」或「重置筛选」拉取达人中心最新结果。'
                        : '点击上方筛选条件或「自动获取/刷新」，从已登录的番茄达人中心拉取可推广剧单（首次未登录会引导打开官方窗口扫码）。'
                    ),
                h('div', { className: 'fq-pagination' },
                  h('span', { 'data-fq-loaded-count': String(sanitizedCatalogItems.length) },
                    `已获取 ${sanitizedCatalogItems.length} 条`,
                    displayCatalogItems.length !== sanitizedCatalogItems.length ? ` · 筛选后显示 ${displayCatalogItems.length} 条` : '',
                    Number(catalog.totalCount) > 0 ? ` · 达人中心共 ${catalog.totalCount} 条` : (catalog.hasMore ? ' · 达人中心还有更多' : ''),
                    busyAction === 'refresh' ? ' · 正在自动下拉加载…' : ''
                  ),
                  h('div', { className: 'fq-actions' },
                    h('button', {
                      type: 'button',
                      className: 'fq-btn sm primary',
                      'data-fq-load-more-btn': '1',
                      disabled: Boolean(busyAction) || !catalog.hasMore || !remainingBatch,
                      title: !remainingBatch ? "请缩小筛选范围" : catalog.hasMore ? `在当前栏目和筛选下再多取 ${remainingBatch} 条` : '当前栏目已全部获取',
                      onClick: () => handleRefreshTasks(
                        contentType, keyword, 1, effectiveSubTab, filters,
                        Math.min(300, sanitizedCatalogItems.length + fetchSize)
                      )
                    }, busyAction === 'refresh' ? '加载中…' : (!remainingBatch ? "已达 300 条上限" : catalog.hasMore ? `加载更多（+${remainingBatch}）` : '已全部获取'))
                  )
                )
              ),

              // 持久化任务历史（重启后可续办）
              h('div', { className: 'fq-card' },
                h('div', { className: 'fq-card-head' },
                  h('h3', { className: 'fq-card-title' }, '已选与可续办任务（重启自动保留）'),
                  h('span', { className: 'fq-badge' }, `${cleanTasks.length} 项`)
                ),
                cleanTasks.length
                  ? h('div', { className: 'fq-col', style: { gap: '8px' } },
                      cleanTasks.map((t) => {
                        const sm = APP_STATUS_META[t.applicationStatus || 'none'] || APP_STATUS_META.none;
                        const dm = DL_STATUS_META[t.download?.status || 'idle'] || DL_STATUS_META.idle;
                        const tTime = formatOnlineTime(t.onlineTime);
                        return h('div', {
                          key: t.taskId,
                          className: `fq-history-item ${activeTask?.taskId === t.taskId ? 'active' : ''}`,
                          onClick: () => setSelectedTaskId(t.taskId)
                        },
                          h('div', { className: 'fq-history-left' },
                            renderCoverThumb(t, 'sm'),
                            h('div', { style: { minWidth: 0 } },
                              h('div', { className: 'fq-task-name' }, `${t.title}`),
                              h('div', { className: 'fq-task-meta' },
                                h('span', null, t.contentTypeLabel),
                                t.gender ? h('span', null, `· ${t.gender}`) : null,
                                tTime ? h('span', null, `· 上线 ${tTime}`) : null,
                                t.aliasName ? h('span', null, `· 别名：${t.aliasName}`) : null,
                                t.projectId ? h('span', null, '· 已关联项目') : null
                              )
                            )
                          ),
                          h('div', { className: 'fq-actions' },
                            h('span', { className: `fq-badge ${sm.cls}` }, sm.text),
                            t.download?.status && t.download.status !== 'idle'
                              ? h('span', { className: `fq-badge ${dm.cls}` }, dm.text)
                              : null
                          )
                        );
                      })
                    )
                  : h('div', { className: 'fq-note' }, '尚无已选任务。在上方点击任意剧集后，选集、别名申请状态、下载进度与项目关联将自动持久化，重启可继续。')
              )
            ),

            // 右栏：选集 + 常用字别名申请 + 隔离下载 + 导入项目
            h('div', { className: 'fq-col' },
              !activeTask
                ? h('div', { className: 'fq-card' },
                    h('div', { className: 'fq-empty' }, '请先在左侧选择一部「红果短剧」或「红果漫剧」，系统将自动读取官方别名规则与申词记录。')
                  )
                : h(React.Fragment, null,
                    // Step 2: 选集 + 常用字别名 + 解说混剪申请
                    h('div', { className: 'fq-card' },
                      h('div', { className: 'fq-card-head' },
                        h('h3', { className: 'fq-card-title' },
                          h('span', { className: 'fq-step-num' }, '2'),
                          `选集、常用字别名与「解说混剪」申请 · ${activeTask.title}`
                        ),
                        h('span', { className: `fq-badge ${appMeta.cls}` }, appMeta.text)
                      ),

                      // 当前已选剧集封面、上线时间、频段与分类概览条
                      h('div', { className: 'fq-selected-hero', 'data-fq-selected-hero': activeTask.taskId },
                        renderCoverThumb(activeTask, 'lg'),
                        h('div', { className: 'fq-selected-info' },
                          h('div', { className: 'fq-selected-title-row' },
                            h('span', { className: 'fq-selected-title' }, activeTask.title),
                            activeTask.gender
                              ? h('span', { className: `fq-tag ${genderBadgeCls(activeTask.gender)}` }, activeTask.gender)
                              : null,
                            (Array.isArray(activeTask.categories) && activeTask.categories.length
                              ? activeTask.categories.slice(0, 4)
                              : (activeTask.category ? [activeTask.category] : [])
                            ).map((ct) => h('span', { key: ct, className: 'fq-tag cat' }, ct))
                          ),
                          h('div', { className: 'fq-task-meta' },
                            h('span', null, `${activeTask.contentTypeLabel} · 共 ${activeTask.episodeCount} 集${activeTask.serialStatus ? `（${activeTask.serialStatus}）` : ''}`),
                            h('span', null, `· 任务/剧ID：${activeTask.bookId || activeTask.taskId}`)
                          ),
                          h('div', { className: 'fq-task-time' },
                            h('span', { className: 'fq-time-label' }, '上线时间：'),
                            h('span', { className: `fq-time-val ${activeTask.onlineTime ? '' : 'muted'}` }, activeTask.onlineTime || '平台未标注')
                          )
                        )
                      ),

                      // 权限不足 / 不支持解说混剪的如实阻断提示
                      activeTask.permissionDenied
                        ? h('div', { className: 'fq-banner bad' }, `权限不足：${activeTask.permissionReason || '当前账号无此任务推广权限，无法申领或下载。'}`)
                        : null,
                      activeTask.supportsJieshuoHunjian === false
                        ? h('div', { className: 'fq-banner bad' }, '当前任务不支持「解说混剪」发文类型，已按合规要求阻止提交申请。')
                        : null,

                      // 选集控件
                      h('div', { className: 'fq-col', style: { gap: '8px' } },
                        h('div', { className: 'fq-ep-bar' },
                          h('strong', { style: { fontSize: '13.5px' } }, `推广选集（已选 ${(activeTask.selectedEpisodes || []).length} 集 / 共 ${activeTask.episodeCount} 集）：`),
                          h('button', { type: 'button', className: 'fq-btn sm', onClick: () => applyQuickEpisodes(3) }, '前3集'),
                          h('button', { type: 'button', className: 'fq-btn sm', onClick: () => applyQuickEpisodes(5) }, '前5集'),
                          h('button', { type: 'button', className: 'fq-btn sm', onClick: () => applyQuickEpisodes(10) }, '前10集'),
                          h('button', { type: 'button', className: 'fq-btn sm', onClick: () => applyQuickEpisodes(activeTask.episodeCount || 10) }, '全选'),
                          h('input', {
                            className: 'fq-input',
                            style: { maxWidth: '150px', height: '30px' },
                            value: epInput,
                            placeholder: '如 1-5,8',
                            onChange: (e) => setEpInput(e.target.value),
                            onBlur: () => {
                              const parsed = parseEpRange(epInput, activeTask.episodeCount || 200);
                              if (parsed.length) void syncTaskDraft({ selectedEpisodes: parsed });
                            }
                          })
                        ),
                        h('div', { className: 'fq-ep-grid' },
                          Array.from({ length: Math.min(30, Math.max(1, Number(activeTask.episodeCount) || 10)) }, (_, idx) => {
                            const no = idx + 1;
                            const active = (activeTask.selectedEpisodes || []).includes(no);
                            return h('button', {
                              key: no,
                              type: 'button',
                              className: `fq-ep-pill ${active ? 'active' : ''}`,
                              onClick: () => toggleEpisode(no)
                            }, `第${no}集`);
                          })
                        )
                      ),

                      // 规则与别名候选编辑
                      h('div', { className: 'fq-note' },
                        `别名规则（页面读取）：${activeTask.rules?.ruleText || '4-8个常用汉字'}（字数 ${activeTask.rules?.minLength || 4}-${activeTask.rules?.maxLength || 8} 字）`
                      ),
                      needsAliasRecovery
                        ? h('div', { className: 'fq-banner warn' }, '该任务已提交/获批但本地别名尚未回读同步：请点击「刷新真实审核状态」自动从番茄申词记录回读，或直接在下方补填已获批别名后点击「保存已获批别名」。')
                        : null,
                      h('div', { className: 'fq-search-row' },
                        h('input', {
                          className: 'fq-input',
                          readOnly: submitted && !needsAliasRecovery,
                          value: aliasDraft,
                          placeholder: needsAliasRecovery
                            ? '可点击「刷新真实审核状态」自动回读，或在此手动补填已获批别名'
                            : '自动生成简短好读易搜的常用汉字别名，可手动修改',
                          onChange: (e) => setAliasDraft(e.target.value),
                          onBlur: () => {
                            if (submitted && !needsAliasRecovery) return;
                            if (needsAliasRecovery && !aliasDraft.trim()) return;
                            if (aliasDraft.trim() !== String(activeTask.aliasName || '').trim()) {
                              void syncTaskDraft({ aliasName: aliasDraft, recoverAlias: needsAliasRecovery });
                            }
                          }
                        }),
                        needsAliasRecovery
                          ? h('button', {
                              type: 'button',
                              className: 'fq-btn primary',
                              disabled: Boolean(busyAction) || !aliasDraft.trim(),
                              onClick: () => void syncTaskDraft({ aliasName: aliasDraft, recoverAlias: true })
                            }, '保存已获批别名')
                          : h('button', {
                              type: 'button',
                              className: 'fq-btn soft',
                              disabled: submitted || Boolean(busyAction),
                              onClick: () => void syncTaskDraft({ regenerate: true })
                            }, busyAction === 'suggest' ? '正在生成新别名…' : '换一批新别名（4-5字）')
                      ),
                      (!submitted && activeTask.candidateAliases && activeTask.candidateAliases.length)
                        ? h('div', { className: 'fq-candidates' },
                            activeTask.candidateAliases.map((cand) =>
                              h('button', {
                                key: cand.alias,
                                type: 'button',
                                className: `fq-cand-chip ${aliasDraft === cand.alias ? 'active' : ''}`,
                                onClick: () => {
                                  setAliasDraft(cand.alias);
                                  void syncTaskDraft({ aliasName: cand.alias });
                                }
                              }, `${cand.alias}（${cand.length}字）`)
                            )
                          )
                        : null,

                      validation && !validation.ok
                        ? h('div', { className: 'fq-banner bad' }, validation.errors.map((e) => e.message).join('；'))
                        : (validation?.warnings?.length
                            ? h('div', { className: 'fq-banner warn' }, validation.warnings.join('；'))
                            : null),

                      // 发布渠道勾选
                      h('div', { className: 'fq-channels' },
                        h('span', { className: 'fq-note', style: { alignSelf: 'center', fontWeight: 700 } }, '发布渠道：'),
                        (activeTask.channels || ['抖音']).map((ch) =>
                          h('label', { key: ch, className: 'fq-channel-cb' },
                            h('input', {
                              type: 'checkbox',
                              disabled: submitted,
                              checked: (activeTask.selectedChannels || []).includes(ch),
                              onChange: () => toggleChannel(ch)
                            }),
                            h('span', null, ch)
                          )
                        )
                      ),

                      // 申请前明确汇总卡
                      h('div', { className: 'fq-summary-grid' },
                        h('div', { className: 'fq-kv' },
                          h('span', { className: 'fq-kv-label' }, '剧集与内容类型'),
                          h('span', { className: 'fq-kv-val' }, `${activeTask.title}（${activeTask.contentTypeLabel}${activeTask.gender ? ' · ' + activeTask.gender : ''}）`)
                        ),
                        h('div', { className: 'fq-kv' },
                          h('span', { className: 'fq-kv-label' }, '任务 ID / 选集'),
                          h('span', { className: 'fq-kv-val' }, `${activeTask.taskId} · 第 ${formatEpRange(activeTask.selectedEpisodes)} 集`)
                        ),
                        h('div', { className: 'fq-kv' },
                          h('span', { className: 'fq-kv-label' }, submitted ? '已提交别名' : '拟申请常用字别名'),
                          h('span', { className: 'fq-kv-val' }, aliasDraft || '（待填入）')
                        ),
                        h('div', { className: 'fq-kv' },
                          h('span', { className: 'fq-kv-label' }, '发文类型（强制回读确认）'),
                          h('span', { className: 'fq-kv-val' }, activeTask.publishTypeConfirmed ? `已回读确认：${activeTask.publishType || '解说混剪'}` : '解说混剪（提交前自动回读校验）')
                        )
                      ),

                      activeTask.reviewNote
                        ? h('div', { className: 'fq-note' }, `审核/页面回执：${activeTask.reviewNote}`)
                        : null,

                      h('div', { className: 'fq-actions' },
                        h('button', {
                          type: 'button',
                          className: 'fq-btn primary',
                          disabled: submitted || Boolean(busyAction) || activeTask.permissionDenied || activeTask.supportsJieshuoHunjian === false || !aliasDraft.trim(),
                          onClick: () => handleApplyAlias({ autoSwapOnDuplicate: false })
                        }, submitted ? '别名与渠道已提交' : busyAction === 'apply' ? '正在提交别名…' : '提交别名申请'),
                        activeTask.applicationStatus === 'duplicate_alias'
                          ? h('button', {
                              type: 'button',
                              className: 'fq-btn warn',
                              disabled: Boolean(busyAction),
                              onClick: () => handleApplyAlias({ autoSwapOnDuplicate: true })
                            }, '重名自动换名并重试')
                          : null,
                        h('button', {
                          type: 'button',
                          className: 'fq-btn',
                          disabled: Boolean(busyAction),
                          onClick: handleRefreshStatus
                        }, busyAction === 'status' ? '查询中…' : '刷新真实审核状态')
                      )
                    ),

                    // Step 3: 授权素材隔离下载
                    h('div', { className: 'fq-card' },
                      h('div', { className: 'fq-card-head' },
                        h('h3', { className: 'fq-card-title' },
                          h('span', { className: 'fq-step-num' }, '3'),
                          '授权素材隔离下载与完整性校验'
                        ),
                        h('span', { className: `fq-badge ${dlMeta.cls}` }, dlMeta.text)
                      ),
                      !isApproved
                        ? h('div', { className: 'fq-banner warn' }, `当前任务尚未获批授权（状态：${appMeta.text}）。仅当官方审核状态为「已获批授权」后才允许下载素材，请先完成申领并刷新审核状态。`)
                        : null,
                      h('div', { className: 'fq-note' },
                        '隔离保存目录（绝不混入星图原片根目录',
                        sourceDir ? ` ${sourceDir}` : '',
                        '）：',
                        h('code', null, activeTask.downloadDir || state?.downloadsRoot || '')
                      ),
                      h('div', { className: 'fq-progress-track' },
                        h('div', {
                          className: `fq-progress-fill ${activeTask.download?.status === 'done' ? 'ok' : ''}`,
                          style: { width: `${Math.min(100, Math.max(0, Number(activeTask.download?.percent || 0)))}%` }
                        })
                      ),
                      h('div', { className: 'fq-note' },
                        activeTask.download?.message || `已校验 ${verifiedCount} / ${orderedDlEps.length} 集`
                      ),
                      h('div', { className: 'fq-ep-dl-list' },
                        orderedDlEps.map((ep) => {
                          const badge = ep.status === 'done' && ep.verified
                            ? { text: `已校验 · ${fmtBytes(ep.bytes)}`, cls: 'ok' }
                            : ep.status === 'downloading'
                              ? { text: '下载中…', cls: 'info' }
                              : ep.status === 'failed' || ep.status === 'interrupted'
                                ? { text: ep.error || '失败可续办', cls: 'bad' }
                                : { text: '待下载', cls: '' };
                          return h('div', { key: ep.episodeNo, className: 'fq-ep-dl-row' },
                            h('span', null, `第 ${String(ep.episodeNo).padStart(2, '0')} 集 ${ep.name ? `· ${ep.name}` : ''}`),
                            h('span', { className: `fq-badge ${badge.cls}` }, badge.text)
                          );
                        })
                      ),
                      h('div', { className: 'fq-actions' },
                        h('button', {
                          type: 'button',
                          className: 'fq-btn primary',
                          disabled: Boolean(busyAction) || !isApproved,
                          onClick: () => handleDownload(false)
                        }, busyAction === 'download' ? '下载校验中…' : '下载选定剧集素材'),
                        hasFailedDl
                          ? h('button', {
                              type: 'button',
                              className: 'fq-btn warn',
                              disabled: Boolean(busyAction) || !isApproved,
                              onClick: () => handleDownload(true)
                            }, '失败续办（仅重试未完成集）')
                          : null,
                        h('button', {
                          type: 'button',
                          className: 'fq-btn',
                          disabled: Boolean(busyAction),
                          onClick: handleOpenDir
                        }, '打开隔离素材目录')
                      )
                    ),

                    // Step 4: 导入工作台项目 -> 对接 DUAN-20 别名版解说设置
                    h('div', { className: 'fq-card' },
                      h('div', { className: 'fq-card-head' },
                        h('h3', { className: 'fq-card-title' },
                          h('span', { className: 'fq-step-num' }, '4'),
                          '导入工作台项目并进入解说设置'
                        ),
                        activeTask.projectId ? h('span', { className: 'fq-badge ok' }, `已关联：${activeTask.projectId}`) : h('span', { className: 'fq-badge' }, '待导入')
                      ),
                      h('div', { className: 'fq-note' },
                        '导入将自动按集序写入素材并带入内容类型、任务 ID、核准别名、授权状态和允许渠道，默认锁定「别名分佣版（editionMode=alias）」：绝不覆盖旧成片、绝不误用星图挂载、绝不写入未核实的「免费/已完结」声明。'
                      ),
                      h('div', { className: 'fq-actions' },
                        h('button', {
                          type: 'button',
                          className: 'fq-btn primary',
                          disabled: Boolean(busyAction) || Boolean(running) || verifiedCount === 0,
                          onClick: handleImportProject
                        }, running ? '等待当前任务完成后导入' : (busyAction === 'import' ? '导入项目中…' : (activeTask.projectId ? '更新素材并进入解说设置' : '导入并进入解说设置'))),
                        activeTask.projectId
                          ? h('button', {
                              type: 'button',
                              className: 'fq-btn soft',
                              disabled: Boolean(running),
                              onClick: () => {
                                if (typeof onProjectReady === 'function') void onProjectReady(activeTask.projectId);
                                else if (typeof openProject === 'function') {
                                  void openProject(activeTask.projectId);
                                  if (typeof goTab === 'function') goTab('basic');
                                }
                              }
                            }, '打开已关联项目')
                          : null
                      )
                    )
                  )
            )
          )
    );
  }

  window.__AIV_FANQIE_PAGE__ = {
    FanqiePage,
    version: 'duan22-1.1'
  };
})();
