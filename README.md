[README.md](https://github.com/user-attachments/files/30814204/README.md)
# 轻小说 Codex Skills

两个配合 Codex 处理日文轻小说的技能：

1. **narou-downloader** —— 从日本「成为小说家吧 / 小説家になろう」（syosetu.com）抓取小说原文，按章节输出 TXT 文件。
2. **novel-hanhua** —— 把日文轻小说逐章汉化为简体中文 TXT，自动维护术语表并合并全本。

两者可以配合使用：先用 narou-downloader 下载原文，再用 novel-hanhua 汉化。

## 目录结构

```text
.
├── narou-downloader/        # 小说下载技能
│   ├── SKILL.md             # 技能说明（Codex 据此识别）
│   ├── agents/openai.yaml   # Codex 界面显示配置
│   └── scripts/
│       └── narou_download.py
└── novel-hanhua/            # 小说汉化技能
    ├── SKILL.md
    ├── agents/openai.yaml
    └── scripts/
        └── hanhua_check.py
```

## 安装方法

### 方法一：复制到 Codex skills 目录（推荐）

1. 点击本仓库右上角绿色 **Code** 按钮 → **Download ZIP**，解压。
2. 把 `narou-downloader` 和 `novel-hanhua` 两个文件夹复制到 Codex 的技能目录：
   - macOS / Linux：`~/.codex/skills/`
   - Windows：`%USERPROFILE%\.codex\skills\`
3. 重新打开 Codex，即可在对话中使用。

### 方法二：让 Codex 帮你安装

在 Codex 里直接说「用 skill-installer 从本仓库安装这两个技能」，Codex 会读取本仓库并完成安装。

## 使用方法

安装后，在 Codex 对话中直接说：

> 用 $narou-downloader 下载《作品名》的全文，按章节输出 TXT。
>
> 用 $novel-hanhua 把《作品名》汉化为简体中文。

### narou-downloader：下载小说原文

- 支持输入**书名**（自动搜索）、**ncode**（如 `n9669bk`）或**正文页 URL**。
- 输出到 `章节/` 目录（每话一个 TXT），并合并成 `原文/全本_<小说名>.txt`。
- 会员限定 / R18 内容：提供登录 Cookie 可抓取完整内容；不提供则加 `--free-only` 只抓免费公开章节。
- 遵守网站抓取规则：串行请求、间隔 ≥1.5 秒、正常浏览器 UA、失败自动退避重试。

### novel-hanhua：汉化小说

- 在小说文件夹内新建「汉化」目录，按章节输出简体中文译文，支持断点续翻。
- 自动维护 `汉化/术语表.md`（人名 / 地名 / 专有名词），全书译名保持一致。
- 译文与原文段落一一对应，不丢段、不合并、不修改原文文件。
- 每章用 `scripts/hanhua_check.py` 校验漏章和段落差异，最后合并成 `汉化/全本_<小说名>.txt`。

## 注意事项

- 汉化时只参考已有汉化版的**译名**，不复制其译文正文。
- 下载与汉化的内容请仅用于个人学习交流，尊重原作者版权。
- 不要用本工具绕过网站的限制或验证；遇到解析失败请以报错为准，不要编造内容。
