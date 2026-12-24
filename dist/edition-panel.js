// Dual-Edition & Alias Commission Panel for Production Page (DUAN-20).
// Reuses React runtime passed in from dist/app.js and existing dark workbench CSS tokens.

(function () {
  const EDITION_MODES = [
    ['standard', '普通版（保留原行为）'],
    ['starmap', '星图版（主号官方挂载）'],
    ['alias', '别名分佣版（番茄入库别名）'],
    ['both', '双版同时导出（星图版 + 别名分佣版）']
  ];

  const ALIAS_STATUSES = [
    ['approved', '已核准入库（可使用）'],
    ['missing', '别名缺失（阻止导出）'],
    ['expired', '已失效 / 任务下架（阻止）'],
    ['mismatch', '与绑定任务不符（阻止）']
  ];

  const TITLE_SEARCH_CMD_RE = /(?:打开红果.{0,6}搜|去红果.{0,4}搜|红果.{0,4}搜索|搜索【|搜【|评论区置顶看|看置顶评论|口令码)/i;

  function stripEpisodeSuffix(raw) {
    let s = String(raw || '').replace(/[《》]/g, '').trim();
    if (!s) return '';
    s = s.replace(/-[0-9a-z]{6,10}$/, '').trim();
    const patterns = [
      /[\s\-_·—–]*(?:[（(\[【]\s*)?第?\s*\d{1,4}\s*(?:[-–—~至到]\s*\d{1,4}\s*)?[集话期回部季](?:\s*[）)\]】])?\s*$/,
      /[\s\-_·—–]*[（(\[【]\s*\d{1,4}\s*[-–—~至到]\s*\d{1,4}\s*[）)\]】]\s*$/,
      /(?:EP|Ep|ep|E)\s*\d{1,4}(?:\s*[-–—~]\s*\d{1,4})?\s*$/,
      /[\s\-_·—–]+\d{1,10}(?:\s*[-–—~至到]\s*\d{1,10})*(?:\s*[\-_·—–]\s*\d{1,10})*\s*$/
    ];
    while (true) {
      const before = s;
      for (const re of patterns) s = s.replace(re, '').trim();
      s = s.replace(/^[\s\-_·—–~]+|[\s\-_·—–~]+$/g, '');
      if (s === before) break;
    }
    return s;
  }

  function resolveLeftBadge(al) {
    const freeOk = !!al.allEpisodesFreeVerified && !!String(al.freeEvidence || '').trim();
    const completedOk = !!al.completedVerified && !!String(al.completedEvidence || '').trim();
    const platOk = al.platformAllowsStatusBadge !== false;
    const warnings = [];
    if (!platOk) {
      warnings.push('当前平台或任务不允许画面状态贴字，已自动移除左侧贴字');
      return { text: '', freeOk, completedOk, platOk, warnings };
    }
    const parts = [];
    if (freeOk) parts.push('免费看全集');
    else warnings.push(al.allEpisodesFreeVerified ? '已勾选「全集免费」但缺少核实依据，已去掉「免费看全集」' : '「全集免费」未核实，已去掉「免费看全集」');
    if (completedOk) parts.push('【已完结】');
    else warnings.push(al.completedVerified ? '已勾选「已完结」但缺少核实依据，已去掉「【已完结】」' : '「已完结」未核实，已去掉「【已完结】」');
    return { text: parts.join(''), freeOk, completedOk, platOk, warnings };
  }

  function buildTitleTemplate(al, badge) {
    if (al.promoTitle) return al.promoTitle;
    if (badge.freeOk && badge.completedOk) return '红果短剧！一口气追到大结局，这反转太过瘾了！';
    if (badge.completedOk) return '一口气追到大结局，这反转太过瘾了！';
    if (badge.freeOk) return '红果短剧！免费追剧太上头，这反转太过瘾了！';
    return '一口气追到高能反转处，这剧情太过瘾了！';
  }

  function buildCommentPreview(al, badge) {
    const cleanAlias = stripEpisodeSuffix(al.aliasName);
    if (!cleanAlias) return '（未填有效别名，禁止生成分佣评论，不回退真实剧名）';
    if (al.commentTemplate) {
      return al.commentTemplate.replace(/【别名名称】/g, `【${cleanAlias}】`).replace(/\{别名名称\}/g, cleanAlias);
    }
    if (badge.freeOk && badge.completedOk) {
      return `想看后续精彩剧情，打开红果，搜索【${cleanAlias}】，免费看剧直冲大结局！！`;
    }
    if (badge.freeOk) return `想看后续精彩剧情，打开红果，搜索【${cleanAlias}】，免费继续看后续！！`;
    if (badge.completedOk) return `想看后续精彩剧情，打开红果，搜索【${cleanAlias}】，直冲大结局！！`;
    return `想看后续精彩剧情，打开红果，搜索【${cleanAlias}】，继续看后续精彩剧情！！`;
  }

  function EditionPanel(props) {
    const React = props.React;
    const h = React.createElement;
    const { useState, useEffect, useCallback, useMemo, useRef } = React;
    const {
      api,
      artifactUrl,
      projectId,
      projectName,
      config,
      onConfig,
      notify,
      fail,
      onGoPublish,
      videoArtifact,
      publish,
      onCopyPublish,
      onExportJianying
    } = props;

    const [bundle, setBundle] = useState(null);
    const [exporting, setExporting] = useState(false);
    const [confirmingKey, setConfirmingKey] = useState('');
    const [previewTab, setPreviewTab] = useState('');
    const [coverBusy, setCoverBusy] = useState(false);
    const [videoDim, setVideoDim] = useState({ key: '', w: 0, h: 0 });
    const coverInputRef = useRef(null);

    const editionMode = config?.editionMode || 'standard';
    const internalDramaTitle = config?.internalDramaTitle !== undefined
      ? config.internalDramaTitle
      : stripEpisodeSuffix(config?.dramaTitle || config?.title || projectName || '');

    const sm = useMemo(() => ({
      dramaTitle: config?.starmapConfig?.dramaTitle !== undefined ? config.starmapConfig.dramaTitle : internalDramaTitle,
      taskName: config?.starmapConfig?.taskName || '',
      commercialDeclaration: config?.starmapConfig?.commercialDeclaration || '本视频含星图官方短剧推广内容，部分内容由 AI 辅助生成',
      copyrightNotice: config?.starmapConfig?.copyrightNotice || '使用巨量星图官方授权短剧素材制作'
    }), [config, internalDramaTitle]);

    const al = useMemo(() => ({
      taskId: config?.aliasConfig?.taskId || '',
      taskName: config?.aliasConfig?.taskName || '',
      aliasName: config?.aliasConfig?.aliasName || '',
      aliasStatus: config?.aliasConfig?.aliasStatus || (config?.aliasConfig?.aliasName ? 'approved' : 'missing'),
      taskAuthorized: !!config?.aliasConfig?.taskAuthorized,
      allEpisodesFreeVerified: !!config?.aliasConfig?.allEpisodesFreeVerified,
      freeEvidence: config?.aliasConfig?.freeEvidence || '',
      completedVerified: !!config?.aliasConfig?.completedVerified,
      completedEvidence: config?.aliasConfig?.completedEvidence || '',
      platformAllowsStatusBadge: config?.aliasConfig?.platformAllowsStatusBadge !== false,
      promoTitle: config?.aliasConfig?.promoTitle || '',
      commentTemplate: config?.aliasConfig?.commentTemplate || '',
      commercialDeclaration: config?.aliasConfig?.commercialDeclaration || '商业推广 · 内容由 AI 辅助生成（请按平台要求勾选商业/AI声明）',
      copyrightNotice: config?.aliasConfig?.copyrightNotice || '使用番茄达人中心授权素材制作，版权归原著作权方所有'
    }), [config]);

    const updateSm = (patch) => onConfig({ starmapConfig: { ...sm, ...patch } });
    const updateAl = (patch) => onConfig({ aliasConfig: { ...al, ...patch } });

    const loadEditions = useCallback(async () => {
      if (!projectId) {
        setBundle(null);
        return;
      }
      try {
        const res = await api(`/projects/${encodeURIComponent(projectId)}/editions`);
        setBundle(res);
      } catch {
        setBundle(null);
      }
    }, [api, projectId]);

    useEffect(() => {
      setPreviewTab('');
    }, [editionMode, projectId]);

    useEffect(() => {
      void loadEditions();
    }, [loadEditions, editionMode, internalDramaTitle, sm.dramaTitle, al.aliasName, al.aliasStatus, al.allEpisodesFreeVerified, al.freeEvidence, al.completedVerified, al.completedEvidence, al.platformAllowsStatusBadge]);

    const badge = useMemo(() => resolveLeftBadge(al), [al]);
    const cleanSmTitle = stripEpisodeSuffix(sm.dramaTitle || internalDramaTitle);
    const cleanAlName = stripEpisodeSuffix(al.aliasName);
    const cleanReal = stripEpisodeSuffix(internalDramaTitle);

    const aliasBlockers = useMemo(() => {
      const list = [];
      if (!cleanAlName || al.aliasStatus === 'missing') {
        list.push('别名缺失：请填写任务核准入库的专属别名（阻止生成分佣版，绝不回退真实剧名）');
      } else if (al.aliasStatus === 'expired') {
        list.push(`别名「${cleanAlName}」已失效或任务下架，阻止生成分佣版`);
      } else if (al.aliasStatus === 'mismatch') {
        list.push(`别名「${cleanAlName}」与当前绑定任务不符，阻止错用`);
      }
      if (cleanAlName && cleanReal && cleanAlName.toLowerCase() === cleanReal.toLowerCase()) {
        list.push(`对外别名不得直接使用内部真实剧名「${cleanReal}」`);
      }
      if (!al.taskId && !al.taskName) {
        list.push('请绑定推广任务编号或任务名称');
      }
      if (al.promoTitle && TITLE_SEARCH_CMD_RE.test(al.promoTitle)) {
        list.push('分佣标题禁止硬加搜索指令，请改为追剧感受模板');
      }
      if (cleanReal && cleanReal.length >= 2) {
        if (al.promoTitle && al.promoTitle.includes(cleanReal)) list.push(`分佣标题包含真实剧名「${cleanReal}」`);
        if (al.commentTemplate && al.commentTemplate.includes(cleanReal)) list.push(`评论模板包含真实剧名「${cleanReal}」`);
      }
      return list;
    }, [cleanAlName, cleanReal, al]);

    const needStarmap = editionMode === 'starmap' || editionMode === 'both';
    const needAlias = editionMode === 'alias' || editionMode === 'both';

    const saveAndExportEditions = async (targets) => {
      if (!projectId) {
        fail('请先选择或创建一个项目');
        return;
      }
      setExporting(true);
      try {
        const nextConfig = {
          ...config,
          editionMode,
          internalDramaTitle: cleanReal,
          starmapConfig: sm,
          aliasConfig: al
        };
        const res = await api(`/projects/${encodeURIComponent(projectId)}/render-editions`, {
          method: 'POST',
          // 长片(10 集 1080x1920)分版重渲实测需 6~10 分钟，3 分钟会让前端提前 abort，
          // 误报「导出失败」而后台其实仍在渲染并最终成功
          timeoutMs: 20 * 60 * 1e3,
          body: JSON.stringify({
            config: nextConfig,
            editions: targets,
            sync: true
          })
        });
        setBundle(res.bundle || null);
        if (targets.includes('starmap') || targets.includes('alias') || targets.includes('standard')) {
          setPreviewTab(targets.includes(editionMode) ? editionMode : targets[0]);
        }
        notify(`分版成片已导出完成（${targets.map((k) => k === 'starmap' ? '星图版' : '别名分佣版').join(' + ')}），互不覆盖`);
        await loadEditions();
      } catch (err) {
        fail('分版成片导出失败：' + (err.message || err));
      } finally {
        setExporting(false);
      }
    };

    const confirmEdition = async (edKey, fp) => {
      if (!projectId) return;
      setConfirmingKey(edKey);
      try {
        await api(`/publish/project-bundle/${encodeURIComponent(projectId)}/confirm-video`, {
          method: 'POST',
          body: JSON.stringify({ edition: edKey, videoFingerprint: fp })
        });
        notify(`已确认「${edKey === 'starmap' ? '星图版' : (edKey === 'alias' ? '别名分佣版' : '普通版')}」成片可用于发布`);
        await loadEditions();
      } catch (err) {
        fail('确认成片失败：' + (err.message || err));
      } finally {
        setConfirmingKey('');
      }
    };

    const renderedEditions = bundle?.editions || {};
    const editionTabs = [
      ['starmap', '星图版'],
      ['alias', '别名版'],
      ['standard', '普通版']
    ];
    const hasStandard = !!(renderedEditions.standard?.exists || videoArtifact || editionMode === 'standard');
    const visibleTabs = editionTabs.filter(([key]) => key !== 'standard' || hasStandard);
    const availableKeys = editionTabs.filter(([key]) => !!renderedEditions[key]?.exists).map(([key]) => key);
    const visibleKeys = visibleTabs.map(([key]) => key);
    const availableVisible = availableKeys.filter((key) => visibleKeys.includes(key));
    const fallbackKey = editionMode === 'both'
      ? (availableVisible[0] || visibleKeys[0])
      : (visibleKeys.includes(editionMode)
        ? (renderedEditions[editionMode]?.exists ? editionMode : (availableVisible[0] || editionMode))
        : (availableVisible[0] || visibleKeys[0]));
    const activeKey = visibleKeys.includes(previewTab) ? previewTab : fallbackKey;
    const activeEd = renderedEditions[activeKey] || null;
    const activeVideo = activeEd?.video
      || (activeKey === 'standard' && videoArtifact ? { relativePath: videoArtifact.path, fingerprint: '' } : null);
    const activeCoverObj = activeEd?.cover || bundle?.cover || null;
    const activeCoverPath = activeCoverObj?.relativePath || '';
    const activeCoverSrc = activeCoverPath
      ? (artifactUrl(projectId, activeCoverPath) + (activeCoverObj?.fingerprint ? ('?v=' + encodeURIComponent(activeCoverObj.fingerprint)) : ''))
      : '';
    const activeCoverCustom = !!(activeEd?.cover?.custom);
    const activeLabel = activeKey === 'starmap' ? '星图版' : (activeKey === 'alias' ? '别名分佣版' : '普通版');
    const activeVideoKey = activeVideo
      ? [projectId, activeKey, activeVideo.fingerprint || activeVideo.relativePath].join('-')
      : '';
    const metaW = Number(activeEd?.meta?.width || 0);
    const metaH = Number(activeEd?.meta?.height || 0);
    const effW = (videoDim.key === activeVideoKey && videoDim.w) ? videoDim.w : metaW;
    const effH = (videoDim.key === activeVideoKey && videoDim.h) ? videoDim.h : metaH;
    const hasDims = effW > 0 && effH > 0;
    const isLandscape = hasDims && effW > effH;
    const isSquare = hasDims && effW === effH;
    const orientClass = hasDims ? (isLandscape ? ' landscape' : (isSquare ? ' square' : '')) : '';
    const ratioText = (() => {
      if (!hasDims) return '';
      const gcd = (a, b) => (b ? gcd(b, a % b) : a);
      const d = gcd(effW, effH) || 1;
      const rw = effW / d;
      const rh = effH / d;
      return (rw <= 32 && rh <= 32) ? `${rw}:${rh}` : '';
    })();
    const sizeLabel = hasDims
      ? `${effW}×${effH}（${isLandscape ? '横版' : (isSquare ? '方形' : '竖版')}${ratioText ? ' ' + ratioText : ''}）`
      : '';

    const openCoverPicker = () => {
      if (!projectId || coverBusy) return;
      if (coverInputRef.current) {
        coverInputRef.current.value = '';
        coverInputRef.current.click();
      }
    };

    const handleCoverFileChange = async (event) => {
      const file = event?.target?.files?.[0];
      if (!file || !projectId) return;
      const mime = String(file.type || '').toLowerCase();
      if (mime && !['image/jpeg', 'image/jpg', 'image/png', 'image/webp'].includes(mime)) {
        fail('请选择 JPG、PNG 或 WEBP 格式的封面图片');
        return;
      }
      if (file.size > 15 * 1024 * 1024) {
        fail('封面图片不能超过 15 MB');
        return;
      }
      setCoverBusy(true);
      try {
        const dataUrl = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result || ''));
          reader.onerror = () => reject(new Error('读取图片文件失败'));
          reader.readAsDataURL(file);
        });
        const res = await api(`/projects/${encodeURIComponent(projectId)}/cover`, {
          method: 'POST',
          body: JSON.stringify({ edition: activeKey, filename: file.name || 'cover.jpg', dataUrl })
        });
        if (res && res.editions) setBundle(res);
        else await loadEditions();
        notify(`已更换${activeLabel}封面`);
      } catch (err) {
        fail('更换封面失败：' + String(err?.message || err));
      } finally {
        setCoverBusy(false);
        if (coverInputRef.current) coverInputRef.current.value = '';
      }
    };

    const handleCoverReset = async () => {
      if (!projectId || coverBusy) return;
      setCoverBusy(true);
      try {
        const res = await api(`/projects/${encodeURIComponent(projectId)}/cover`, {
          method: 'POST',
          body: JSON.stringify({ edition: activeKey, reset: true })
        });
        if (res && res.editions) setBundle(res);
        else await loadEditions();
        notify(`已恢复${activeLabel}默认封面`);
      } catch (err) {
        fail('恢复默认封面失败：' + String(err?.message || err));
      } finally {
        setCoverBusy(false);
      }
    };

    const publishBox = publish ? h('div', { className: 'ed-section ed-pub-section' },
      h('div', { className: 'ed-pub-head' },
        h('div', { className: 'ed-sec-title' }, '默认发布文案'),
        typeof onCopyPublish === 'function' ? h('button', {
          type: 'button',
          className: 'mini soft',
          onClick: () => onCopyPublish(publish)
        }, '复制全部') : null
      ),
      h('div', { className: 'publish' },
        h('div', { className: 'pubtitle' }, publish.title || ''),
        publish.description ? h('div', { className: 'pubdesc' }, publish.description) : null,
        (publish.hashtags || []).length ? h('div', { className: 'pubtags' }, (publish.hashtags || []).map((tag) => h('span', { key: tag, className: 'pubtag' }, tag))) : null
      )
    ) : null;

    const previewCol = h('div', { className: 'ed-preview-col' },
      h('div', { className: 'ed-sec-title', style: { textAlign: 'center' } }, '成片视频预览'),
      h('div', { className: 'a-ed-links', role: 'tablist', 'aria-label': '切换预览版本', style: { justifyContent: 'center', marginTop: 8 } },
        visibleTabs.map(([key, label], index) => h(React.Fragment, { key },
          index > 0 ? h('span', null, '/') : null,
          h('button', {
            type: 'button',
            className: 'a-ed-link ' + (activeKey === key ? 'on' : ''),
            onClick: () => setPreviewTab(key)
          }, label)
        ))
      ),
      h('div', { className: 'ed-video-stage' },
        activeVideo ? h(React.Fragment, null,
          h('div', { className: 'ed-cover-box' },
            activeCoverSrc
              ? h('img', {
                  className: 'ed-cover-img clickable',
                  src: activeCoverSrc,
                  alt: '视频封面',
                  title: '点击更换封面',
                  onClick: openCoverPicker
                })
              : h('div', {
                  className: 'ed-cover-empty clickable',
                  role: 'button',
                  tabIndex: 0,
                  title: '点击上传自定义封面',
                  onClick: openCoverPicker,
                  onKeyDown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openCoverPicker(); } }
                }, '暂无封面'),
            h('div', { className: 'ed-cover-cap' }, activeCoverCustom ? '自定义封面' : '视频封面'),
            h('input', {
              ref: coverInputRef,
              type: 'file',
              accept: 'image/png,image/jpeg,image/webp',
              style: { display: 'none' },
              'aria-label': '选择自定义封面图片',
              onChange: handleCoverFileChange
            }),
            h('div', { className: 'ed-cover-actions' },
              h('button', {
                type: 'button',
                className: 'mini soft ed-cover-btn',
                disabled: coverBusy,
                onClick: openCoverPicker
              }, coverBusy ? '处理中…' : '更换封面'),
              activeCoverCustom ? h('button', {
                type: 'button',
                className: 'mini ghost ed-cover-btn',
                disabled: coverBusy,
                onClick: handleCoverReset
              }, '恢复默认') : null
            )
          ),
          h('div', {
            className: 'ed-phone-video' + orientClass,
            'data-video-orient': hasDims ? (isLandscape ? 'landscape' : (isSquare ? 'square' : 'portrait')) : '',
            'data-video-size': hasDims ? `${effW}x${effH}` : ''
          },
            h('video', {
              key: activeVideoKey,
              controls: true,
              playsInline: true,
              src: artifactUrl(projectId, activeVideo.relativePath) + (activeVideo.fingerprint ? ('?h=' + encodeURIComponent(activeVideo.fingerprint)) : ''),
              onLoadedMetadata: (e) => {
                const el = e.currentTarget;
                const w = Number(el.videoWidth || 0);
                const hh = Number(el.videoHeight || 0);
                if (w > 0 && hh > 0) setVideoDim({ key: activeVideoKey, w, h: hh });
              }
            })
          )
        ) : h('div', { className: 'ed-phone-video' },
          h('div', { className: 'ed-video-empty' }, '当前版本尚未导出成片', h('br'), '点右上角导出按钮生成后可在此预览播放')
        )
      ),
      activeEd?.stale ? h('div', { className: 'pub-err', style: { marginTop: 8, textAlign: 'center' } }, activeEd.staleReason) : null,
      h('div', { className: 'ed-preview-meta', 'data-preview-size': hasDims ? `${effW}x${effH}` : '' },
        activeVideo ? ('当前预览：' + activeLabel + (sizeLabel ? ' · ' + sizeLabel : '')) : ('当前选择：' + activeLabel + ' · 待导出')
      ),
      h('div', { className: 'ed-preview-actions' },
        activeEd?.video && !activeEd?.stale ? h('button', {
          type: 'button',
          className: activeEd.video.confirmed ? 'mini' : 'fbtn primary',
          disabled: confirmingKey === activeKey,
          onClick: () => confirmEdition(activeKey, activeEd.video.fingerprint)
        }, activeEd.video.confirmed ? '已确认该版 √' : '确认该版成片') : null,
        activeEd?.stale && activeKey !== 'standard' ? h('button', {
          type: 'button',
          className: 'mini',
          disabled: exporting,
          onClick: () => saveAndExportEditions([activeKey])
        }, '重新导出该版') : null,
        activeKey === 'standard' && activeVideo && typeof onExportJianying === 'function' ? h('button', {
          type: 'button',
          className: 'mini soft',
          onClick: () => onExportJianying()
        }, '导出剪映包') : null
      ),
      h('div', { className: 'hint', style: { marginTop: 8, textAlign: 'center' } },
        '左侧为成片封面（默认自动获取，可手动更换），右侧为实际导出的成片，可直接播放检查；切换上方版本查看对应成片。'
      )
    );

    const targetEdKeys = editionMode === 'both' ? ['starmap', 'alias'] : (editionMode === 'standard' ? [] : [editionMode]);
    const targetsAlreadyReady = targetEdKeys.length > 0 && targetEdKeys.every((k) => renderedEditions[k]?.exists && !renderedEditions[k]?.stale);

    return h('div', { className: 'card ed-card' },
      h('div', { className: 'vs-title pub-head-row', style: { marginBottom: 8 } },
        h('span', null, '成片分版与别名分佣设置（星图版 / 别名分佣版）'),
        h('span', { className: 'pub-head-acts' },
          h('select', {
            value: editionMode,
            'aria-label': '导出版本模式',
            onChange: (e) => onConfig({ editionMode: e.target.value })
          }, EDITION_MODES.map(([val, lbl]) => h('option', { key: val, value: val }, lbl))),
          editionMode !== 'standard' ? h('button', {
            type: 'button',
            className: targetsAlreadyReady ? 'fbtn soft' : 'fbtn primary',
            disabled: exporting || !projectId || (needAlias && aliasBlockers.length > 0),
            onClick: () => saveAndExportEditions(targetEdKeys)
          }, exporting ? '分版导出中…' : (
            editionMode === 'both'
              ? (targetsAlreadyReady ? '重新导出双版成片' : '导出双版成片')
              : `${targetsAlreadyReady ? '重新导出' : '导出'}${editionMode === 'starmap' ? '星图版' : '别名分佣版'}`
          )) : null,
          onGoPublish && projectId ? h('button', {
            type: 'button',
            className: 'fbtn ghost',
            onClick: () => onGoPublish()
          }, '去多账号发布页') : null
        )
      ),
      h('div', { className: 'hint', style: { marginBottom: 10 } },
        editionMode === 'standard'
          ? '当前为「普通版」，完全保留历史项目与原有输出（output/final.mp4）。需要做抖音主号星图与小号别名分佣分流时，可在上方切换「星图版」「别名分佣版」或「双版同时导出」。'
          : '星图版与别名分佣版分别保存在独立目录（output/editions/starmap 与 output/editions/alias），各自拥有独立成片、封面和发布文案，互不覆盖；生成成片后修改「星图挂载任务」关键词不会使成片失效，可直接点击「确认该版成片」；仅变更星图版《剧名》或别名/免费/完结核验后才需重新导出。'
      ),
      h('div', { className: 'ed-grid' + (editionMode !== 'standard' || publishBox ? '' : ' ed-grid-single') },
        (editionMode !== 'standard' || publishBox) ? h('div', { className: 'ed-form-col' },
          editionMode !== 'standard' ? h('div', { className: 'ed-section' },
            h('div', { className: 'ed-sec-title' }, '1. 内部剧名与对外别名分离'),
            h('div', { className: 'ed-row' },
              h('label', null, '内部真实剧名'),
              h('input', {
                type: 'text',
                value: internalDramaTitle,
                placeholder: '从星图任务详情抓取的真实剧名（不带集数）',
                onChange: (e) => onConfig({ internalDramaTitle: e.target.value })
              })
            ),
            needStarmap ? h(React.Fragment, null,
              h('div', { className: 'ed-row' },
                h('label', null, '星图版《剧名》'),
                h('input', {
                  type: 'text',
                  value: sm.dramaTitle,
                  placeholder: '星图版顶部《剧名》，自动去集数',
                  onChange: (e) => updateSm({ dramaTitle: e.target.value })
                })
              ),
              h('div', { className: 'ed-row' },
                h('label', null, '星图挂载任务'),
                h('input', {
                  type: 'text',
                  value: sm.taskName,
                  placeholder: '星图任务名 / 星图搜索关键词（不加别名贴字或自动评论）',
                  onChange: (e) => updateSm({ taskName: e.target.value })
                })
              )
            ) : null
          ) : null,
          editionMode !== 'standard' && needAlias ? h('div', { className: 'ed-section' },
            h('div', { className: 'ed-sec-title' }, '2. 别名分佣版绑定与事实核验'),
            h('div', { className: 'ed-row' },
              h('label', null, '绑定任务号 / 名'),
              h('div', { style: { display: 'flex', gap: 6 } },
                h('input', {
                  type: 'text',
                  style: { flex: '0 0 120px' },
                  value: al.taskId,
                  placeholder: '任务编号',
                  onChange: (e) => updateAl({ taskId: e.target.value })
                }),
                h('input', {
                  type: 'text',
                  style: { flex: 1 },
                  value: al.taskName,
                  placeholder: '番茄达人中心任务名称',
                  onChange: (e) => updateAl({ taskName: e.target.value })
                })
              )
            ),
            h('div', { className: 'ed-row' },
              h('label', null, '获准入库别名'),
              h('div', { style: { display: 'flex', gap: 6 } },
                h('input', {
                  type: 'text',
                  style: { flex: 1 },
                  value: al.aliasName,
                  placeholder: '必填：已核准别名（不写集数、不写真实剧名）',
                  onChange: (e) => updateAl({
                    aliasName: e.target.value,
                    aliasStatus: e.target.value.trim() ? (al.aliasStatus === 'missing' ? 'approved' : al.aliasStatus) : 'missing'
                  })
                }),
                h('select', {
                  value: al.aliasStatus,
                  'aria-label': '别名状态',
                  onChange: (e) => updateAl({ aliasStatus: e.target.value })
                }, ALIAS_STATUSES.map(([v, l]) => h('option', { key: v, value: v }, l)))
              )
            ),
            h('label', { className: 'pub-radio', style: { marginTop: 4 } },
              h('input', {
                type: 'checkbox',
                checked: al.taskAuthorized,
                onChange: (e) => updateAl({ taskAuthorized: e.target.checked })
              }),
              ' 已在番茄达人中心核验任务在有效期内、渠道获准且红果 App 实测搜别名命中目标剧'
            ),
            h('div', { className: 'ed-verify-box' },
              h('div', { className: 'ed-row' },
                h('label', { className: 'pub-radio' },
                  h('input', {
                    type: 'checkbox',
                    checked: al.allEpisodesFreeVerified,
                    onChange: (e) => updateAl({ allEpisodesFreeVerified: e.target.checked })
                  }),
                  ' 全集免费已核实'
                ),
                h('input', {
                  type: 'text',
                  value: al.freeEvidence,
                  placeholder: '核实依据（如：番茄任务页确认红果全集免费）',
                  onChange: (e) => updateAl({ freeEvidence: e.target.value })
                })
              ),
              h('div', { className: 'ed-row' },
                h('label', { className: 'pub-radio' },
                  h('input', {
                    type: 'checkbox',
                    checked: al.completedVerified,
                    onChange: (e) => updateAl({ completedVerified: e.target.checked })
                  }),
                  ' 已完结已核实'
                ),
                h('input', {
                  type: 'text',
                  value: al.completedEvidence,
                  placeholder: '核实依据（如：红果实测全 80 集已完结）',
                  onChange: (e) => updateAl({ completedEvidence: e.target.value })
                })
              ),
              h('label', { className: 'pub-radio', style: { marginTop: 2 } },
                h('input', {
                  type: 'checkbox',
                  checked: al.platformAllowsStatusBadge,
                  onChange: (e) => updateAl({ platformAllowsStatusBadge: e.target.checked })
                }),
                ' 平台及任务允许左侧安全区显示状态贴字（关闭则自动去掉左侧贴字）'
              )
            ),
            h('div', { className: 'ed-row' },
              h('label', null, '追剧标题模板'),
              h('input', {
                type: 'text',
                value: al.promoTitle,
                placeholder: buildTitleTemplate({ ...al, promoTitle: '' }, badge),
                onChange: (e) => updateAl({ promoTitle: e.target.value })
              })
            ),
            h('div', { className: 'ed-row' },
              h('label', null, '号主评论模板'),
              h('input', {
                type: 'text',
                value: al.commentTemplate,
                placeholder: buildCommentPreview({ ...al, commentTemplate: '' }, badge),
                onChange: (e) => updateAl({ commentTemplate: e.target.value })
              })
            ),
            h('div', { className: 'hint' }, '实时评论预览：', buildCommentPreview(al, badge)),
            aliasBlockers.length ? h('div', { className: 'ed-alert bad' },
              aliasBlockers.map((msg, i) => h('div', { key: i }, '❌ ', msg))
            ) : null,
            badge.warnings.length ? h('div', { className: 'ed-alert warn' },
              badge.warnings.map((msg, i) => h('div', { key: i }, '⚠️ ', msg))
            ) : null
          ) : null,
          publishBox
        ) : null,
        previewCol
      )
    );
  }

  window.__AIV_EDITION_PANEL__ = { EditionPanel };
})();
