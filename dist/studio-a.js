// Scheme A (分步向导) Production Studio (Step 3) & Confirm Page (Step 4) — DUAN-17.
// Pixel-aligned with selected A.png top half while preserving 100% of existing pipeline,
// 6-step review, dual-edition rendering, and export workflows.

(function () {
  function fmtMMSS(sec) {
    const s = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
  }

  const OPENING_MODE_OPTIONS = [
    ['highlight_flashback', '高光原片开头（原声高光 + 倒叙补前因）'],
    ['summary_hook', '总结式开头（第三人称爽文开场）'],
    ['off', '关（不加额外片头）']
  ];

  function resolveOpeningModeUI(config) {
    const raw = String(config?.openingMode || '').trim().toLowerCase();
    if (raw === 'off' || raw === 'none' || raw === 'highlight_flashback' || raw === 'summary_hook') {
      return raw === 'none' ? 'off' : raw;
    }
    if (config && config.hotOpening === false) return 'off';
    return 'highlight_flashback';
  }

  function openingModeHintUI(config) {
    const mode = resolveOpeningModeUI(config);
    const tl = String(config?.timelineMode || 'normal').trim().toLowerCase();
    const nm = String(config?.narrationMode || 'insert').trim().toLowerCase();
    const ws = String(config?.writingStyle || 'drama_viral').trim();
    const locked = Boolean(String(config?.lockedScript || '').trim()) || String(config?.sourceMode || '').trim().toLowerCase() === 'custom';
    if (tl === 'source_locked' && mode !== 'off') {
      return { warn: true, text: '当前为「固定时长（单素材）」，片头模式自动按「关」处理（保留你的选择，切回「普通」后恢复）。' };
    }
    if (mode === 'highlight_flashback' && nm === 'full') {
      return { warn: true, text: '当前为「全解说（0% 原声）」，无法插入「高光原片开头」原声片段；切回「原片穿插」即可生效，或改选「总结式开头」（全解说可用）。' };
    }
    if (mode === 'highlight_flashback') {
      const coop = ws === 'highlight_flashback' ? ' 已与写作手法「高光倒叙」协同，不会生成两次开头。' : '';
      return { warn: false, text: '跨全部已选集综合对白、画面与剧情挑选最有槽点/反差的原声高光，播完接 1–2 句倒叙补前因，再顺叙正文（不漏前情、不复播该段）。' + coop };
    }
    if (mode === 'summary_hook') {
      const coop = ws === 'highlight_flashback' ? ' 正文直接顺接，不再起第二次头。' : '';
      const lockNote = locked ? ' 当前为自定义/锁定稿：已确认文字不会被改写，如需重生成总结式开场请重跑第 6 步写稿。' : '';
      return { warn: false, text: '0 秒直接配音，用第三人称短剧爽文节奏 2–3 句先讲困境与出人意料的选择/回报并留悬念，再顺接正文（无额外原声预告，不改后文口吻、穿插密度与时长）。' + coop + lockNote };
    }
    return { warn: false, text: '已关闭额外片头：不插入原声高光或总结式开场，直接从第一集顺叙进入正文。' };
  }

  function resolveDensityPct(config) {
    if ((config?.narrationMode || 'insert') === 'full') return 0;
    const d = config?.addOriginalDensity || 'auto';
    if (d === 'custom') {
      const n = Number(config?.originalRatioPct);
      return Number.isFinite(n) && n >= 10 && n <= 70 ? Math.round(n) : 35;
    }
    if (d === 'low') return 15;
    if (d === 'middle') return 28;
    if (d === 'high') return 42;
    const customFallback = Number(config?.originalRatioPct);
    if (Number.isFinite(customFallback) && customFallback >= 10 && customFallback <= 70) {
      return Math.round(customFallback);
    }
    return 20; // auto (~15-25%)
  }

  function normalizeScriptEntries(script) {
    if (!script) return [];
    const arr = Array.isArray(script) ? script : (script.lines || script.sentences || script.cues || []);
    if (Array.isArray(arr) && arr.length) {
      let cursor = 0;
      return arr.map((item, idx) => {
        if (typeof item === 'string') {
          const text = item.trim();
          const dur = Math.max(4, Math.round(text.length / 4.2));
          const start = cursor;
          cursor += dur;
          return { idx, start, duration: dur, kind: 'narration', text };
        }
        const text = String(item?.text || item?.content || '').trim();
        const kind = item?.kind === 'original' || item?.kind === 'hook' || item?.type === 'original' ? 'original' : 'narration';
        const start = Number.isFinite(Number(item?.start)) ? Number(item.start) : cursor;
        const duration = Number.isFinite(Number(item?.duration))
          ? Number(item.duration)
          : (Number.isFinite(Number(item?.end)) ? Math.max(1, Number(item.end) - start) : Math.max(4, Math.round(text.length / 4.2)));
        cursor = start + duration;
        return { idx, start, duration: Math.round(duration), kind, text };
      }).filter((x) => x.text);
    }
    const raw = typeof script === 'string' ? script : (script.text || script.full_text || script.script || '');
    let cursor = 0;
    return String(raw).split(/\n+/).map((s) => s.trim()).filter(Boolean).map((text, idx) => {
      const dur = Math.max(4, Math.round(text.length / 4.2));
      const start = cursor;
      cursor += dur;
      return { idx, start, duration: dur, kind: 'narration', text };
    });
  }

  function StudioAView(props) {
    const React = props.React;
    const h = React.createElement;
    const { useState, useEffect, useMemo } = React;
    const {
      api,
      artifactUrl,
      project,
      materials,
      totalDuration,
      config,
      onConfig,
      script,
      status,
      running,
      busy,
      videoArtifact,
      WRITING_STYLES,
      COPY_STYLES,
      COPY_STYLE_DESCS,
      VIDEO_DURATIONS,
      Switch,
      onStartRun,
      onConfirmRender,
      onGoTab,
      onGoPublish,
      onReloadArtifacts,
      notify,
      fail,
      renderSixStepPipeline
    } = props;

    const projectId = project?.id || '';
    const [savingScript, setSavingScript] = useState(false);

    const initialEntries = useMemo(() => normalizeScriptEntries(script), [script]);
    const [entries, setEntries] = useState(initialEntries);
    const [dirty, setDirty] = useState(false);

    useEffect(() => {
      setEntries(initialEntries);
      setDirty(false);
    }, [initialEntries, projectId]);

    const densityPct = resolveDensityPct(config);
    const estTotalSec = useMemo(() => {
      if (totalDuration > 0) return Math.min(300, Math.max(60, Math.round(totalDuration)));
      return 120;
    }, [totalDuration]);
    const estOriginalSec = Math.round((estTotalSec * densityPct) / 100);

    const handleSliderChange = (pct) => {
      const v = Math.max(0, Math.min(70, Math.round(Number(pct) || 0)));
      if (v === 0) {
        onConfig({ narrationMode: 'full', addOriginalDensity: 'auto', originalRatioPct: null, originalRatio: null });
      } else {
        const clamped = Math.max(10, v);
        onConfig({ narrationMode: 'insert', addOriginalDensity: 'custom', originalRatioPct: clamped, originalRatio: null });
      }
    };

    const setPresetDensity = (preset) => {
      if (preset === 'full') {
        onConfig({ narrationMode: 'full', addOriginalDensity: 'auto', originalRatioPct: null, originalRatio: null });
      } else {
        onConfig({ narrationMode: 'insert', addOriginalDensity: preset, originalRatioPct: null, originalRatio: null });
      }
    };

    const saveInlineScript = async (silent) => {
      if (!projectId) {
        fail('请先选择或创建一个项目');
        return false;
      }
      const lines = entries.map((e) => String(e.text || '').trim()).filter(Boolean);
      if (!lines.length) {
        fail('稿件为空，无法保存');
        return false;
      }
      setSavingScript(true);
      try {
        await api(`/projects/${encodeURIComponent(projectId)}/script`, {
          method: 'POST',
          body: JSON.stringify({ title: script?.title || project?.name || '', lines })
        });
        setDirty(false);
        if (!silent) notify(`已保存稿件（共 ${lines.length} 句）`);
        if (onReloadArtifacts) void onReloadArtifacts(projectId);
        return true;
      } catch (err) {
        fail('保存稿件失败：' + (err.message || err));
        return false;
      } finally {
        setSavingScript(false);
      }
    };

    const handleConfirmAndGenerate = async () => {
      if (!projectId) {
        fail('请先在「1 导入素材」添加原片视频');
        onGoTab('materials');
        return;
      }
      if (!entries.length) {
        fail('稿件为空，无法生成成片');
        return;
      }
      if (dirty) {
        const ok = await saveInlineScript(true);
        if (!ok) return;
      }
      if (typeof onConfirmRender === 'function') {
        await onConfirmRender();
        return;
      }
      await onStartRun('full');
    };

    const curPreset = (config?.narrationMode || 'insert') === 'full' ? 'full' : (config?.addOriginalDensity || 'auto');


    const next = (page, label) => h('button', {
      type: 'button', className: 'fbtn primary', onClick: () => onGoTab(page)
    }, label);
    const panel = (width, ...children) => h('div', {
      style: { width: '100%', maxWidth: width, minWidth: 0, margin: '0 auto' }
    }, ...children);
    if (props.page === 'basic') {
      const dramaType = String(config.dramaType || 'standard');
      const isRecutDrama = dramaType === 'recut' || dramaType === 'xianxia' || dramaType === 'guihai';
      const DRAMA_TYPE_OPTIONS = [
        ['standard', '二创解说（提炼剧情并配音讲解）'],
        ['recut', '原片精剪（保留原声，多集合一）']
      ];
      const changeDramaType = (value) => {
        onConfig({ dramaType: value });
        if (value === 'recut') onGoTab('pipeline');
        if (projectId) {
          api('/projects/' + encodeURIComponent(projectId) + '/update', {
            method: 'POST',
            body: JSON.stringify({ config: { ...config, dramaType: value } })
          }).catch((err) => { if (fail) fail('保存制作模式失败：' + ((err && err.message) || err)); });
        }
      };
      const recutDramaInfo = h('button', {type:'button',className:'fbtn primary',onClick:()=>onGoTab('pipeline')},'进入原片精剪 →');
      return panel(820,
        h('section', { className: 'a-studio-col', 'aria-label': '解说与制作风格' },
          h('div', { className: 'a-col-head' },
            h('h2', { className: 'a-col-title' }, '解说与制作风格')
          ),
          h('div', { className: 'a-field-row' },
            h('label', { htmlFor: 'a-drama-type' }, '制作模式'),
            h('select', {
              id: 'a-drama-type',
              value: isRecutDrama ? 'recut' : 'standard',
              'aria-label': '制作模式',
              onChange: (e) => changeDramaType(e.target.value)
            }, DRAMA_TYPE_OPTIONS.map(([id, name]) => h('option', { key: id, value: id }, name)))
          ),
          h('div', { className: 'hint', style: { marginTop: -4, marginBottom: 8 } },
            isRecutDrama ? '按集分组精简，保留原画原声。' : '按原流程写稿、配音、穿插原片。'),
          !isRecutDrama ? h(React.Fragment, null,
          h('div', { className: 'a-field-row' },
            h('label', { htmlFor: 'a-writing-style' }, '写作手法'),
            h('select', {
              id: 'a-writing-style',
              value: config.writingStyle || 'drama_viral',
              onChange: (e) => onConfig({ writingStyle: e.target.value, _legacyWritingStyle: '' })
            }, WRITING_STYLES.map(([id, name]) => h('option', { key: id, value: id }, name)))
          ),

          h('div', { className: 'hint', style: { marginTop: -4, marginBottom: 8 } },
            (WRITING_STYLES.find(([id]) => id === config.writingStyle) || WRITING_STYLES[0])[2] || ''),

          h('div', { className: 'a-field-row' },
            h('label', { htmlFor: 'a-copy-style' }, '文案口吻'),
            h('select', {
              id: 'a-copy-style',
              value: config.copyStyle || '简洁直接',
              onChange: (e) => onConfig({ copyStyle: e.target.value, _legacyCopyStyle: '' })
            }, COPY_STYLES.map((s) => h('option', { key: s, value: s }, s)))
          ),
          h('div', { className: 'hint', style: { marginTop: -4, marginBottom: 8 } },
            COPY_STYLE_DESCS[config.copyStyle || '简洁直接'] || ''),

          (config._legacyWritingStyle || config._legacyCopyStyle) ? h('div', { className: 'hint', style: { marginTop: -6, color: 'var(--blue)' } },
            `已兼容旧项目配置：${[
              config._legacyWritingStyle ? `手法「${config._legacyWritingStyle}」→ ${(WRITING_STYLES.find(([id]) => id === config.writingStyle) || WRITING_STYLES[0])[1]}` : '',
              config._legacyCopyStyle ? `口吻「${config._legacyCopyStyle}」→ ${config.copyStyle || '简洁直接'}` : ''
            ].filter(Boolean).join('；')}（历史稿不变）`
          ) : null,

          h('div', { className: 'a-field-row' },
            h('label', { htmlFor: 'a-video-duration' }, '视频时长'),
            h('select', {
              id: 'a-video-duration',
              value: config.videoDuration || 'auto',
              onChange: (e) => onConfig({ videoDuration: e.target.value })
            }, VIDEO_DURATIONS.map(([id, name]) => h('option', { key: id, value: id }, name)))
          ),

          h('div', { className: 'a-field-row' },
            h('label', { htmlFor: 'a-timeline-mode' }, '时间线'),
            h('select', {
              id: 'a-timeline-mode',
              value: config.timelineMode || 'normal',
              onChange: (e) => onConfig({ timelineMode: e.target.value })
            },
              h('option', { value: 'normal' }, '普通'),
              h('option', { value: 'source_locked' }, '固定时长（单素材）'))
          ),
          h('div', { className: 'hint', style: { marginTop: -4, marginBottom: 8 } },
            (config.timelineMode || 'normal') === 'source_locked'
              ? '固定时长：只支持 1 个素材，自动改为全解说并按原片全长出片。'
              : '普通：按原片穿插密度与原片时长自动压缩成片。'),

          h('div', { className: 'a-density-box' },
            h('div', { className: 'a-density-head' },
              h('span', null, '原片穿插密度'),
              h('span', { className: 'a-density-pct' }, `${densityPct}%`)
            ),
            h('input', {
              type: 'range',
              className: 'a-density-slider',
              min: 0,
              max: 70,
              step: 1,
              value: densityPct,
              'aria-label': '原片穿插密度百分比',
              onChange: (e) => handleSliderChange(e.target.value)
            }),
            h('div', { className: 'hint' },
              densityPct === 0
                ? `全解说模式（0% 原声） / 成片约 ${fmtMMSS(estTotalSec)}`
                : `原声目标 ${estOriginalSec} 秒  /  成片 ${fmtMMSS(estTotalSec)}`
            ),
            h('div', { className: 'a-density-chips' },
              [
                ['full', '全解说'],
                ['auto', '自动'],
                ['low', '低 15%'],
                ['middle', '中 28%'],
                ['high', '高 42%']
              ].map(([k, lbl]) => h('button', {
                key: k,
                type: 'button',
                className: `a-chip-btn ${curPreset === k ? 'on' : ''}`,
                onClick: () => setPresetDensity(k)
              }, lbl))
            )
          ),

          h('div', { className: 'a-field-row' },
            h('label', { htmlFor: 'a-opening-mode' }, '片头模式'),
            h('select', {
              id: 'a-opening-mode',
              value: resolveOpeningModeUI(config),
              'aria-label': '片头模式',
              onChange: (e) => {
                const v = e.target.value;
                onConfig({ openingMode: v, hotOpening: v === 'highlight_flashback' });
              }
            }, OPENING_MODE_OPTIONS.map(([id, name]) => h('option', { key: id, value: id }, name)))
          ),
          (() => {
            const info = openingModeHintUI(config);
            return h('div', {
              className: 'hint',
              style: { marginTop: -4, marginBottom: 8, color: info.warn ? '#b45309' : undefined }
            }, info.text);
          })(),

          h('div', { className: 'a-switch-row' },
            h('span', { className: 'a-switch-name' }, '自动角色名称'),
            h('div', { className: 'a-switch-ctrl' },
              h('span', { className: `a-switch-state ${config.autoRoleNames ? 'on' : ''}` }, config.autoRoleNames ? '开' : '关'),
              h(Switch, { on: !!config.autoRoleNames, onChange: (v) => onConfig({ autoRoleNames: !!v }), label: '自动角色名称' })
            )
          ),

          h('div', { className: 'a-switch-row' },
            h('span', { className: 'a-switch-name' }, '关系称谓优先'),
            h('div', { className: 'a-switch-ctrl' },
              h('span', { className: `a-switch-state ${config.preferRelationNames !== false ? 'on' : ''}` }, config.preferRelationNames !== false ? '开' : '关'),
              h(Switch, { on: config.preferRelationNames !== false, onChange: (v) => onConfig({ preferRelationNames: !!v }), label: '关系称谓优先' })
            )
          ),


          h('div', { className: 'a-col-spacer' }),

          h('button', {
            type: 'button',
            className: 'fbtn soft full',
            disabled: !!busy || running,
            onClick: () => {
              if (!materials.length) {
                fail('请先在「1 导入素材」导入原片视频');
                onGoTab('materials');
                return;
              }
              void onStartRun('review');
            }
          }, running ? '正在重新写稿…' : '按当前设置重新写稿'),
          next('pipeline', '下一步：六步流水线 →')
          ) : recutDramaInfo
        )
      );
    }
    if (props.page === 'pipeline') {
      const dramaType = String(config.dramaType || 'standard');
      const isRecutDrama = dramaType === 'recut' || dramaType === 'xianxia' || dramaType === 'guihai';
      if (isRecutDrama && !window.__AIV_RECUT_PAGE__?.RecutPage) return panel(820,'原片精剪模块未加载，请刷新页面');
      if (isRecutDrama && window.__AIV_RECUT_PAGE__ && window.__AIV_RECUT_PAGE__.RecutPage) {
        return panel(1280,
          h('section', { className: 'a-studio-col', 'aria-label': '原片精剪设置' },
            h('div', { className: 'a-col-head' },
              h('h2', { className: 'a-col-title' }, '原片精剪设置'),
              h('span', { className: 'a-saved-tag' }, '保留原画原声')
            ),
            h(window.__AIV_RECUT_PAGE__.RecutPage, {
              React: React,
              api: api,
              notify: notify,
              fail: fail,
              project: project,
              projects: props.projects || [],
              dramaType: dramaType,
              embedded: true,
              page: 'settings',
              onGoTab: onGoTab
            })
          )
        );
      }
      return panel(1280,
        h('section', { className: 'a-studio-col', 'aria-label': '六步流水线' },
          renderSixStepPipeline(),
          next('review', '下一步：审阅稿件 →')
        )
      );
    }
    if ((props.page === 'review' || props.page === 'confirm') && (config.dramaType === 'recut' || config.dramaType === 'xianxia' || config.dramaType === 'guihai')) {
      const recutLabel2 = '原画原声';
      if (window.__AIV_RECUT_PAGE__?.RecutPreview) {
        return panel(1280,
          h('section', { className: 'a-studio-col', 'aria-label': props.page === 'confirm' ? '成片确认' : '原片精剪预览' },
            h(window.__AIV_RECUT_PAGE__.RecutPreview, {
              React: React,
              api: api,
              notify: notify,
              fail: fail,
              project: project,
              projects: props.projects || [],
              dramaType: config.dramaType,
              onGoTab: onGoTab,
              page: props.page === 'confirm' ? 'confirm' : 'preview'
            })
          )
        );
      }
      return panel(820,
        h('section', { className: 'a-studio-col', 'aria-label': '原片精剪提示' },
          h('div', { className: 'a-col-head' },
            h('h2', { className: 'a-col-title' }, props.page === 'review' ? '审阅稿件（原片精剪）' : '确认成片（原片精剪）')
          ),
          h('div', { className: 'pane-card' },
            h('div', { className: 'vs-title' }, recutLabel2 + ' · 原片精剪设置'),
            h('div', { className: 'hint' }, '当前制作模式为「' + recutLabel2 + '（原片精剪）」。原片精剪不写稿、不解说、不配音，不需要常规六步流水线的审稿与解说成片步骤；请在「原片精剪设置」中完成剧情连贯选段、剪点调整、可播放预览、成片导出与确认。'),
            h('div', { style: { display: 'flex', gap: 8, marginTop: 12, flexWrap: 'wrap' } },
              h('button', { type: 'button', className: 'fbtn primary', onClick: () => onGoTab('pipeline') }, '前往原片精剪设置 →'),
              h('button', { type: 'button', className: 'fbtn ghost', onClick: () => onGoTab('basic') }, '返回解说设置修改制作模式')
            )
          )
        )
      );
    }
    if (props.page === 'review') return panel(980,
      h('section', { className: 'a-studio-col', 'aria-label': '审阅稿件' },
        h('div', { className: 'a-col-head' },
          h('h2', { className: 'a-col-title' }, '分句审稿'),
            dirty
              ? h('button', {
                  type: 'button',
                  className: 'mini soft',
                  disabled: savingScript,
                  onClick: () => void saveInlineScript(false)
                }, savingScript ? '保存中…' : '保存修改')
              : h('span', { className: 'a-saved-tag' }, entries.length ? '已保存 √' : '待生成')
          ),

          h(React.Fragment, null,
                entries.length === 0
                  ? h('div', { className: 'strip-empty', style: { margin: 'auto 0' } },
                      h('div', { style: { fontWeight: 700, color: 'var(--text)', marginBottom: 6 } }, '当前项目还没有可审阅的解说稿件'),
                      h('div', { className: 'hint', style: { marginBottom: 12 } }, '请先在「解说设置」确认风格，再到「六步流水线」生成稿件。'),
                      h('div', { style: { display: 'flex', gap: 8, justifyContent: 'center', flexWrap: 'wrap' } },
                        h('button', { type: 'button', className: 'fbtn soft', onClick: () => onGoTab('pipeline') }, '打开六步流水线'),
                        h('button', { type: 'button', className: 'fbtn ghost', onClick: () => onGoTab('materials') }, '去导入素材')
                      )
                    )
                  : h('div', { className: 'a-script-cards' },
                      entries.map((entry, idx) => h('div', {
                        key: idx,
                        className: `a-script-card ${entry.kind === 'original' ? 'original' : ''}`
                      },
                        h('div', { className: 'a-script-meta' },
                          h('span', { className: 'a-script-time' }, fmtMMSS(entry.start)),
                          h('span', null, entry.kind === 'original' ? `原片 · ${entry.duration} 秒` : '解说')
                        ),
                        h('textarea', {
                          className: 'a-script-input',
                          rows: Math.max(1, Math.min(4, Math.ceil((entry.text || '').length / 26))),
                          value: entry.text,
                          'aria-label': `第 ${idx + 1} 段${entry.kind === 'original' ? '原片' : '解说'}文案`,
                          onChange: (e) => {
                            const val = e.target.value;
                            setEntries((prev) => prev.map((it, i) => (i === idx ? { ...it, text: val } : it)));
                            setDirty(true);
                          }
                        })
                      ))
                    ),
                h('div', { className: 'a-col-spacer' }),
                entries.length > 0 &&
                h('button', {
                  type: 'button',
                  className: 'fbtn soft full',
                  disabled: savingScript || !!busy || running,
                  onClick: () => void handleConfirmAndGenerate()
                }, (running || !!busy)
                  ? '正在生成成片…'
                  : '确认稿件并生成成片')
              )

      )
    );
    return null;
  }

  window.__AIV_STUDIO_A__ = { StudioAView };
})();
