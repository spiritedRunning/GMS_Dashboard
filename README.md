# Google GMS/xTS 实时进度看板 (GMS Dashboard)

[简体中文](README.md) | [English](README_EN.md)

一个轻量级、零第三方依赖（仅 Python 标准库 + 原生 HTML/CSS/JS）的 **Google GMS / xTS 测试实时监控看板**，用于实时跟踪 **CTS、CTS-on-GSI、VTS、STS、GTS** 的测试进度、阶段流水线、模块明细、历史报告与远端节点状态。

## 运行预览

![Google GMS/xTS 实时进度看板（中文）](docs/preview-zh.jpg)

---

## 核心特性

- **全套件自动发现与识别**
  - 自动扫描 `GMS` 根目录下的 `CTS`、`CTS-on-GSI`、`VTS`、`STS`、`GTS` 套件与归档结果。
  - 自动识别同一 `cts-tradefed` 工具目录下运行的 `run cts-on-gsi` 进程与 `suite_plan="cts-on-gsi"` 结果。
  - 同时支持 **OLC 模式**（`AtsConsole` + `tf_test_module_results`）与 **Classic 模式**（`CompatibilityConsole` 日志）。
- **实时进度与大模块统计**
  - 增量解析轮转中的 Tradefed 日志，每 5s / 8s / 10s 自动刷新总体进度、耗时、通过率及 `Passed / Failed / Assumption Failure / Ignored`。
  - 支持 `CtsDeqpTestCases` 等多 Sub-suite / 多 Batch 大模块聚合统计，并基于历史基线自动估算总用例数、随实测动态微调。
- **阶段执行流水线（Pipeline）**
  - 可视化展示 **`SETUP → STATIC_XTS → MCTS → MOBLY → TEARDOWN`** 各阶段状态与耗时；测试归档完成后自动高亮 `TEARDOWN` 并保留阶段历史。
- **设备状态检测**
  - 顶部实时展示当前 `adb` 连接设备序列号、`user / userdebug`、Root 状态、`ro.system.build.fingerprint` 及 **Google GSI** 识别标签。
- **HTML 报告直达 & 失败/未完成原因排查**
  - 归档结果页面提供 **`All result report ↗`**（`test_result.html`）、**`Failure result report ↗`**（`test_result_failures_suite.html`）以及各异常模块的 **`Report ↗`**（`module_reports/*.html`）直达链接。
  - 支持按 `All / Running / Failed / Incomplete / Passed` 筛选及 `20 / 50 / 100 / Show All` 分页；对于 `Total = 0`（如 `TargetSetupError`）未生成独立 HTML 的未完成模块，支持点击 **`Reason ▾`** 直接展开 `test_result.xml` 中的原始错误堆栈。
- **历史报告 & 准备事项指引**
  - **History Reports** 汇总所有归档 `RESULT` 与多阶段运行快照，支持与顶部套件栏双向联动、查看明细、跳转 HTML 及删除列表记录。
  - **Setup Guide** 内置 CTS、CTS-on-GSI、VTS、STS、GTS 的测试包获取、设备配置与运行提示。
- **远端多节点监控 & 中英文切换**
  - 支持通过输入 `IP` 或 `user@IP` 切换监控远端测试机（优先直连远端 `:8765` HTTP 接口，失败时自动回退 SSH），并记录常用节点列表。
  - 右上角提供 **`中文 / EN`** 一键实时切换。

---

## 目录结构

```text
gms-monitor/
├── server.py            # HTTP 服务与远端代理（Python 标准库 ThreadingHTTPServer）
├── xts_collector.py     # xTS 套件扫描、进程检测、OLC/Classic 日志与 XML 结果解析
├── start.sh             # 启停管理脚本 (start / stop / status)
├── static/
│   ├── index.html       # 看板页面骨架
│   ├── style.css        # 深色科技风样式与响应式布局
│   ├── app.js           # 前端状态管理、图表渲染、分页与中英文 i18n
│   └── hero-banner.jpg  # 顶部横幅背景图
├── tests/
│   └── test_collector.py
├── README.md
└── README_EN.md
```

---

## 快速开始

### 环境要求
- Python **3.8+**（无需安装任何第三方 pip 包）
- 本地或远端已安装 `adb`（用于设备状态检测，可选）

### 启动服务

将 `gms-monitor/` 放到你的 GMS 工作目录下（例如 `~/GMS/gms-monitor`，默认会把上一级目录作为 `--gms-root` 自动扫描其中的测试套件）：

```bash
# 方式一：使用启停脚本（默认端口 8765，后台运行）
./start.sh start 8765
./start.sh status
./start.sh stop

# 方式二：直接运行并指定 GMS 根目录与端口
python3 server.py --host 0.0.0.0 --port 8765 --gms-root /path/to/GMS
```

启动后在浏览器访问：
- 本机：`http://127.0.0.1:8765`
- 局域网其他机器：`http://<服务器IP>:8765`

---

## 常见 xTS 启动命令示例

看板启动后，在对应测试套件的 `tools/` 目录下正常启动测试即可自动识别进度：

```bash
# CTS
./cts-tradefed
> run cts -s <serial>

# CTS-on-GSI（复用 CTS 工具目录）
./cts-tradefed
> run cts-on-gsi -s <serial>

# VTS / STS / GTS
./vts-tradefed   # > run vts -s <serial>
./sts-tradefed   # > run sts-dynamic-full -s <serial>
./gts-tradefed   # > run gts -s <serial>

# 仅复测失败和未完成的模块
> list results
> run retry --retry <session_id> -s <serial>
```
