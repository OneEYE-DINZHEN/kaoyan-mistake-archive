# 脚本命令约定

维护脚本是 `scripts/mistake_book.py`，只使用 Python 标准库。以下命令中的 `python` 代表当前环境可用的 Python 3.9 及以上解释器。

全局数据库参数放在子命令之前：

```text
python scripts/mistake_book.py --db <数据库路径> <子命令> ...
```

未传 `--db` 时，脚本依次使用：

1. `KAOYAN_MISTAKE_DB` 指定的完整数据库路径。
2. `KAOYAN_MISTAKE_BOOK_DIR` 目录下的 `mistakes.sqlite3`。
3. `$HOME/.codex/data/kaoyan-mistake-archive/mistakes.sqlite3`。

默认 Markdown 与数据库同目录。若设置 `KAOYAN_MISTAKE_EXPORT_DIR`，脚本改为在该目录生成 `错题集.md`，数据库位置不变。手机同步优先只同步这个导出目录，不要让多个设备同时打开或写入 SQLite 数据库。

不要在写入失败时静默改用当前工作区。先运行 `paths` 或 `doctor` 确认实际位置。

## 初始化与诊断

```text
python scripts/mistake_book.py paths
python scripts/mistake_book.py doctor
python scripts/mistake_book.py stats
```

`doctor` 会创建缺失的数据库结构、测试事务写入并报告 JSON 状态，但不会删除记录。

## 写入前查重

```text
python scripts/mistake_book.py find --subject "848理论力学" --query "可识别题面或描述" --source "来源" --problem-number "题号或小问"
```

判断顺序：

1. 返回 `match_type: exact` 时使用该 `record_id`。
2. 返回高相似候选时，结合完整题面、题号、来源、数值、运算符和小问自行判断。
3. 只是同一知识点、同一模型或相似题型时必须新建。
4. 无法排除重复时不要覆盖候选；新建时写入 `possible_duplicate_of`，以后可人工核对。

## 新错题或再次出错

先创建临时 UTF-8 JSON 文件，再执行：

```text
python scripts/mistake_book.py upsert --input <载荷.json>
```

完整载荷：

```json
{
  "subject": "848理论力学",
  "recognizable_description": "点的速度合成中沿指定方向建立投影方程",
  "source": "未提供",
  "problem_number": "未提供",
  "problem_text": "题面文字；公式改为独立展示块",
  "knowledge_points": ["点的合成运动", "速度投影"],
  "user_original_thought": "先把相对速度的分量移项，再判断方向。",
  "user_original_answer": "用户原式；公式改为独立展示块",
  "error_types": ["方向/符号错误", "思路错误"],
  "error_analysis": "先凑方程外形，未依据箭头方向确定各投影的正负。",
  "correct_approach": "先选正方向，分别投影三个速度，再按代数规则移项。",
  "key_formulas_methods": "速度合成关系和该方向的投影式；公式使用独立展示块。",
  "pitfall_reminder": "先判投影正负，再移项；不能先凑等式外形。",
  "context": "提问",
  "attempt_key": "当前任务:当前消息:第1题",
  "dedupe_key": "可选的稳定来源|版本|题号|小问",
  "record_id": "可选；确认同题时填既有 KMA 编号",
  "force_create": false,
  "possible_duplicate_of": "可选；有歧义而保留新记录时填候选 KMA 编号"
}
```

必填内容不能用推测补齐。用户没有给出原思路或原答案时写“未提供”。`knowledge_points` 和 `error_types` 至少各有一项；无法进一步细分时使用准确的上位描述，不要虚构。

同一失败尝试的连续解释复用相同 `attempt_key`，脚本只更新内容，不增加错误次数。后来的独立重做或复习使用新的 `attempt_key`。如果 `upsert` 返回 `status: possible_duplicate`，根据证据重新提交：确认同题则补 `record_id`；确认不同题则设 `force_create: true`，必要时补 `possible_duplicate_of`。

## 记录复习结果

已存在错题的复习结果使用：

```text
python scripts/mistake_book.py review --input <复习结果.json>
```

载荷：

```json
{
  "record_id": "KMA-000012",
  "result": "正确且能解释",
  "user_thought": "本次独立回忆的思路；未提供则如实写未提供",
  "user_answer": "本次答案；公式使用独立展示块",
  "notes": "能说明每个投影符号的来源。",
  "attempt_key": "当前任务:当前消息:KMA-000012",
  "reviewed_at": "可选 ISO 8601 时间"
}
```

`result` 使用下列值之一：

- `正确且能解释`：强掌握证据，进入“已掌握但需间隔复习”。
- `正确`：增加连续正确次数；连续两次后进入“已掌握但需间隔复习”。
- `正确但猜测`：不作为稳定掌握，短间隔再复习。
- `部分正确`：算作本次仍有错误，增加错误次数并重置间隔。
- `错误`：增加错误次数并重置间隔。
- `跳过`：不增加错误次数，短期再次安排。

脚本也接受相应英文别名，但记录和导出统一使用中文值。

## 抽取复习题

默认只返回已到期项目：

```text
python scripts/mistake_book.py queue --limit 5
python scripts/mistake_book.py queue --subject "数学一" --limit 5
```

没有到期题而用户仍要立即复习时：

```text
python scripts/mistake_book.py queue --subject "数学一" --limit 5 --allow-early
```

响应中的 `early_review: true` 必须在对用户的表述中说明是提前复习。

## 查看、导出与更正

```text
python scripts/mistake_book.py show --record-id KMA-000012
python scripts/mistake_book.py list --subject "数学一" --limit 20
python scripts/mistake_book.py export --output <错题集.md>
```

更正元数据而不新增一次错误：

```text
python scripts/mistake_book.py edit --input <更正.json>
```

`edit` 载荷必须包含 `record_id`，其余只写要改的字段。允许改科目、题目描述、来源、题号、题面、知识点、最新原思路/答案、错误类型、错因、正确思路、关键公式/方法、易错提醒和可能重复关联。

用户明确要求撤销某次归档时使用审计式撤销，历史不会被物理删除：

```text
python scripts/mistake_book.py undo --record-id KMA-000012 --attempt-key <可选> --reason "用户要求撤销"
```

省略 `attempt_key` 时撤销该记录最后一个有效尝试。若没有有效尝试，记录自动转入归档。也可显式软归档或恢复：

```text
python scripts/mistake_book.py archive --record-id KMA-000012
python scripts/mistake_book.py restore --record-id KMA-000012
```

所有变更成功后都会自动重建默认 `错题集.md`。

## 移动端排版校验

写入前可单独检查载荷：

```text
python scripts/mistake_book.py lint --input <载荷.json>
```

`upsert`、`review` 和 `edit` 会自动执行相同校验。数学环境中出现中文、使用 `$...$` 或 `\(...\)` 行内数学、或把展示公式的分隔符和正文写在同一行，都会返回错误。中文说明放在普通段落，公式写成：

```text
中文说明。

\[
v_a=v_e+v_r
\]

下一句中文说明。
```

对话回答和导出的错题集使用单列结构，不使用 Markdown 表格。长推导拆成多个展示公式块；来源、状态和复习信息逐行展示。

## 退出状态与返回值

脚本输出 UTF-8 JSON，调用方必须读取 `status`：

- 退出码 `0`：成功。
- 退出码 `2`：参数或载荷不合法，包括手机移动端数学排版错误。
- 退出码 `3`：发现可能重复项，尚未写入；必须作出同题或新题判断后重试。
- 其他非零：数据库或文件错误。不得向用户声称已更新。
