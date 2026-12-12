# 语音客服 · 六轮回放台

一个 **AI 客服应答项目**：把一通电话切成六轮，逐轮回放「用户说完 → 客服开口 → 客服给出方案」，把中间的等待量出来，并且能换一套话术原地重跑。

## 它是什么

- **AI 客服从不沉默**：用户说完，客服先复述确认、再给方案，六轮里每一轮都开口。
- **等待看得见**：以「用户说完」为 0，逐轮标注三个时间点——客服开口、说出实质内容、这一轮结束。
- **结果可复测**：同一案例跑两次，时间线与指标逐字节一致；改提示词或换案例后原地复跑对比。

两条链路，同一套指标口径，分工不同：

| | 页面回放（真实链路） | 离线评测（命令行） |
| --- | --- | --- |
| 用户说什么 | 语音识别真实转写 | 案例里写好的话术 |
| 客服回什么 | 大模型真实生成（带六轮历史） | 规则 + 提示词拼出来的 |
| 耗时 | 每次调用实测，存成快照 | 管线模型，确定性 |
| 在哪看 | 页面读 `data/live/` 的 v1 / v2 快照 | `python eval/run_eval.py` 写到 `results/` |
| 用来做什么 | 看真实延迟、真实回答、逐轮核对 | 回归、定位失败、自动改写提示词、相同条件复测 |

页面**只读真实链路快照**，没有仿真回退：某个案例没有真实数据时，页面会提示先跑 `tools/build_live_stream.py`（流式，推荐）或 `tools/build_live.py`（批式）。

## 跑起来

Python 3.9+，纯标准库：不联网、不需要 API Key、不需要装依赖。

```bash
python app/server.py --port 8848
# 浏览器打开 http://127.0.0.1:8848
```

Windows 直接双击 `start.bat` 即可（可带端口，如 `start.bat 8849`）。部署细节见 [`docs/部署说明.md`](docs/部署说明.md)，页面用法见 [`docs/使用手册.md`](docs/使用手册.md)。

页面上：

- 「▶ 回放」按真实节奏走一遍六轮；
- 右上角切 **v1 基线 / v2 调优后 / 并排对比**；
- 「⟳ 复测」用同一输入再跑一次，核对结果是否一致；
- 「＋ 导入案例」或直接把 `.json` 拖进页面，换一组数据照跑。

## 离线评测闭环：定位失败 → 自动改写提示词 → 相同条件复测

全程离线、确定性，不需要密钥。完整步骤见 [`docs/测试流程.md`](docs/测试流程.md)。

```bash
python eval/run_eval.py                    # 一条命令跑完：基线 → 归因 → 自动改写 → 复测
python eval/run_eval.py --stage baseline   # 分步 1：跑 v1 基线，产出失败清单
python eval/run_eval.py --stage optimize   # 分步 2：按失败清单自动改写提示词
python eval/run_eval.py --stage retest     # 分步 3：相同条件复测
python eval/robustness.py                  # 扰动体检：49 组改写后还能不能跑
python eval/audit_promises.py              # 真实链路逐轮核对：承诺、编号、时效、该问没问
```

- 调优前后的系统提示词：`agent/prompts/system_v1.md`、`agent/prompts/system_v2.md`；自动改写的产物在 `results/system_v2_generated.md`，附与 v1 的逐行 diff
- v2 里的规则有两类来源：机器归因（`eval/diagnose.py`）与人工逐轮核对（`eval/manual_findings.json`，六道门禁量不了「说得对不对」）
- 真实链路的「说得对不对」由 `eval/audit_promises.py` 辅助人工核对，结果在 `results/promise_audit.md`；修复前的快照留在 `data/live_before/`，加 `--data-dir data/live_before --suffix _before` 就能复现
- 六轮结果：`results/case_XX_v1.json`（基线）、`results/case_XX_v2.json`（复测）、`results/case_XX_report.md`（逐案例对比）、`results/case_XX_diagnosis.json`（失败归因）
- 默认只写到 `results/`；加 `--out <目录>` 换目录重跑比对，加 `--write-prompt` 才会把生成的提示词写回 `agent/prompts/system_v2.md`
- 退出码：`0` = v2 全部通过，`1` = 还有未通过项

## 三个 AI 模块，随时换供应商

