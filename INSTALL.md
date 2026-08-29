# 安装与使用

## 安装

按照当前 OpenAI 官方说明，个人 Skill 放在 `$HOME/.agents/skills`。把整个 `kaoyan-mistake-archive` 文件夹复制进去。安装完成后的入口应当是：

```text
$HOME/.agents/skills/kaoyan-mistake-archive/SKILL.md
```

不要形成 `kaoyan-mistake-archive/kaoyan-mistake-archive/SKILL.md` 这样的双层目录。

Windows PowerShell 示例（在本文件夹的上一级执行）：

```powershell
$skillsRoot = Join-Path $HOME '.agents\skills'
New-Item -ItemType Directory -Force -Path $skillsRoot | Out-Null
Copy-Item -Recurse -Force -LiteralPath '.\kaoyan-mistake-archive' -Destination $skillsRoot
Test-Path (Join-Path $skillsRoot 'kaoyan-mistake-archive\SKILL.md')
```

macOS 或 Linux 示例：

```bash
mkdir -p "$HOME/.agents/skills"
cp -R ./kaoyan-mistake-archive "$HOME/.agents/skills/"
test -f "$HOME/.agents/skills/kaoyan-mistake-archive/SKILL.md"
```

Codex 通常会自动发现新增 Skill；如果没有出现，重启 Codex。当前安装位置与发现规则见 [OpenAI 官方 Build skills 文档](https://learn.chatgpt.com/docs/build-skills)。

Skill 的维护脚本只依赖 Python 3.9 及以上版本的标准库。Codex 环境会在需要归档时调用它；一般不需要用户手动运行。

## 第一次使用

在 Codex 中可以先显式调用一次：

```text
$kaoyan-mistake-archive 我这道数学一算错了，请帮我找错并讲解。
```

Skill 允许隐式调用。此后在数学一、英语二、848理论力学或政治的做题、批改、复习和提问中，只要有可靠证据表明用户出错，就会在解答的同时更新错题集。无需再说“加入错题集”。

## 常用说法

- “批改这道题，我选了 C。”
- “这道 848 我写出的投影式为什么符号相反？”
- “抽 5 道我最近最薄弱的数学一错题。”
- “复习刚才那道题，我这次能独立做出来。”
- “这题别记。”
- “撤销上一条错题记录。”
- “把 KMA-000012 的题号改为第 3 章第 8 题。”
- “导出我的错题集。”

## 数据位置

实时数据不放在 Skill 安装目录，更新或重装 Skill 不会覆盖它。默认位置为：

```text
$HOME/.codex/data/kaoyan-mistake-archive/
```

目录内主要有：

- `mistakes.sqlite3`：结构化数据库与完整尝试历史。
- `错题集.md`：每次变更后自动生成的可读版本。

如需把数据库放到其他位置，设置环境变量 `KAOYAN_MISTAKE_BOOK_DIR`，其值应是专门用于本错题集的目录。也可在脚本命令中使用 `--db` 指定数据库文件。若当前沙箱不允许首次写入全局数据目录，应批准该确切目录的写入，或显式配置一个可写目录；Skill 不会悄悄退回到随机工作区而产生多份错题集。

## 手机移动端说明

本 Skill 的四科回答和 `错题集.md` 均采用手机窄屏友好的单列排版：结论与错因前置、短段落、逐行元数据，不使用需要横向滚动的表格或多栏布局。数学一和 848 理论力学的公式独立使用展示型 LaTeX；中文在普通正文中；长推导拆成多个公式块。内容可复制或同步到 Android、iPhone 等移动设备阅读。

需要同步时，建议让数据库继续保存在本地，只把 Markdown 导出目录放进同步盘：将 `KAOYAN_MISTAKE_EXPORT_DIR` 设置为该目录即可。不要让多个设备同时打开或写入同步中的 SQLite 数据库。

根据当前 OpenAI 官方文档，独立 Skill 运行在 ChatGPT 桌面应用、Codex CLI 和 IDE 扩展中；移动端要直接运行同一工作流，需要把 Skill 进一步封装为插件。这个安装包保证手机查看内容的兼容性，不宣称能在手机本地运行维护脚本。

## 自检

若归档没有成功，可在安装目录运行：

```text
python scripts/mistake_book.py doctor
```

命令会显示实际数据路径、数据库版本和写入状态，不会删除现有记录。若 Python 命令名不同，可使用环境中的 Python 3 可执行文件。

## 备份与迁移

退出正在写入错题集的任务后，备份整个数据目录即可。迁移时先安装 Skill，再把原数据目录复制到新设备的对应位置，或让 `KAOYAN_MISTAKE_BOOK_DIR` 指向迁移后的目录。
