# 档案层设计（Archive）

> 注：本文记录现有 Archive 设计意图；当前多份真相/双写问题与统一学习者模型目标见 [BACKEND.md](BACKEND.md) 第 2、4、7 节。

> 这份文档解决一个问题：ClassMate 怎么从"每次重新认识你"变成"越用越像你的笔记"。
>
> 读者：接手开发的自己。看完能直接照表建库，不需要再问当初为什么这么切。

---

## 1. 为什么不是"加个记忆模块"

现在的状态是：一次 run 结束，除了 `learner.json` 里的几个字段，什么都没留下。上周看的课、当时卡在哪、后来怎么解决的，全部丢失。

加一个"记忆模块"通常会长成两种坏东西：

- **把所有历史塞进 prompt**：上下文爆掉，模型抓不住重点，越用越慢越贵。
- **存一堆没人读的日志**：能写不能查，等于没存。

真正的做法是**分层**，也就是把"什么该留在本地、什么该进模型"分开：

| 层 | 放什么 | 特征 |
|---|---|---|
| 事实层 | 看过哪些课、每节讲了什么、你在哪节点了没懂、提交过什么代码、报了什么错、你对哪段笔记说了什么 | 本地、永久、可查、只追加 |
| 切片层 | 这次这一节需要的那一小片：相关概念、相关坑、风格规则、最近反馈 | 每次现算，几十条以内 |
| 模型层 | 无状态，只吃切片 | 不背历史 |

Super Agent 讲"按需读上下文"，规模缩小到一个人的学习记录，就是这三层。

**判断标准很简单**：如果换个模型、清空 session，笔记质量会明显下降，说明状态存在模型里，存错了地方；如果换个模型质量不变，说明状态在档案里，存对了。

---

## 2. 核心不是"记住学过什么"，是"记住你想要什么样的笔记"

这是这一版跟普通学习记录工具最大的分歧。

`learner.json` 记的是**知识状态**：学过什么概念、踩过什么坑。但你说的那句话更重要——**同样的内容，别人给的笔记你接受率不高，自己风格的高**。

所以档案层要存两样东西，第二样才是重点：

1. **进度事实**：学到哪、哪儿不懂、哪儿踩过坑
2. **口味事实**：哪段写得不好、为什么不好、你想要什么样

第 2 类如果只存成聊天记录，就废了。它必须被**归纳成可执行的规则**，并且在下次生成时真的注入。

---

## 3. 表设计

SQLite 单文件，路径 `data/classmate.db`。WAL 模式，读写不打架。

```sql
PRAGMA journal_mode = WAL;

-- 课程
CREATE TABLE IF NOT EXISTS videos (
  video_id      TEXT PRIMARY KEY,          -- bvid 或本地文件 sha1
  title         TEXT NOT NULL DEFAULT '',
  course        TEXT NOT NULL DEFAULT '',  -- "Go 并发"
  episode       INTEGER,                   -- 第几集
  duration      REAL NOT NULL DEFAULT 0,
  source        TEXT NOT NULL DEFAULT '',  -- url 或本地路径
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL
);

-- 节（一次 run 的产物，用于把反馈定位到具体位置）
CREATE TABLE IF NOT EXISTS sections (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id    TEXT NOT NULL,
  section_key TEXT NOT NULL,               -- 视频内 id，如 "06_2"
  title       TEXT NOT NULL DEFAULT '',
  start       REAL NOT NULL DEFAULT 0,
  end         REAL NOT NULL DEFAULT 0,
  UNIQUE(video_id, section_key)
);

-- 概念
CREATE TABLE IF NOT EXISTS concepts (
  name       TEXT PRIMARY KEY,
  status     TEXT NOT NULL DEFAULT 'learning',  -- learning | learned | confused
  strength   REAL NOT NULL DEFAULT 0.5,         -- 0-1，复习调度用
  seen_count INTEGER NOT NULL DEFAULT 1,
  first_at   TEXT NOT NULL,
  last_at    TEXT NOT NULL
);

-- 坑
CREATE TABLE IF NOT EXISTS pitfalls (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  error      TEXT NOT NULL,                -- 报错原文
  cause      TEXT NOT NULL DEFAULT '',
  concept    TEXT NOT NULL DEFAULT '',
  hit_count  INTEGER NOT NULL DEFAULT 1,
  first_at   TEXT NOT NULL,
  last_at    TEXT NOT NULL,
  UNIQUE(error, concept)
);

-- 作业提交（闭环的事实来源）
CREATE TABLE IF NOT EXISTS submissions (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  section_id INTEGER,
  language   TEXT NOT NULL DEFAULT '',
  code       TEXT NOT NULL DEFAULT '',
  passed     INTEGER NOT NULL DEFAULT 0,
  stderr     TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

-- 反馈：用户对笔记说的每一句"这里不好"
CREATE TABLE IF NOT EXISTS feedback (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id      TEXT NOT NULL DEFAULT '',
  target      TEXT NOT NULL DEFAULT 'note',   -- note | section | image | answer
  section_key TEXT NOT NULL DEFAULT '',
  quote       TEXT NOT NULL DEFAULT '',       -- 用户圈选的原文，空表示针对整篇
  comment     TEXT NOT NULL DEFAULT '',       -- 用户原话
  sentiment   TEXT NOT NULL DEFAULT 'neutral',-- like | dislike | neutral
  dimension   TEXT NOT NULL DEFAULT 'other',  -- 见 §4
  created_at  TEXT NOT NULL
);

-- 风格规则：从反馈归纳出来、下次生成要用的东西
CREATE TABLE IF NOT EXISTS style_rules (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  rule           TEXT NOT NULL,               -- 一句可执行指令
  dimension      TEXT NOT NULL DEFAULT 'other',
  scope          TEXT NOT NULL DEFAULT 'global', -- global | course:<name>
  strength       REAL NOT NULL DEFAULT 0.5,   -- 0-1，决定排序和是否注入
  evidence_count INTEGER NOT NULL DEFAULT 1,
  evidence_ids   TEXT NOT NULL DEFAULT '[]',  -- 支撑它的 feedback.id
  status         TEXT NOT NULL DEFAULT 'active', -- active | retired
  created_at     TEXT NOT NULL,
  updated_at     TEXT NOT NULL
);

-- 原始事件流：只追加，上面所有表都是它的投影
CREATE TABLE IF NOT EXISTS events (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT NOT NULL,                -- run_finished | feedback | submission | concept | rule
  ref_type   TEXT NOT NULL DEFAULT '',
  ref_id     TEXT NOT NULL DEFAULT '',
  payload    TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_feedback_dim   ON feedback(dimension, created_at);
CREATE INDEX IF NOT EXISTS idx_feedback_run   ON feedback(run_id);
CREATE INDEX IF NOT EXISTS idx_rules_active   ON style_rules(status, strength DESC);
CREATE INDEX IF NOT EXISTS idx_events_kind    ON events(kind, created_at);
CREATE INDEX IF NOT EXISTS idx_concepts_state ON concepts(status);
```

