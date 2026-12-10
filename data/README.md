# 原始数据（只读参考）

这四个 CSV 来自原始材料包，用来追溯 `cases/*.json` 里的话术是从哪来的。
**运行评测不需要它们**，程序只读 `cases/`。

| 文件 | 用途 |
| --- | --- |
| `call_transcripts.csv` | 20 条来电的原始转写（`file_name` 与 `audio/` 里的 WAV 对应） |
| `final_transcripts_enriched.csv` | 加上来电类型、情绪、姓名、订单号、产品号 |
| `final_transcripts_enriched_v2.csv` | 同一份标注的 v2 版本（字段顺序不同），`cases/` 主要照这份写 |
| `data_description.csv` | 字段字典 |

## 来源与许可

- 数据集：Customer Call Center Dataset + Analysis
- 发布者：Rafaqat Khan（Kaggle，数据版本 1）
- 来源：https://www.kaggle.com/datasets/rafaqatkhan608/customer-call-center-dataset-analysis
- 许可：**CC BY 4.0**（https://creativecommons.org/licenses/by/4.0/）

## 已知数据问题

原始 WAV 的文件头声明长度与实际音频数据长度不一致（声明值溢出），
所以总时长要按**实际数据量**计算：20 条录音合计约 **7 分 36 秒**。
本包的 `audio/` 只挑选了 5 条用于演示，版权同上。
