# 语音流式 ASR 方案评估

> 范围：桌面小页语音输入（`classmate/voice_input.py`、`desktop_voice.py`、`pet_controller.py`）。
> 本次为只读调研：未改代码、未安装任何新依赖、未提交 git。临时探测文件已清理出系统 TEMP。
> 口径：**【本机已验证】** 表示在当前 `.venv` / 本机磁盘实际查到；**【联网信息】** 表示来自官方文档、论文或社区，未在本机复现。

## 1. 现状摘要【本机已验证】

- 环境：Windows 11 家庭版（build 10.0.26300.0）；Python 3.12.10（`.venv\Scripts\python.exe`）；CPU AMD Ryzen 7 6800H；内存 15.25 GB。
- 已装 ASR / 音频相关包（`pip list` 实测，版本已 import 复核）：

| 包 | 版本 | 用途 |
| --- | --- | --- |
| faster-whisper | 1.2.1 | 本地识别主引擎 |
| ctranslate2 | 4.9.2 | faster-whisper 推理后端 |
| onnxruntime | 1.32.0 | OCR 等 ONNX 运行时（与 ASR 链路分离） |
| numpy | 2.5.5 | 音频数组 |
| SoundCard | 0.4.6 | 麦克风 / 环回采集 |
| av | 15.1.0 | PyAV 解码 |
| tokenizers | 0.23.3 | Whisper 分词 |
| huggingface_hub | 2.6.0 | 模型下载 |
| rapidocr-onnxruntime | 1.4.4 | OCR（与 ASR 无关） |

- **未安装**：torch / torchaudio、vosk、sherpa-onnx、funasr、sounddevice、webrtcvad。
- 本地模型缓存（只读查看体积）：
  - `data\models\models--mobiuslabsgmbh--faster-whisper-large-v3-turbo` ≈ **1546.5 MB**
  - `~\.cache\whisper` ≈ **138.5 MB**；`~\.cache\huggingface` ≈ **0.8 MB**
- 配置：`whisper_model="large-v3-turbo"`，`voice_model=""`（空 → 复用 whisper_model）；`whisper_hotwords` 带热词表（Go/goroutine/channel/递归/闭包等）。
- 录音与识别链路：
  - `desktop_voice.MicRecorder`：16 kHz 单声道 float32；`frames_per_read=1600`（100 ms/块）；静音自停 `silence_seconds=1.15`、`min_speech_seconds=0.28`、`max_seconds=35`；`snapshot()` 只读供预览；`stop()` 返回整段音频。
  - `voice_input.py`：`_MODEL_CACHE` / `_MODEL_LOCK` / `_DECODE_LOCK`；`transcribe_preview` 把快照**整段重解码**（preview-only，吞异常）；`transcribe_audio` / `transcribe_wav` 出终稿；`trim_silence` 去头尾静音。
  - `pet_controller.py`：预览 QTimer 800 ms（`_VOICE_PREVIEW_MS=800`，首延 1.5 s，上限 12 s）；单槽预览 + seq 失效；终稿走 `_voice_worker → transcribe_recording`；取消/重置走 `_reset_voice_preview`。
- 结论：当前是 **preview-only 伪流式**——录音中周期把已录音频整段送给 Whisper 重解码，预览文字可被终稿覆盖；**不是** chunk 级增量出字的真流式。

## 2. 可获取性探测【本机已验证】

仅用 `pip index versions` / `pip download --no-deps -d <TEMP>` 查询，**未安装到 .venv**：

| 方案 | PyPI 最新版 | 本机 wheel 情况 | 包体（压缩） | 备注 |
| --- | --- | --- | --- | --- |
| sherpa-onnx | 2.0.4 | `cp312-cp312-win_amd64.whl` 存在 | 2.8 MB | wheel 内自带 `onnxruntime.dll`，预编译免编译 |
| vosk | 0.3.45 | `py3-none-win_amd64.whl` 存在 | 13.3 MB | 预编译，模型另下载 |
| funasr | 1.4.29 | `py3-none-any.whl` 存在 | 1.0 MB | 运行期依赖 torch/torchaudio/modelscope/transformers 等重栈 |

