# BubbleTrans v3.4.0

漫画气泡翻译器，基于多模态大模型。识别 + 翻译 + 剧情总结，一次搞定。

A comic speech-bubble translator powered by multimodal LLMs — text recognition, translation, and page summary in one go.

---

## 截图 / Screenshots

![Main UI](file/翻译主界面_v3.3.0.webp)

*翻译主界面：左侧文件列表 · 中间漫画画布 · 右侧「译文 / 对照 / 原文」三态（对照态逐段显示译文 + 灰色原文，便于核对识图顺序）+ 当页AI总结 · Material Design 深色主题*
*Main UI: file list (left) · canvas (center) · three-state panel — translation / paired / original — pairing each translated paragraph with its greyed source text, plus AI page summary (right) · Material Design dark theme*

### 图上译文 / On-page overlay

![On-page overlay](file/图上译文_演示.png)

*图上译文：翻译时由同一多模态模型返回文字位置，中文直接覆盖在漫画气泡上；右侧仍保留对照、剧情总结和翻译备注。工具栏开关只控制显示，关闭不会丢掉位置数据，重新开启无需重新翻译；每次启动默认开启，Settings 可调字号与卡片模式。*
*On-page overlay: the same multimodal model always returns text positions with the translation, so translated cards are drawn directly over the comic. The side panel still keeps paired text, page summary, and notes. The toolbar toggle only controls visibility: hiding the overlay does not discard positions, so re-enabling it never re-translates the page. It starts visible on every launch; adjust font and card settings in Settings.*

### 竖屏阅读模式 / Portrait reading mode

![Portrait reading mode](file/竖屏阅读模式_演示.webp)

*竖屏阅读模式：在竖屏显示器上把窗口最大化后自动进入；顶部栏常驻，画布占满宽度；右下角页码可唤出右侧小浮窗翻页；翻译后左下角可打开仅含「对照」的底部抽屉。横屏窗口保持原三栏布局。*
*Portrait reading mode: Maximize the window on a portrait monitor to enter automatically. The top bar stays visible, the canvas uses the full width, the bottom-right page number opens a compact right-edge page wheel, and after translation the bottom-left button opens a comparison-only bottom sheet. Landscape windows keep the original three-pane layout.*

---

## 功能 / Features

### 翻译

- **全页翻译**：点击按钮，LLM 同时识别图片文字并翻译，右侧显示译文
- **通顺重写（可选，简体中文）**：在 Settings 开启后，第一遍看图识别、定位并得到初译；第二遍按英文原文用更自然的中文重说一遍，中文初译只作多义词和物品名称的核对稿，不照搬句式。固定译名可跨页配置（填写后优先于逐页初译备注）。第一遍段落/位置块数量不一致时自动重试；通顺重写会增加一次纯文本 API 调用，重写失败或段数对不上时自动保留第一遍译文
- **框选翻译**：鼠标拖框选择任意气泡区域单独翻译
- **批量翻译**：按页码范围一次性翻译多页，带进度条与暂停/取消
- **译文 / 对照 / 原文 三态视图**：默认「对照」，按段落逐段配对译文与原文（原文以灰色小字紧随），一眼核对识图顺序；也可一键只看译文或只看原文
- **图上译文（Overlay）**：翻译时始终让同一多模态模型同时返回文字位置并缓存，直接在漫画上覆盖显示译文，不拆成两次请求。字号、最小字号、卡片模式、字号基准可在 Settings 调整；工具栏开关只控制显示，关闭时仍会生成位置（关闭前会确认），之后重新开启可立即显示，无需重新翻译。每次启动默认开启。旧缓存缺少位置时，重新翻译本页即可补全
- **长上下文模式**：Settings 可标记模型支持 1M 上下文，批量翻译会带入更多前页剧情；不改变图片分辨率和 OCR 方式
- **目标语言切换**：支持简体中文、日本語、한국어、English、Français 等

### AI 增强

- **当页剧情总结**：翻译同时生成 2-4 句剧情摘要，理解画面在讲什么
- **翻译备注**：列出专有名词译法、双关语处理、文化梗解释，翻译决策透明

### 体验

- 左右方向键翻页 · 右键拖拽平移 · 滚轮缩放
- **压缩包直读**：直接打开 `.cbz` / `.zip` / `.cbr`，支持压缩包内顶层/多级图片目录；解压一次后自动缓存，重开秒进。遇到不支持的格式或损坏压缩包会明确弹窗并拒绝打开，不会破坏当前阅读
- **竖屏阅读模式**：窗口在竖屏显示器上最大化时自动切换为全宽漫画布局；顶部栏常驻，右下角页码可唤出右侧小浮窗翻页，翻译后左下角可打开仅含「对照」的底部抽屉
- **预翻译**：翻页时后台预取后续页（页数与并发可调），翻到即读
- **翻译缓存**：结果存本地 SQLite，重复打开同一页不再消耗 Token
- **存储与缓存管理**：设置中查看图片缓存 / 翻译记录占用，并一键清理
- 配置档案：多套 API 配置（不同中转站/模型）一键切换
- 兼容任何 OpenAI 兼容中转站（one-api / new-api / OpenRouter 等）

