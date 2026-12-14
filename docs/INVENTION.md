# ClassMate 的研究与发明记录 v0.1

## 0. 先说清楚边界

这不是“世界上第一个视频笔记工具”。用户提供的方案里已经列了 Suitang、ViNote、VideoToNo、MoonDigest、BiliSummary、Bilibili Copilot、claude-real-video、video-context、cue-kit、notepipe 等同类项目。ClassMate 研究的是其中一个很具体、可验证的缺口：

> **抽出来的截图，能不能在进入笔记之前被审核；审不过时，能不能在附近重新抽，而不是直接丢？**

因此下面的“发明点”只主张机制和可复现实验，不主张“多智能体自主协作”这类大词。

## 1. 现有流水线的通病

```text
字幕 → 抽帧 → 大模型 → 笔记
```

三个问题在原始方案里已经写清楚：

1. 配图是垃圾：人脸、转场、重复 PPT、暂停画面都会进入笔记。
2. 内容是通用摘要：模型不知道学习者学过什么、踩过什么坑。
3. 只能看，不能学：缺少固定教学骨架、报错原文核对和练习题。

## 2. ClassMate 的三个可实现机制

### 2.1 截图审核-重抽循环（核心）

不是“让模型选一张缩略图”，而是让每张候选帧进入状态机：

```text
keep  → 进入 approved_frames
drop  → 进入 dropped，记录证据
retry → 在 t±3s 内重抽最多 5 帧
        → 取最清晰的一帧
        → 再审核
        → 每帧最多 2 次，全局 retry 轮次预算 ≤ 候选帧 20%
```

可验证点：

- `curation.json` 记录每帧的 `review_mode`、`attempts`、`reason`。
- `report.json` 计算 `retry_success_rate`。
- 预算耗尽必须写“retry 轮次预算耗尽”，不能静默丢掉。
- 没有视觉模型时，明确标记 `local_cv`，不冒充 VLM。

这一点在现有同类工具中通常缺失：它们要么完全不做帧审核，要么只做缩略图选择，不做 retry。

### 2.2 审图证据分级（为了不撒谎）

同一个 `Curator` 接口有三种真实实现：

1. **VLM**：真正看图（需要配置 image_url 兼容模型）。
2. **OCR-LLM**：文本模型看 OCR 文本 + 版面指标，不能看图。
3. **Local CV**：OpenCV 特征 + RapidOCR 置信度 + 人脸检测。

每个 decision 带 `review_mode`，报告按模式分组。这样用户能知道“这张图是视觉模型判的，还是 OCR/规则判的”。

这是对“模型能力边界”的工程化处理，不是把规则结果伪装成视觉理解。

### 2.3 学习者画像驱动 + 可审计质检

`learner.json` 不是 prompt 里写死的示例，而是：

- Go 服务真实读写；
- UI 点击“懂了/没懂”真实更新；
- Teacher prompt 真实注入 `known_languages`、`learned_concepts`、`pitfalls_hit`、`style`；
- Critic 检查笔记是否真正引用了画像；
- 对话结束后由模型提取 `confused_concepts` / `new_pitfalls`，提取失败会显示失败，不静默编造。

## 3. 可证伪的假设

| 编号 | 假设 | 怎么验证 | 当前状态 |
|---|---|---|---|
| H1 | 审核-重抽比随机抽帧提高配图有用率 | 同一 3 个视频，人工看 keep 帧；对比随机 baseline | 未测，需真实视频 |
| H2 | 预筛能显著减少 VLM 调用 | 记录 candidate/kept/审核调用数 | 代码已埋点，未跑真实视频 |
| H3 | 画像注入能提高“写给我”的句子比例 | 人工统计有画像引用的节数 / 总节数 | 未测 |
| H4 | 自动质检能拦住编造报错 | 构造故意编造报错的草稿，Critic 应判 false | 单测已覆盖基本路径 |
| H5 | 本地 OCR/CV 能在无 VLM 时提供可用降级 | 人工看 local_cv keep 帧有用率 | 未测，不能写成 VLM 效果 |

## 4. 当前实现与原始方案的差异

原始方案第 1 周建议故意做一个“很烂的基线”。这个仓库直接做了更完整的 v0.1，原因：

- 用户要求“不要没做好就端上来”；
- 基线数字仍然没有测，所以报告把人工指标留空；
- 没有把合成 fixture 的通过率冒充真实视频质量。

新增/强化：

- `review_mode` 证据分级；
- OCR-LLM 回退，适配当前没有 VLM 的环境；
- `approved_frames.json` 带 SHA256；
- `run.json` 记录失败状态；
- 首节生成失败直接停止，不输出看似完整的残缺笔记；
- UI 显示被丢弃帧和审图理由；
- Go 服务原子写入 + 测试；
- `doctor`、`verify`、`live_smoke` 三个验证入口。

## 5. 下一步实验

1. 固定 3 个真实视频：代码多、讲得多、无字幕各一个。
2. 先跑随机抽帧 baseline，人工数配图有用率。
3. 再跑当前流水线，人工数 keep 帧有用率和误杀率。
4. 记录 VLM 调用次数、retry 次数、处理时长。
5. 接一个真正的 VLM 后重复实验，比较 `vlm` 与 `local_cv`。
6. 只有数字出来，才写简历。

## 6. 参考

- 用户提供的 `docs/source/01-总体方案.md` 至 `04-质检手册.md`
- CSGClaw 本地模型桥：`/api/v1/agents/{id}/llm/v1/chat/completions`（用于本机真实文本模型 smoke test）
- 原始方案列出的 Suitang、VideoToNo、claude-real-video / video-context、ACM 视频缩略图选择论文等
