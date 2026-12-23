# 智能视频水印去除工具

面向图片与视频的桌面端 AI 水印去除工具，支持自动检测、区域修复、音频保留与批处理队列。当前版本 `v0.8.0`，优先支持 Windows 10 / 11。

[![License](https://img.shields.io/github/license/Izumi0527/video_watermark_remover)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.8%2B%20(推荐%203.12)-blue)](#环境要求)
[![Stars](https://img.shields.io/github/stars/Izumi0527/video_watermark_remover?style=social)](https://github.com/Izumi0527/video_watermark_remover)

核心技术栈：`PyQt6` · `OpenCV` · `PyTorch` · `Ultralytics YOLO` · `FFmpeg` · `uv`

---

## 核心特性

- **多模式水印检测**：支持 YOLO 自动检测与手动框选，兼容专用水印模型及自定义权重。
- **多后端图像修复**：支持 `OpenCV`、legacy `U-Net`、`LaMa TorchScript` 等修复方案。
- **高效视频处理**：支持单进程、多进程分块与流水线模式，自动保留原始音频轨道。
- **批处理与追踪**：支持任务队列、状态追踪、失败记录与 JSON 清单导出。
- **一站式管理脚本**：内置跨平台交互式菜单，覆盖环境初始化、模型下载、测试与打包。

---

## 快速开始

### 环境要求

- **系统**：优先 Windows 10 / 11（兼容 Linux / macOS）
- **Python**：推荐 `3.12.10`（支持 `>= 3.8`），推荐使用 `uv` 管理环境
- **外部工具**：`FFmpeg` / `ffprobe`（用于视频音频保留）
- **GPU（可选）**：NVIDIA CUDA 可显著提升 YOLO 检测与 LaMa 修复速度

### 方式一：交互式脚本（推荐）

```powershell
# Windows (PowerShell)
git clone https://github.com/Izumi0527/video_watermark_remover.git
cd video_watermark_remover
.\scripts\manage.ps1
```

```bash
# Linux / macOS / Git Bash
git clone https://github.com/Izumi0527/video_watermark_remover.git
cd video_watermark_remover
bash scripts/manage.sh
```

在交互菜单中依次选择 **`1. 环境初始化`**（自动创建 `.venv`、安装依赖与模型）和 **`2. 启动程序`** 即可运行。

### 方式二：手动安装

<details>
<summary>展开查看手动安装命令</summary>

```powershell
# Windows
uv venv --python 3.12.10
.\.venv\Scripts\activate
uv pip install -r requirements.txt
uv pip install -e .
python main.py
```

```bash
# Linux / macOS
uv venv --python 3.12.10
source .venv/bin/activate
uv pip install -r requirements.txt
uv pip install -e .
python main.py
```

</details>

---

## 模型准备

默认检测模型首次运行可自动下载，也可通过管理脚本菜单 **`7. 模型安装`** 下载或手动放入 `models/` 目录：

| 模型文件 | 类型 | 说明 |
| :--- | :--- | :--- |
| `yolo11x-watermark.pt` | 检测 | **默认推荐**，专用水印检测模型（~114MB） |
| `yolo11x-watermark-corzent.pt` | 检测 | 社区微调版本，适合对比验证（~109MB） |
| `yolo11s.pt` | 检测 | 轻量通用模型，适合 CPU 或快速验证（~19MB） |
| `big-lama.pt` | 修复 | LaMa TorchScript 修复模型，用于高质量修补 mask 区域 |

如需手动指定 LaMa 模型权重，可从 [simple-lama-inpainting Release](https://github.com/enesmsahin/simple-lama-inpainting/releases/download/v0.1.0/big-lama.pt) 下载并设置环境变量：

```powershell
# PowerShell
$env:VWR_LAMA_MODEL_PATH="C:/path/to/big-lama.pt"
```

```bash
# Bash
export VWR_LAMA_MODEL_PATH="/path/to/big-lama.pt"
```

更多模型来源与配置项（如 `[YOLO]` 参数）详见 [models/README.md](models/README.md)。

---

## 常用管理操作

运行 `.\scripts\manage.ps1`（Windows）或 `bash scripts/manage.sh`（Linux/macOS/Git Bash）进入纯交互式菜单：

| 菜单项 | 功能说明 |
| :--- | :--- |
| `1. 环境初始化` | 配置 Python、Torch 后端（CPU/CUDA）、镜像源、开发依赖与模型 |
| `2. 启动程序` | 启动桌面端，支持自动修复常见问题（默认禁用字节码缓存） |
| `3. 代码质量检查` | 按需运行 `black` / `flake8` / `mypy` / `bandit` |
| `4. 运行测试` | 运行单元测试、集成测试、端到端测试及覆盖率分析 |
| `5. 打包构建` | 使用 PyInstaller 打包可执行文件至 `release/` 目录 |
| `6. 清理缓存` | 按 `basic / temp / all / deep` 级别清理缓存与临时文件（保留 `.venv`、`models`、`release`） |
| `7. 模型安装` | 独立下载或切换 YOLO 检测模型与 LaMa 修复模型 |

> 快捷运行单元测试：`.\.venv\Scripts\python.exe -m pytest tests/unit -q`

---

## 项目结构与文档

```text
src/app/
├── entrypoints.py    # 应用启动入口
├── config/           # 配置、偏好、参数快照与样式
├── core/             # AI 检测、修复与音视频处理核心
├── ui/               # PyQt6 主界面与批处理 UI
└── utils/            # 模型下载、日志与工具函数
tests/                # 单元测试、集成测试与 E2E 脚本
docs/                 # 架构说明与归档文档
```

- [docs/architecture.md](docs/architecture.md) — 系统架构与代码地图
- [models/README.md](models/README.md) — 模型下载与配置指南
- [tests/TESTING_GUIDE.md](tests/TESTING_GUIDE.md) — 测试分层与执行说明

---

## 许可证

本项目基于 [MIT 许可证](LICENSE) 开源。

---

## Star History

如果这个项目对你有帮助，欢迎点亮右上角的 ⭐ Star 支持一下，也欢迎提交 [Issue](https://github.com/Izumi0527/video_watermark_remover/issues) 或 [Pull Request](https://github.com/Izumi0527/video_watermark_remover/pulls)！

<a href="https://www.star-history.com/#Izumi0527/video_watermark_remover&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=Izumi0527/video_watermark_remover&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=Izumi0527/video_watermark_remover&type=Date" />
   <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=Izumi0527/video_watermark_remover&type=Date" />
 </picture>
</a>