**为什么保留 `events`**：规则会归纳错，也会过时。原始反馈如果被覆盖，就再也算不回来了。事件只追加，规则随时可以重算——这是唯一能纠正"AI 理解错了你"的机制。

---

## 4. 反馈的七个维度

维度不是分类癖，它决定这条反馈变成什么规则、往哪儿注入。

| dimension | 用户会怎么说 | 变成什么规则 |
|---|---|---|
| `layout` | "太密了""别一大段""代码块和文字混在一起" | 结构指令：分段、列表、每段上限 |
| `tone` | "太书面了""别用那种腔调""像人说话" | 语气指令：口语化程度、禁用词 |
| `depth` | "讲太浅""这一步跳过了""为什么这么写没说" | 深度指令：是否展开推导、是否补背景 |
| `focus` | "重点不对""我想要的是怎么用，不是原理" | 侧重指令：原理 vs 操作的比例 |
| `length` | "太长了""三句话能说完的写了三屏" | 篇幅指令：目标字数、每节上限 |
| `image` | "这张图没用""图应该放代码旁边" | 配图指令：筛图标准、位置 |
| `pace` | "太快了""这里应该停一下" | 节奏指令：例子数量、是否加练习 |

**理论派 / 实操派**不是单独一个维度，它是 `focus` + `depth` 的组合偏好。用户说"我只想知道怎么跑起来"，就是 focus→操作、depth→浅；说"我想知道为什么这么设计"，反过来。硬造一个"学习风格"字段反而不准。

---

## 5. 从一句抱怨到一条规则

三步，缺一不可：

**第一步：捕获。** 用户在笔记上圈一段，说"这段太啰嗦"。存 `feedback`：`quote` 是原文，`comment` 是原话，`dimension` 先猜一个（猜错也没关系，后面归并时会修正）。

**第二步：归纳。** 攒够 3 条同维度反馈后，让模型归并成一条规则：

```
输入：3 条 feedback（原文 + 用户原话 + 维度）
输出：{"rule": "结论先行，每段不超过三句，不要铺垫背景", "dimension": "layout", "evidence_ids": [12, 15, 19]}
```

规则必须满足三个条件才允许入库：

- **可执行**：是祈使句，不是形容词。"要简洁"不行，"每段不超过三句"行。
- **有出处**：`evidence_ids` 不能空，界面上要能点开看"我是根据你哪几句话总结的"。
- **可撤销**：用户能一眼看到所有规则，逐条关掉。

**第三步：应用。** 生成时按 `strength DESC` 取 top 6，拼进 Teacher 的 prompt。不是全塞——规则超过 10 条，模型会开始互相打架。

---

## 6. 生成时到底读什么

`context_for_section(video_id, section_key, concepts)` 返回四块，加起来控制在 1500 token 以内：