## 3. 候选方案对比【联网信息，除标注外】

### 3.1 总览表

| 方案 | 原生流式 | 中文短句口碑 | CPU / RTF 量级 | 内存 | 模型体积 | Windows 安装成本 | 与现有录音链路衔接 | 许可证 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **sherpa-onnx**（流式 Zipformer / Paraformer） | 是，transducer/paraformer 增量解码 | 流式中文模型可用；代码术语与混合短句口碑本次未闭环 | 官方未给统一 RTF；社区估小模型 RTF≈0.15、双语≈0.3（嵌入式口径，非本机实测） | 未查到官方数字，小模型预估数十~百余 MB（不确定） | 14M 中文 int8 ≈25 MB、fp32 ≈53 MB（官方文件清单） | PyPI 预编译 wheel，自带 onnxruntime.dll，**无需 C++ 编译** | 直接吃 16k mono float32 块；`accept_waveform` 逐块喂，增量出结果 | Apache-2.0 |
| **FunASR**（Paraformer-streaming） | 是，chunk 600/480 ms 增量 + cache | 官方博客：Paraformer 中文 CER 10.18%（口径未复现） | Paraformer-large ONNX int8 RTF≈0.0446（Xeon 单线程，论文表 8） | 未实测 | Paraformer-streaming 220M 参数 | `funasr` 包需先装 torch/torchaudio（重栈，CPU 也拉数 GB）；另有轻量 `funasr-onnx` 免 torch，但流式 ONNX 路线成熟度未闭环 | 16k PCM 块 + cache 增量；接口按块 `generate` | FunASR Model License v1.1（阿里，署名+保留模型名，非 Apache/MIT） |
| **SenseVoice Small** | **否**（非自回归整段识别，只能伪流式） | 官方博客：中文 CER 7.81%（口径未复现）；五语言 + 情感/事件 | 厂商称 10 s 音频 70 ms、比 Whisper-Large 快 15×（硬件口径未注明，CPU RTF 未官方给出） | 未实测 | 234M 参数；HF 原始 model.pt 936 MB；sherpa 封装 int8 onnx ≈226 MB | 直装 `funasr` 引 torch 重栈；ONNX 经 sherpa-onnx / funasr-onnx；GGUF 二进制免 Python | 非流式：录音中周期整段送识别刷新预览，与现状同类 | 同 FunASR Model License |
| **whisper.cpp**（含 stream 示例） | 名义有 `whisper-stream`，实为半秒窗口连续重解码，**非增量出字** | 沿用 Whisper 词表，中文弱于 FunASR 系（FunASR 博客 Whisper≈20%） | 第三方生产数据：i5-1240P CPU 仅 tiny 10 s 0.95 s（RTF≈0.095）、base 10 s 1.6 s（≈0.16）；大模型跟不上 | 未实测 | ggml tiny≈75 MB、base≈142 MB、small≈466 MB；中文场景一般至少 small | 官方需 CMake + SDL2 本地编译（或 Conan）；Python 绑定 `pywhispercpp` wheel 存在，但 stream 示例仍实验性 | 吃 16k PCM；回调出 segment；静音段易重复填充，需 VAD 兜底 | MIT（whisper.cpp） |
| **Vosk**（中文小模型） | 是，`accept_waveform` 增量 | 小模型中文 CER 偏高：THCHS 17.15 / SpeechIO-02 23.54 / SpeechIO-06 38.29（官方口径） | 官方未给 RTF；小模型设计为手机/树莓派级 CPU | 官方称小模型运行时 ≈300 MB；大模型最高 16 GB | `vosk-model-small-cn-0.22` 42 MB；大模型 `vosk-model-cn-0.22` 1.3 GB | PyPI 预编译 wheel（实测 0.3.45），免编译；模型单独下载 | 16k 单声道；示例要求 16-bit PCM，项目是 float32，需转 int16；`accept_waveform` 逐块喂 | Apache-2.0 |
| Moonshine / LLM-ASR（Fun-ASR-Nano、Qwen3-ASR 等） | 视模型而定 | 中文覆盖弱 / 需 GPU | 桌面 CPU 小页不落地 | — | 重模型 / 需 GPU | 重栈或 GPU 驱动 | 不适用 | 各自协议 |

