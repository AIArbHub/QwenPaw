---
id: ocr-extraction
name: OCR提取
description: OCR 文字提取：对扫描件、图片、无文字层的 PDF 进行 OCR，提取可编辑文本。read_file 已内置 OCR 回退和基于硬件检测的自动安装，大多数情况下无需手动操作。
version: 0.5.0
tags: ['文档处理']
---

# OCR 文字提取

## 何时使用

**大多数情况下不需要手动执行 OCR。** 当用户上传扫描版 PDF 或图片时：

- `read_file` 工具已内置完整的 OCR 链路
- 如果 OCR 引擎已安装，`read_file` 会自动提取文字
- 如果没有 OCR 引擎，`read_file` 会**自动检测硬件配置**并安装最合适的引擎，然后重试 OCR
- 整个过程全自动，无需用户或智能体干预

## read_file 自动 OCR + 智能安装流程

```
read_file(PDF)
  → markitdown 提取文本层
  → 失败/空白 → PyMuPDF 提取文本块
  → 失败/空白 → 检查 OCR 引擎
    → 有引擎 → 自动 OCR（前 50 页）
      → 主引擎失败 → 自动 fallback 到备用引擎
    → 无引擎 → 检测硬件配置（GPU/RAM/磁盘）
      → 根据硬件选择最佳引擎并自动安装
        → 有 NVIDIA GPU (VRAM≥6GB) → MiniCPM-V（精度最高）
        → 有 NVIDIA GPU (VRAM≥4GB) → PaddleOCR（中文最佳）
        → 无 GPU, RAM≥4GB           → EasyOCR（性价比最高）
        → 低配机器                   → Tesseract（最轻量）
      → 安装成功 → 重新检测引擎 → OCR
      → 全部安装失败 → 返回错误提示（含手动安装指引）
```

## 引擎对比

| 引擎 | 中文精度 | 磁盘 | 内存 | GPU | 安装难度 | 备注 |
|------|---------|------|------|-----|---------|------|
| MiniCPM-V | ⭐⭐⭐⭐⭐ | ~2-4GB | 8GB+ | 推荐 VRAM≥6GB | 困难 | int4 模型无需 HF 授权；也可通过 Ollama 使用 |
| PaddleOCR | ⭐⭐⭐⭐ | ~3GB | 8GB+ | 可选 VRAM≥4GB | 中等 | 中文识别准确率最高的传统引擎 |
| EasyOCR | ⭐⭐⭐ | ~1GB | 4GB+ | 可选 | 简单 | 轻量级，安装快，多语言支持好 |
| Tesseract | ⭐⭐ | ~50MB | <100MB | 不需要 | 简单 | 速度最快但中文精度低；需安装语言包 |

## 硬件自适应选型逻辑

系统会根据用户硬件自动选择最优安装顺序：

| 硬件配置 | 安装优先级 |
|---------|-----------|
| GPU VRAM≥6GB + RAM≥8GB + 磁盘≥8GB | MiniCPM → PaddleOCR → EasyOCR → Tesseract |
| GPU VRAM≥4GB + RAM≥8GB + 磁盘≥4GB | PaddleOCR → EasyOCR → Tesseract |
| 无 GPU + RAM≥16GB + 磁盘≥8GB | EasyOCR → PaddleOCR → Tesseract（MiniCPM 需通过 Ollama 使用）|
| 无 GPU + RAM≥4GB + 磁盘≥2GB | EasyOCR → Tesseract |
| 低配设备 | Tesseract |

> **为什么无 GPU 时 EasyOCR 优先于 PaddleOCR？**
> EasyOCR 安装包约 1GB，PaddleOCR 约 3GB。无 GPU 场景下 EasyOCR
> 安装更快、占用更少，且中文识别精度可接受。PaddleOCR 虽然中文
> 精度更高，但安装耗时较长，作为第二选择。

## MiniCPM-V 使用说明

MiniCPM-V 是精度最高的 OCR 引擎，支持手写体、印章、低质量扫描。

### 模型选择（自动）

系统按以下顺序尝试加载模型：

1. **`openbmb/MiniCPM-V-2_6-int4`** — int4 量化版，**无需 HuggingFace 授权**，下载约 5.5 GB
2. **`openbmb/MiniCPM-V-2_6`** — 全精度版，**受限仓库**（需在 HuggingFace 申请访问权限），下载约 16 GB

