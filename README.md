# 课件一键总结本地工作台（Courseware Workbench）

一个零额外 Web 框架依赖、运行在本机的课件处理与复习工作台。把 **PDF、PPTX、Word、Markdown、纯文本或拍屏截图** 拖进去，一次产出完整四件套：

1. **结构化知识大纲与考点**：按章节/页码梳理核心概念、重点标注与易错提醒。
2. **大白话精讲笔记**：补齐课件跳步，给出直觉理解、分步拆解与一句话总结。
3. **复习闪卡与交互自测**：支持空格翻卡、已掌握进度追踪、选择题即时判分与错题重练。
4. **交互思维导图与离线导出**：支持缩放与节点折叠，一键导出 **Markdown 笔记**（含 Mermaid 导图）或**零依赖单文件交互复习 HTML 网页**。

## 环境要求与安装

- Python 3.10+（测试环境 Python 3.13）
- 仅需安装 4 个文档/图片解析库（服务端基于 Python 标准库，无需 FastAPI / Flask / Node 打包）：

```bash
pip install -r requirements.txt
```

## 快速启动

Windows 可直接双击 `启动工作台.bat`，或在终端运行：

```bash
python -m app.server --port 8765 --open
```

随后浏览器访问 `http://127.0.0.1:8765` 即可使用（点「导入示例课件」可零配置体验完整流程）。

## 两种使用方式

- **零 API 模式 / 聊天 AI 联动**：不填任何 API Key 也能立刻拆页解析（含 PDF 缩略图与 PPT 演讲者备注）并产出本地结构化学习包；点击「Antigravity 联动 / 导入」可一键复制投喂指令，将任意大模型产出的 `study_pack.json` 写回或粘贴导入。
- **全自动模型模式**：在「模型与外观设置」填入任意 OpenAI 兼容接口（DeepSeek / Gemini / OpenAI / 本地 Ollama 等），拖入课件即可一键直出全部内容，并支持图片与扫描页多模态识图。密钥仅保存在本机 `data/settings.json`（已加入 `.gitignore`）。

## 运行自动化测试

```bash
python -m unittest discover -s tests -v
```

## License

MIT