### 3.2 各方案要点与来源

**sherpa-onnx（k2-fsa）**
- 原生流式：`OnlineRecognizer.from_transducer`（Zipformer transducer）/ `from_paraformer`（流式 Paraformer）；`create_stream()` → `accept_waveform(sample_rate, samples)` → `is_ready` / `decode_stream` / `get_result_all`；端点检测 `is_endpoint` + `reset`。
  - 来源：https://pypi.org/project/sherpa-onnx/
  - 来源：https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/master/sherpa-onnx/python/sherpa_onnx/online_recognizer.py
- 中文模型：流式 Zipformer 中文 `sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23`（仅中文，WenetSpeech）；中英双语 `sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20`；流式 Paraformer 中英 / 中粤英。
  - 来源：https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-transducer/zipformer-transducer-models.html
  - 来源：https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-paraformer/paraformer-models.html
- 模型体积（官方 `ls -lh` 文件清单，14M 中文模型）：encoder fp32 39 MB / int8 21 MB；decoder 7.2 / 1.8 MB；joiner 6.8 / 1.7 MB → int8 包约 25 MB、fp32 约 53 MB。
- Windows 安装：PyPI 提供 win_amd64 预编译 wheel（本机 cp312 已确认可下载）；wheel 内打包 `onnxruntime.dll`，与项目现有 onnxruntime 1.32 互不替换。
  - 来源：https://pypi.org/project/sherpa-onnx-core/
  - 来源：https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/master/cmake/cmake_extension.py
- 许可证：Apache-2.0。
  - 来源：https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/master/LICENSE
- 社区 RTF 参考（嵌入式 / A7 口径，非本机实测）：https://adg.csdn.net/696f2932437a6b40336987c5.html

**FunASR / Paraformer-streaming**
- 流式 Paraformer 按 chunk 增量（600 ms 或 480 ms），cache 逐块累积，`is_final` 标记收尾。
  - 来源：https://huggingface.co/HarryLue/FunASR/raw/main/README_zh.md
- 中文 CER（官方博客口径，未独立复现）：SenseVoice 7.81%、Paraformer 10.18%、Fun-ASR-Nano 8.06%，Whisper ≈20%。
  - 来源：https://www.funasr.com/en/blog/chinese-speech-recognition.html
- RTF（论文表 8，Xeon E5-8269CY 单线程）：Paraformer-large ONNX int8 RTF≈0.0446；libtorch int8≈0.0597。
  - 来源：https://arxiv.org/pdf/2305.11013v1
- 安装成本：主流 `funasr` 包要求先选装匹配的 torch/torchaudio，再叠加 modelscope/transformers/librosa 等；官方安装文档明确 torch 构建不由包内选择。
  - 来源：https://www.funasr.com/en/docs/installation.html
  - 来源：https://raw.githubusercontent.com/modelscope/FunASR/main/setup.py
- 轻量 ONNX 路线：`funasr-onnx` 0.4.12 起支持本地目录加载、免 torch；但流式 Paraformer ONNX 在 Windows cp312 的模型可得性与稳定性本次未闭环。
  - 来源：https://pypi.org/project/funasr-onnx/
- 许可证：FunASR Model Open Source License v1.1（阿里巴巴）：可使用/修改/分享，须署名并保留模型名；条款第 3 条注明"参考和学习使用、风险自担"；非 Apache/MIT。
  - 来源：https://raw.githubusercontent.com/modelscope/FunASR/main/MODEL_LICENSE

