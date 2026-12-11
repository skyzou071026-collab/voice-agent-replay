# 语音客服 · 六轮回放台

一个 **AI 客服应答项目**：把一通电话切成六轮，逐轮回放「用户说完 → 客服开口 → 客服给出方案」，把中间的等待量出来，并且能换一套话术原地重跑。

## 它是什么

- **AI 客服从不沉默**：用户说完，客服先复述确认、再给方案，六轮里每一轮都开口。
- **等待看得见**：以「用户说完」为 0，逐轮标注三个时间点——客服开口、说出实质内容、这一轮结束。
- **结果可复测**：同一案例跑两次，时间线与指标逐字节一致；改提示词或换案例后原地复跑对比。

两条链路，同一个界面、同一套指标：

| | 仿真链路（默认，离线） | 真实 Agent 链路 |
| --- | --- | --- |
| 用户说什么 | 案例里写好的话术 | 语音识别真实转写 |
| 客服回什么 | 规则 + 提示词拼出来的 | 大模型真实生成（带六轮历史） |
| 声音 | 构建期已合成 | 构建期已合成（同一批） |
| 耗时 | 管线模型，确定性 | 每次调用实测 |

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

第一句不是「稍等」，而是把用户刚说的事**复述一遍请他确认**。这句由识别文本套模板生成，不经过模型，所以能先出声；模型想完，答案接在后面，两条声音不重叠。

人称做双向转换：用户的「我」→「您」，用户口中的「你们」→「我们」。用户说「你们打算怎么处理」，客服复述成「我们打算怎么处理」，而不是把「你们」照抄一遍。

## 目录

```
app/         回放台：纯标准库 HTTP 服务 + 单页前端
agent/       回放引擎、三个 AI 模块（ai_asr / ai_llm / ai_tts）、意图与槽位、提示词（system_v1 / system_v2）
eval/        提示词 diff（optimizer），页面「提示词 diff」用
cases/       6 个案例（5 英文 + 1 中文）+ 填空模板
data/live/   真实链路实测数据（转写、回复、逐句耗时）
audio/       原始来电录音 + 合成语音
results/     一次完整运行的输出与报告
docs/        产品方案 docx / pdf、界面截图
tools/       构建期脚本（生成语音、跑真实链路）
```

## 文档与数据

- 产品方案：`docs/产品方案_语音客服六轮回放台.pdf`（7 页，同目录有可编辑的 `.docx`）
- 录音来源：Customer Call Center Dataset + Analysis（Rafaqat Khan），CC BY 4.0