---

### Translation

- **Full-page**: One click, LLM recognizes + translates all text on the page
- **Fluency rewrite (optional, Simplified Chinese)**: When enabled in Settings, the multimodal pass recognizes text and locations as usual, then a second text-only pass rewrites the Chinese from the English source. The first-pass Chinese is supplied only as a word-sense reference, not as prose to polish. A fixed glossary takes priority over per-page notes. The multimodal pass is retried if paragraph/location counts disagree. This adds one text API call; on failure or a paragraph-count mismatch the first-pass translation is kept
- **Area selection**: Drag-select any speech bubble for targeted translation
- **Batch translation**: Translate a page range in one go, with a progress bar plus pause/cancel
- **Three-state view**: translation / paired / original — the paired view places each translated paragraph right above its greyed source text, so reading order can be checked at a glance
- **On-page overlay**: the same multimodal model always returns and caches text positions with the translation in one request, so translated cards are drawn over the comic. Font size, minimum font size, card mode, and font reference are configurable in Settings. The toolbar toggle only controls visibility: hiding still generates positions (with a confirmation prompt), and re-enabling never re-translates the page. It starts visible on every launch. Re-translate a page to backfill an old cache entry that has no positions
- **Long-context mode**: a Settings checkbox marks the model as 1M-context capable, letting batch translation carry more previous-page plot context. It does not change image resolution or OCR behavior
- **Target language**: 简体中文, 日本語, 한국어, English, Français, and more

### AI-Powered

- **Page plot summary**: 2-4 sentence recap of what's happening on the page
- **Translation notes**: Name choices, pun handling, cultural references — transparent decisions

### Quality of Life

- Arrow keys to flip pages · right-drag to pan · scroll to zoom
- **Read archives directly**: Open `.cbz` / `.zip` / `.cbr` — supports images nested in top-level or deeper folders; extracted once, cached, instant on reopen. Unsupported formats or corrupt archives are rejected with a clear popup without disturbing the current reading session
- **Portrait reading mode**: Automatically switches to a full-width canvas when maximized on a portrait monitor. The top bar stays visible, the bottom-right page number opens a compact right-edge page wheel, and translation adds a comparison-only bottom sheet.
- **Prefetch**: Background-translate the next pages on page turn (page count and concurrency configurable)
- **Translation cache**: Results stored in a local SQLite DB — reopening a page costs no tokens
- **Storage management**: Inspect and clear image cache / translation records from Settings
- Multi-profile API management — switch proxies/models with one click
- Works with any OpenAI-compatible API gateway

---

## 快速开始 / Quick Start

1. 安装 **Python 3.10+** / Install Python 3.10+
2. 双击 `run.bat` / Double-click `run.bat`（自动创建虚拟环境、安装依赖、启动程序）
3. Settings → 填入 API Key / Base URL / Model → Test Connection
4. Open Folder → 选择漫画文件夹
5. 选中图片 → 点击「**翻译当前页**」
6. 或左键拖框选择气泡区域翻译
7. 右侧「对照」视图逐段查看译文与原文 + 剧情总结
8. 可选：点击工具栏「图上译文」直接看漫画上的中文覆盖；关闭只隐藏显示，重新开启无需重译；在 Settings → 图上译文 / Overlay 调整字号、卡片模式等

---

## 依赖 / Dependencies

```
PyQt6>=6.4.0
openai>=1.0.0
Pillow>=9.0.0
qt-material>=2.14
```

仅 4 个包。v1.0 时代的 PaddleOCR / paddlepaddle 已完全移除。

Only 4 packages. PaddleOCR / paddlepaddle from v1.0 are completely removed.

---

## 配置 / Configuration

`config.json`（首次运行自动生成）：

```json
{
  "profiles": {
    "默认": {
      "api_key": "sk-xxx",
      "base_url": "https://your-proxy.com",
      "model": "gemini-2.5-flash"
    },
    "opencode": {
      "api_key": "sk-xxx",
      "base_url": "https://opencode.ai/zen/go/v1",
      "model": "mimo-v2.5"
    }
  },
  "active_profile": "opencode",
  "target_lang": "简体中文"
}
```

| 字段 | 说明 |
|------|------|
| `profiles` | 多套 API 配置，Settings 中切换 |
| `active_profile` | 当前激活的配置档案 |
| `target_lang` | 目标翻译语言 |
| `overlay_*` | 图上译文开关、字号、卡片模式等，可在 Settings 中调整 |
| `fluency_rewrite_enabled` | 是否启用通顺重写（仅简体中文；默认关闭，Settings 可开启） |
| `fluency_rewrite_glossary` | 可选的固定译名参考，跨页保持人名、地名、组织名一致 |

`config.json` 包含 API Key，已在 `.gitignore` 中排除。

---

## 安全 / Security

- `config.json` excluded from Git via `.gitignore`
- Only commit `config.example.json` when open-sourcing

---

## 关键词 / Keywords

comic translator · speech bubble · manga · multimodal · LLM · Vision · AI summary · PyQt6 · OpenAI · Gemini · OpenRouter

---

## License

MIT. See [LICENSE](LICENSE).