识别、对话、合成各是一个独立模块，每类内置多家供应商。换一家只改环境变量，密钥不进仓库：

| 模块 | 文件 | 供应商（`<X>_PROVIDER`） | 默认 |
| --- | --- | --- | --- |
| 语音识别 ASR | `agent/ai_asr.py` | `minimax` / `openai` / `azure` | `minimax` |
| 对话模型 LLM | `agent/ai_llm.py` | `deepseek` / `minimax` / `openai` | `deepseek` |
| 语音合成 TTS | `agent/ai_tts.py` | `minimax` / `openai` / `sapi` | `minimax` |

通用覆盖项（X = ASR / LLM / TTS）：

- `<X>_MODEL`：换模型
- `<X>_BASE_URL`：换地址（`openai` 这类兼容协议改它就能接别的服务商）
- `<X>_API_KEY`：通用密钥；不设时按供应商回落 `MINIMAX_API_KEY` / `DEEPSEEK_API_KEY` / `OPENAI_API_KEY` / `AZURE_API_KEY`
- TTS 另有 `TTS_VOICE` 换音色；`TTS_BACKEND=sapi` 是旧开关，等价于 `TTS_PROVIDER=sapi`

```bash
# 例：识别走 OpenAI 兼容服务，对话换 MiniMax，合成走本机 SAPI
ASR_PROVIDER=openai ASR_BASE_URL=https://api.openai.com/v1 ASR_API_KEY=... \
LLM_PROVIDER=minimax \
TTS_PROVIDER=sapi \
python app/server.py --port 8848
```

页面上不出现任何模型名或供应商名；所有耗时一律以毫秒计。

## 客服是怎么回话的

第一声是**一句预录应答**（`Right.` / `好的.`）：本地预录、用户一停就播，**不等识别**，所以开口只剩播放调度——按 100ms 计，这是设计假设，不是供应商实测值。

紧接着是**复述确认**：把用户刚说的事复述一遍请他确认，由模板生成、不经过模型；模型想完，答案接在后面，两条声音不重叠。

识别走**分块流式**（`tools/build_live_stream.py`）：用户还在说话时，每 2 秒的音频块就已经发出去识别，所以用户说完时只剩最后一块在路上——实测尾部延迟 150–420ms，同一段录音批式要 1.6–5.0 秒。复述确认有时长上限（2600ms），超了就换短模板，免得把实质回答推后。

人称做双向转换：用户的「我」→「您」，用户口中的「你们」→「我们」。用户说「你们打算怎么处理」，客服复述成「我们打算怎么处理」，而不是把「你们」照抄一遍。

## 目录

```
app/         回放台：纯标准库 HTTP 服务 + 单页前端
agent/       回放引擎、三个 AI 模块（ai_asr / ai_llm / ai_tts）、意图与槽位、提示词（system_v1 / system_v2）
eval/        离线评测闭环：run_eval（基线→归因→自动改写→复测）、diagnose、optimizer、report、robustness、audit_promises（真实链路承诺核对）、manual_findings.json（人工核对记录）
cases/       6 个案例（5 英文 + 1 中文）+ 填空模板
data/live/   真实链路实测数据（转写、回复、逐句耗时）
data/live_before/  提示词优化前的 v2 实测快照，只用于前后对照（音频已被重跑覆盖）
audio/       原始来电录音 + 合成语音
results/     一次完整运行的输出与报告
docs/        部署说明、使用手册、测试流程、原型演示页、界面截图
tools/       构建期脚本（生成语音、跑真实链路）
config/      延迟档位；密钥写在 config/models.local.json（不进仓库）
```

## 文档与数据

- 产品方案：随交付包单独提供（`产品方案_语音客服六轮回放台.pdf`），不在代码包内
- 测试流程（评委按步骤跑）：[`docs/测试流程.md`](docs/测试流程.md)
- 原型演示页：[`docs/原型演示.html`](docs/原型演示.html)（单文件，双击即可打开，不联网、不需要密钥）
- 部署与用法：[`docs/部署说明.md`](docs/部署说明.md)、[`docs/使用手册.md`](docs/使用手册.md)
- 录音来源：Customer Call Center Dataset + Analysis（Rafaqat Khan），CC BY 4.0
