# video-delivery-qa（成片交付验收）

一个零第三方 Python 依赖的 **只读视频成片交付验收 Agent Skill 与命令行脚本**。

面向视频交付前的技术核对与异常定位：结合可选 JSON 规格核对分辨率、显示方向（计入 SAR 与正交旋转）、容器时长、有理数平均帧率（`avg_frame_rate`）与音轨参数，对音视频流做完整解码并通过 FFmpeg `blackdetect` 定位可疑近黑帧，输出可复现的 Markdown 报告（`report.md`）与静帧证据联系表（`evidence.png`），同时清晰划定人工看片、听审与平台真机复核边界。

> 适用于交付前技术核对与异常定位；**不用于**剪辑改片、重新转码、自动发布或主观审美评判。

## 核心特点

- **严格只读与防覆盖**：检查前后校验源视频 SHA-256，不修改源视频；输出目录必须为全新目录，拒绝覆盖旧报告；报告与控制台不泄露本机绝对路径或容器私人元数据。
- **未知绝不判通过**：未提供规格、空规格或某项实测值未取得时返回退出码 `3`，明确标注待补要求或待核实，绝不误判为“通过”。
- **有理数帧率与显式容差**：支持 `"30000/1001"`、`24/1` 等分数形式，避免 NTSC 帧率浮点截断误判。
- **静帧证据自动定位**：命中近黑候选时，自动截取首段候选的前一帧、段内中帧与后一帧；无候选时截取首帧、中帧与末帧并生成 PNG 联系表。

## 三层验证边界（自动化 vs 人工）

本 Skill 严格区分以下三层结论，避免把脚本检查结果过度外推为“可直接上线”：

| 层级 | 覆盖范围 | 责任归属 |
|---|---|---|
| **1. 自动化已核** | 媒体属性实测与 JSON 规格比对、音视频流完整解码（`-xerror`）、近黑候选帧定位与静帧证据图、源视频检查前后 SHA-256 | 脚本自动完成 |
| **2. 需人工看片与听审** | 候选黑帧是否为预期黑场/转场、画面细节与切点、字幕文案/入退场时序与平台安全区裁切、人声/尾音/爆音听感、可选动作音效声画卡点 | 人工复核 |
| **3. 交付环境未验** | 平台二次转码画质与音量变化、真机（手机/平板/桌面）播放表现、最终业务发布放行 | 目标环境真机验证 |

> 说明：音视频封装时长差或 AAC priming/padding 采样，不能单独用于断言全片声画同步或偏移；仅凭 `avg_frame_rate` 也无法证明恒定帧率（VFR 需另行核查）。

## 前置依赖

仅需系统已安装以下工具，无需 `pip install` 任何 Python 第三方库：

- **Python 3**（标准库即可）
- **FFmpeg** 与 **ffprobe**（在 `PATH` 中可用）

可运行以下命令确认环境就绪：

```sh
python3 --version && ffmpeg -version | head -n 1 && ffprobe -version | head -n 1
```

## 仓库结构

```text
.
├── SKILL.md                                 # Agent Skill 主指令
├── README.md                                # 使用说明与样例索引
├── LICENSE                                  # MIT License
├── agents/
│   └── openai.yaml                          # Agent 展示名与默认提示词配置
├── references/
│   ├── example.json                         # 规格 JSON 示例
│   └── spec-and-optional-checks.md          # 完整字段说明、前版对照与可选卡点流程
├── scripts/
│   └── check_video.py                       # 只读视频检查与报告生成脚本
└── examples/
    ├── example-spec.json                    # 复现样例规格
    ├── reproduce.py                         # 一键生成原创测试片并跑完所有断言的复现脚本
    └── sample-reports/
        ├── pass/                            # 规格符合样例（退出码 0）
        │   ├── report.md
        │   └── evidence.png
        └── fail/                            # 规格不符 + 近黑命中样例（退出码 1）
            ├── report.md
            └── evidence.png
```