### 硬件要求

| 环境 | 最低要求 | 说明 |
|------|---------|------|
| GPU | NVIDIA VRAM ≥ 6GB | 强烈推荐，加载约 30 秒 |
| CPU | **RAM ≥ 16 GB** | 模型 5.5 GB(bfloat16)，CPU float32 加载需 ~12 GB 连续内存 |
| 低内存机器 | — | int4 模型在 8 GB RAM 上加载会 OOM，请使用 Ollama 或 Tesseract |

### 使用方式

**方式 A：transformers（需 GPU）**
```bash
pip install torch torchvision transformers accelerate Pillow
# 首次使用时自动下载模型（int4 版无需授权）
# 如需全精度模型：访问 https://huggingface.co/openbmb/MiniCPM-V-2_6 申请权限
```

**方式 B：Ollama（推荐，无需 HuggingFace 账号）**
```bash
# 安装 Ollama 后执行
ollama pull minicpm-v
# 系统自动检测 Ollama 服务并切换到 API 模式
```

### 常见问题

| 问题 | 原因 | 解决方案 |
|------|------|---------|
| `gated repo` 错误 | 全精度模型需要 HF 授权 | 使用 int4 版，或通过 Ollama 使用 |
| `No module named 'torch'` | PyTorch 未安装 | `pip install torch` |
| `No module named 'torchvision'` | torchvision 未安装 | `pip install torchvision` |
| `not enough memory` / OOM | RAM 不足（<12 GB） | 使用 Ollama 或 Tesseract，或加物理内存 |
| 网络超时 | HuggingFace 在中国访问困难 | 设置 `HF_ENDPOINT=https://hf-mirror.com` |
| 模型加载缓慢 | 首次下载约 5.5 GB | 等待下载完成后会缓存，后续使用无需重新下载 |
| 加载超时被跳过 | 下载卡死触发超时保护 | 检查网络，或通过 `MINICPM_LOAD_TIMEOUT` 环境变量调整超时 |

## Tesseract 语言包

Tesseract 二进制安装后默认只有英文（`eng`），中文 OCR 需要额外安装 `chi_sim` 语言包。

| 操作系统 | 安装方式 |
|---------|---------|
| Windows | 下载 `chi_sim.traineddata` 放到 `C:\Program Files\Tesseract-OCR\tessdata\` |
| macOS | `brew install tesseract-lang`（包含所有语言包） |
| Linux | `sudo apt-get install tesseract-ocr-chi-sim` |

> 系统会自动检测已安装的语言包并在缺失时发出警告。

## 不应该做的事

- **不要自己写 bash 脚本调用 pytesseract** — `read_file` 已封装好完整的 OCR + 智能安装链路
- **不要尝试 pip install 安装 OCR 依赖** — `read_file` 已经会根据硬件自动安装
- **不要告诉用户"这是扫描件，无法处理"** — `read_file` 会自动处理
- **不要引导用户去设置页面安装** — 系统会自动检测硬件并安装，无需用户操作
- **不要在 `read_file` 返回 OCR 结果后说"提取失败"** — 即使精度不高，文本仍可用于内容概览

## 需要手动操作的情况

仅当 `read_file` 返回的错误提示中包含"安装失败"时，告知用户按提示中的命令手动安装。

## 高级用法

### 指定页码范围 OCR

```bash
python -m aiarb.document.ocr_agent_cli scan <file_path> --pages 1-10
```

### 强制 OCR（跳过文本层）

```bash
python -m aiarb.document.ocr_agent_cli scan <file_path>
```

### 检查 OCR 引擎状态

```bash
python -m aiarb.document.ocr_agent_cli scan <file_path>
```

## 注意事项

- OCR 默认只处理前 50 页（防止超长 PDF 卡死），如需更多页面请使用 CLI 指定页码
- OCR 结果可能不完美（手写、印章、低质量扫描），需人工复核关键信息
- 对于法律文书，OCR 后应检查日期、金额、人名等关键实体是否准确
- 自动安装使用阿里云镜像（检测到中国大陆 IP 时），安装速度较快
- 自动安装超时时间为 5 分钟/引擎，超时后会尝试下一个引擎
- 硬件检测包括：GPU（nvidia-smi / torch.cuda）、RAM（ctypes / /proc/meminfo）、磁盘空间