**SenseVoice Small（非流式，伪流式候选）**
- 非自回归、五语言（zh/yue/en/ja/ko）+ 情感/事件检测；**非流式**，只能伪流式（录音中周期整段重解码刷新预览），不解决真流式问题。
- 厂商效率口径：10 s 音频 70 ms，比 Whisper-Large 快 15×、比 Whisper-Small 快 5×（硬件未注明，CPU RTF 未官方给出）。
  - 来源：https://huggingface.co/FunAudioLLM/SenseVoiceSmall/raw/main/README.md
- 模型：234M 参数；HF 原始 model.pt 936 MB；sherpa-onnx 封装 int8 onnx ≈226 MB；GGUF 二进制路线免 Python。
  - 来源：https://www.funasr.com/en/models.html
  - 来源：https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html
  - 来源：https://huggingface.co/FunAudioLLM/SenseVoiceSmall-GGUF
- 注意：直装 `funasr` 会在本机引入 torch，与"不装大依赖"冲突。

**whisper.cpp**
- `whisper-stream` 是"每半秒采样、对窗口音频连续重解码"的 naive 示例，不是 transducer 式增量出字；静音段易出重复填充文本。
  - 来源：https://github.com/ggerganov/whisper.cpp
  - 来源：https://www.promptquorum.com/power-local-llm/local-whisper-stt-comparison
- 第三方生产性能（i5-1240P，CPU only）：tiny 10 s 0.95 s（RTF≈0.095）、base 10 s 1.6 s（≈0.16）；模型越大越跟不上。
  - 来源：https://snailtext.app/blog/how-whisper-cpp-works/
- Windows：官方需 CMake + SDL2 本地编译；Python 绑定 `pywhispercpp` wheel 存在，stream 示例仍实验性。
  - 来源：https://pypi.org/project/pywhispercpp/1.3.0/
- 许可证：MIT（whisper.cpp）。

**Vosk**
- 原生流式：`KaldiRecognizer` + `accept_waveform()` 增量；`Result()` / `PartialResult()` 出整段 / 临时结果。
- 中文模型与 CER（官方口径）：小模型 `vosk-model-small-cn-0.22` 42 MB，CER THCHS 17.15 / SpeechIO-02 23.54 / SpeechIO-06 38.29；大模型 `vosk-model-cn-0.22` 1.3 GB，CER THCHS 7.43 / SpeechIO-02 13.98。
  - 来源：https://alphacephei.com/vosk/models
- 内存：官方称小模型运行时约 300 MB；大模型最高 16 GB。
  - 来源：https://nexgpu.net/en/models/vosk/
- 衔接注意：Vosk 示例要求 16-bit PCM；项目是 float32，落地需转 int16。
- 短板：小模型中文 CER 偏高，热词 / 领域词能力弱；对代码术语（Go/goroutine/channel 等）识别不稳；社区活跃度不及 sherpa-onnx。
- 许可证：Apache-2.0（模型表标注）。

**其他观望项**
- **rapidspeech.cpp**：ggml 纯 C/C++，含 funasr-nano GGUF 692 MB，推送式 `push_audio / process / get_text`；成熟度与中文口碑本次未闭环。来源：https://pypi.org/project/rapidspeech/
- **Moonshine**：边缘实时英文 ASR，中文覆盖弱，不适合本项目。来源：https://pypi.org/project/openspeechapi/0.2.15/

## 4. 结论与推荐

### 4.1 是否值得升级为真流式

现状 preview-only（800 ms 整段重解码 + 终稿为准）对"几秒口令 / 短句"已能工作；真流式的收益是预览字随语音增量出现、尾延迟更低、长句不用反复整段解码。代价是：引入第二套 ASR 运行时与新模型、新增解码状态机，现有静音自停 / 终稿合并 / 取消清理都要跟着改。

**判断：当前不必为流式而流式；只有当"预览慢半拍 / 长句反复重解码"成为实际体验痛点，再升级。** 保留现状的条件：
- 小页语音以短句口令为主，当前预览延迟可接受，终稿 large-v3-turbo 识别质量优先；
- 不愿再引入第二套 ASR 运行时与模型体积；
- 800 ms 预览重解码在目标机器上没有明显卡顿或 CPU 过高（需本机实测当前 RTF 与占用）。

