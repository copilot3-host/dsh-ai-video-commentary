// dsh-ai-video-commentary — browser half.
//
// Registers one workbench entry. The panel itself is an iframe pointing at the
// SPA served by this package's Host half at /api/ai-video/app/. Keeping the SPA
// out of the client bundle means the panel can be rebuilt (React/Vite/esbuild)
// without touching the DSH client module contract below.
//
// Bundle artifact contract (same as the shipped plugins): the shell materializes
// this file as a closure factory, so `require` is supplied by the shell's module
// table; `react` is a baseline module every dynamic client bundle may request.
window.__ModuleLoader__.load({
  id: 'dsh-ai-video-commentary',
  factory: (require) => {
    const module = { exports: {} }
    const React = require('react')
    const h = React.createElement

    const API = '/api/ai-video'

    function Panel() {
      return h(
        'div',
        { style: { display: 'flex', flexDirection: 'column', height: '100%', width: '100%', minHeight: 0 } },
        h('iframe', {
          title: 'AI 智能视频解说',
          src: API + '/app/',
          style: { flex: '1 1 auto', width: '100%', minHeight: 0, border: '0', background: '#131417' }
        })
      )
    }

    const inject = ['desktopWorkbenches']

    function registerWorkbench(ctx) {
      try {
        ctx.desktopWorkbenches.register(
          {
            title: 'AI 智能视频解说',
            icon: '🎬',
            panelTitle: 'AI 智能视频解说',
            repository: 'https://github.com/copilot3-host/dsh-ai-video-commentary',
            description: '素材转写 → AI 解说文案 → 配音/字幕/BGM → 自动匹配 → 成片。本机处理视频，使用自己的模型接口或本机 CLI。',
            author: 'local',
            embedded: true,
            initialization: 'empty',
            layout: { businessSide: 'left', businessWidth: 0.68 }
          },
          Panel
        )
      } catch (error) {
        // A workbench registration failure must degrade the feature, not fail the
        // whole client bundle (a thrown error here previously sent DSH into safe
        // mode). The Host half keeps working, so the SPA stays reachable at
        // /api/ai-video/app/.
        console.error('[dsh-ai-video-commentary] workbench registration failed:', error)
      }
    }

    function apply(ctx) {
      ctx.effect(() => registerWorkbench(ctx), 'ai-video-commentary: workbench panel')
    }

    module.exports = { inject, apply }
    return module.exports
  }
})