| 块 | 查询 | 用途 |
|---|---|---|
| 相关概念 | 本节概念 + 前置概念，按 `last_at` 倒序 | "和变量一样，先造盒子" 这类类比 |
| 相关坑 | `pitfalls` 里 concept 命中或 error 相似 | "你昨天踩过这个" |
| 风格规则 | `status='active'`，`strength DESC`，全局 + 本课程，取 6 | 排版、语气、侧重 |
| 最近反馈 | 最近 5 条 dislike | 防止这次又犯同样的错 |

**注意"最近反馈"和"规则"是两回事**：规则是已经沉淀的长期偏好，最近反馈是还没归纳完的即时信号。两者都要，否则刚被骂过的点下次还会犯。

---

## 7. 三个必须防的坑

**规则膨胀。** 用久了会攒出几十条规则，prompt 塞不下。对策：同维度超过 4 条时强制合并；连续 3 次生成没被违反的规则，`strength` 每次衰减 0.1；低于 0.3 自动 `retired`。

**一次不满就改全局。** 你某天心情不好说"这排版真难看"，不该变成永久规则。对策：`evidence_count >= 2` 才能 `status='active'`，单条先进 `pending`（表里用 `status='pending'` 表示，`active` 才注入）。

**用户改口。** 上周说"要详细"，这周说"太长了"。对策：新规则入库时，把同维度 `active` 的旧规则降权，而不是两条并存——并存会让模型精神分裂。

---

## 8. 分阶段落地

比赛前只有五周，不能一次做完。

**阶段一（这周）**：建表 + 捕获反馈 + 手动确认规则。
用户点"这段不好" → 选维度 → 写一句想要什么 → 生成一条 `pending` 规则 → 用户点"对，就这样"才变 `active`。
不自动归纳。人工确认一次，比自动归纳错十次强，而且用户会有"它真的在学我"的实感。

**阶段二（12 月中）**：自动归纳 + 强度衰减 + 规则合并。
攒够证据自动生成候选规则，用户只需点确认或忽略。

**阶段三（12 月底）**：复习调度。
`concepts.strength` + `last_at` 决定"今天该复习哪三个概念"，接到首页。

**阶段四（比赛后）**：把 `learner.json` 改成从档案层投影出来的视图，消掉两套状态并存的问题。

---

## 9. 一个必须写进简历的判断

这套东西的价值不在"我做了记忆功能"，在**"我把'懂你'从一个形容词变成了可查询、可解释、可撤销的数据结构"**。

面试被问"你怎么保证它真的懂我"，答案不是"我用了向量数据库"，是：

> 每一条风格规则都能点开看它来自哪几句反馈，用户随时能关掉。它不是一个黑箱在猜我，是一份我能读、能改的自我说明书。


---

## 10. 落地记录（2026-12-03，v0.1.3）

设计写完就落，不留纸面。

**已实现**
- `classmate/archive.py`：SQLite，八张表 + 索引，WAL。所有公开方法吞异常，`available()` 供探测；库坏了最多"没有记忆"，不会让一节课跑不出来。
- 反馈 → 规则两步走，中间必须有人点一下：
  - 写完抱怨就进 `feedback`，下一节生成立刻读到（不必等确认，这是"听得懂改动"的最低成本实现）；
  - 勾"定成长期规则"才写 `style_rules(active)`，侧栏可以随时撤。
  - 规则文本存用户原话，不经模型改写。理由：模型一挂就改写不了；模型没挂也可能改写偏。原话是唯一不会撒谎的版本。
- 注入点：`orchestrator._style_context()` → `teacher_user_prompt(style_context=...)`，长版与紧凑版都通。
- 空档案返回空字符串，prompt 与没有档案时逐字节相同（有测试守着）。这条比看起来重要：占位提示语混进 prompt 会让模型开始"表演有记忆"。

**验证**（`tests/test_style_loop.py` 5 项 + `tests/test_archive.py` 16 项）

一句话从用户键盘走到 prompt，全程可追：

```
最近的修改意见（这次别再犯）：「整篇」→ 别先讲概念，先给一段能跑的例子，再回头解释为什么。
```

确认成规则后变成：

```
这个学生要的笔记风格（来自他自己的反馈，必须遵守）：
  1. 别先讲概念，先给一段能跑的例子，再回头解释为什么。
```

跑 `.\\.venv\\Scripts\\python.exe scripts\\demo_style_loop.py` 可复现，用临时库，不碰真实档案。

**还没做**
- 自动归纳（阶段二）：现在靠人确认。宁可少，不愿猜错。
- 概念自动回写：只在你点"懂了/没懂"时写，不从标题里瞎猜。
- `learner.json` 与档案并存的两套状态（阶段四）。
- 真实模型下的效果：豆包模型仍未开通，所有断言都来自本地测试与演示脚本，**没有一次真跑通的教学验证**。这是当前最大的空洞，不能当成已完成。