### 4.2 若决定升级：推荐方案

**首选：sherpa-onnx + 流式 Zipformer 中文模型（int8）。**

理由（对照本项目约束）：
- 唯一同时满足：原生增量流式、Windows 预编译 wheel 免编译、自带 onnxruntime.dll 不与现有 onnxruntime 1.32 冲突、模型小（int8 ≈25 MB）、Apache-2.0、接口能直接吃 16k mono float32 块。
- **备选：Vosk 小模型**——安装最简单、Apache-2.0，但中文 CER 与热词弱，仅在口令极简单、可接受较低识别质量时考虑。
- **不推荐**：FunASR `funasr` 包（引 torch 重栈）；whisper.cpp（本机需编译、stream 实验性、中文弱）；SenseVoice（非流式，只能继续伪流式）；LLM-ASR（需 GPU 或重栈）。

### 4.3 最小落地步骤（立项后参考）

1. **依赖与模型**：新增 `sherpa-onnx`（放 `requirements-asr.txt` 或独立可选依赖）；模型放 `data\models\sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23\`，沿用现有模型目录约定，不改默认路径。
2. **新增封装**（建议 `classmate/voice_stream.py`，或紧邻 `voice_input.py`）：进程内单例 `OnlineRecognizer` + 每次录音一个 stream；`feed(samples: np.ndarray)` 增量；`partial_text()` 取临时结果；`finish()` 取终稿；`reset()` / 取消清理释放 stream。
3. **接线**：`MicRecorder._run` 每 100 ms 块除入 `_chunks` 外，回调喂给流式识别（或把 controller 预览轮询改为推式）；`_poll_voice_preview` / `_preview_worker` 改为读 `partial_text()`，去掉整段重解码；终稿 `_voice_worker` 调 `finish()` 合并；`cancel_voice` / `_reset_voice_preview` 调 `reset()` 清理在途 stream。
4. **热词**：流式 Zipformer 热词偏置能力有限，现有 `whisper_hotwords` 暂不能直接平移；终稿纠错可后置（见不确定项）。
5. **预计行数**：封装 ≈120–180 行；controller 接线 / 清理 ≈60–100 行；测试 ≈80–120 行（复用 `tests/test_pet_voice_preview.py` 结构）。
6. **风险**：
   - 流式模型中文短句 CER 未在本机实测，增量尾部漂移需 `finish()` 兜底；
   - onnxruntime 线程占用与现有 rapidocr-onnxruntime 是否抢 CPU，需实测；
   - 模型首次下载走 HF 镜像；若流式预览不如 large-v3-turbo 终稿，保留预览 / 终稿双轨；
   - 新运行时与 PySide6 事件循环的线程边界要守住现有 `_preview_lock` / seq 失效口径。

## 5. 未验证 / 不确定项

- 各方案在本机 CPU（Ryzen 7 6800H）的实测 RTF、内存、CPU 占用；表内 RTF / CER 均为官方论文 / 博客或社区口径，未本机复现。
- sherpa-onnx 流式中文模型在代码术语、混合中英短句上的实际口碑；本次只查到模型列表与体积，缺第一人称实测反馈。
- FunASR paraformer-streaming 的 ONNX 轻量路线（funasr-onnx / sherpa 封装）在 Windows cp312 的模型可得性与稳定性未闭环。
- sherpa-onnx wheel 自带 onnxruntime.dll 与项目 onnxruntime 1.32 并存时是否有符号冲突，未做安装实测；按打包方式判断互不替换。
- SenseVoice / FunASR 模型 License 的商用边界：条款写"参考和学习使用"，本次未做法务解读。
- 本机非交互 PowerShell 下 `import soundcard` 触发 cffi 找不到 `ole32` 的 `OSError`；未确认是 shell 环境 PATH 问题还是真机缺陷，正式跑录音链路前需在应用内复核。