## 作为 Agent Skill 安装与使用

本仓库采用单 Skill 根目录布局，可直接被常见 Agent Skill 工具识别或手动克隆安装：

### 方式一：使用 `skills` CLI 安装

```sh
npx skills add DAYKKK03/video-delivery-qa
```

### 方式二：手动克隆到本机 Skill 目录

```sh
# 通用 Agent Skills 目录（或放入 ~/.codex/skills/video-delivery-qa）
git clone https://github.com/DAYKKK03/video-delivery-qa.git ~/.agents/skills/video-delivery-qa
```

安装后，在支持 Agent Skills 的工具中直接对话即可触发，例如：

> 请用 `$video-delivery-qa` 检查 `exports/final.mp4`，按 `spec.json` 逐项列出规格偏差、静帧证据和还需人工复核的内容。

## 命令行直接用法

在仓库（Skill）根目录运行 `scripts/check_video.py`，`--out` 必须指向**尚未存在的新目录**：

```sh
# 1. 无规格模式：仅记录媒体实测值与近黑候选（退出码 3）
python3 scripts/check_video.py "path/to/video.mp4" --out "review-baseline"

# 2. 按交付规格核对（退出码 0 / 1 / 2 / 3）
python3 scripts/check_video.py "path/to/video.mp4" --spec "references/example.json" --out "review-delivery"
```

### 退出码说明

| 退出码 | 含义 |
|---|---|
| `0` | 所有已约定的媒体规格均符合（仍需核看候选黑帧与人工复核项） |
| `1` | 至少一项已约定规格不符（详见报告顶部「需处理」与规格对照表） |
| `2` | 检查未完成（路径无效、输出目录已存在、JSON 规格非法、缺少工具或解码报错） |
| `3` | 未提供规格、规格为空对象，或存在未能取得实测值的约定项 |

完整 JSON 规格字段定义、常用模板（竖屏/横屏/无音轨/有理数帧率容差）、前版对照抽查及可选动作音效卡点流程，见 [references/spec-and-optional-checks.md](references/spec-and-optional-checks.md)。

## 一键复现与自测

仓库内不提交二进制测试视频，可通过 `examples/reproduce.py` 现场使用 FFmpeg 合成两段原创测试片，端到端验证通过样例（退出码 `0`）、不符与近黑命中样例（退出码 `1`）、无规格/空规格（退出码 `3`）、含空格相对路径、帧率容差分界以及拒绝覆盖旧报告（退出码 `2`）：

```sh
python3 examples/reproduce.py
```

默认输出到 `examples/_reproduce-out`（已在 `.gitignore` 中忽略）；也可传入自定义相对目录名：

```sh
python3 examples/reproduce.py my-test-run
```

## 样例报告与静帧证据图

仓库内附带两份脱敏样例报告及对应静帧联系表，可直接点击查看：

- **符合规格样例（退出码 `0`）**：[examples/sample-reports/pass/report.md](examples/sample-reports/pass/report.md)
  - 竖屏 `360×640`、`30000/1001 fps`、60 帧完整解码、0 段近黑候选，自动抽取首/中/末帧 `F0 · F30 · F59`。
  - ![符合规格静帧证据图 F0 · F30 · F59](examples/sample-reports/pass/evidence.png)
- **规格不符 + 近黑命中样例（退出码 `1`）**：[examples/sample-reports/fail/report.md](examples/sample-reports/fail/report.md)
  - 横屏 `640×360`、`24/1 fps`、无音轨、命中 1 段近黑候选 `F18–F29`（0.75 秒至 1.25 秒前），自动抽取前后对照帧 `F17 · F23 · F30`。
  - ![规格不符静帧证据图 F17 · F23 · F30](examples/sample-reports/fail/evidence.png)

## License

[MIT](LICENSE) © 2026 DAYKKK03
