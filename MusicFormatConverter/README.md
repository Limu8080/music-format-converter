# MusicFormatConverter - MIDI转乐谱

## 项目目标

帮助用户将 MIDI 文件转换为专业的吉他五线谱 + 六线谱。

## 当前功能

- **MIDI → 标准五线谱**（PDF / PNG / MusicXML）
- **MIDI → 吉他五线谱+六线谱双 staff**（PDF / PNG / MSCX）
- 智能指法算法（考虑换把舒适度）
- 自动处理休止符、拍号、速度

## 快速开始

```bash
# 1. 安装依赖
cd MusicFormatConverter\python-backend
pip install -r requirements.txt

# 2. 启动后端
py main.py

# 浏览器打开
http://localhost:8001
```

或者双击 `启动.bat`。

## 项目结构

```
MusicFormatConverter/
├── README.md                      # 本文件
├── 启动.bat                       # Windows 一键启动
├── vue-frontend/
│   └── index.html                 # 前端页面
└── python-backend/
    ├── main.py                    # FastAPI 后端
    ├── tab_mscx_builder.py        # 六线谱生成器（项目根目录也有）
    ├── requirements.txt
    ├── uploads/                   # 上传的 MIDI 临时目录
    └── outputs/                   # 生成的乐谱目录
```

## API 接口

| 接口 | 方法 | 说明 |
|---|---|---|
| `/` | GET | API 信息 |
| `/health` | GET | 健康检查（含 MuseScore 检测） |
| `/find-musescore` | GET | 自动查找 MuseScore |
| `/convert-guitar` | POST | MIDI → 五线谱+六线谱 |
| `/convert` | POST | MIDI → 标准五线谱 |
| `/download/{file_id}` | GET | 下载转换结果 |
| `/cleanup/{file_id}` | DELETE | 清理临时文件 |

### `/convert-guitar` 参数

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `file` | file | ✅ | MIDI 文件 (.mid / .midi) |
| `target_format` | string | ❌ | pdf (默认) / png / mscx |
| `max_fret_span` | int | ❌ | 换把最大跨度，默认 5 |

## 技术栈

### 后端
- **Python 3.8+**
- **FastAPI** - Web 框架
- **music21** - MIDI 解析
- **MuseScore 3** - 乐谱渲染引擎（命令行模式）

### 核心算法
1. **music21** 解析 MIDI 文件，提取音符和休止符
2. **TabMscxBuilder** 复制 MuseScore 吉他模板，注入音符
3. **智能指法** 计算每音的弦号和品位（考虑换把）
4. **MuseScore 命令行** 转 PDF / PNG

### 前端
- **Vue.js 3** （CDN 版，免构建）
- **Element Plus** 风格

## MuseScore 安装要求

- **MuseScore 3.x** 或 **MuseScore 4** 已安装
- 默认查找路径：
  - `D:\WindowsApps\...\MuseScore3.exe`（WindowsApps 安装）
  - `D:\xiaz\musescore4\bin\MuseScore4.exe`（MU4 便携）
  - `C:\Program Files\MuseScore 3\bin\MuseScore3.exe`
  - 或设置环境变量 `MUSESCORE_EXE`

如路径不同，可在 `main.py` 里修改 `MUSESCORE_EXE_PATHS` 列表。

## 已知限制

1. **指法算法自研版本**：当前准确率不如 MuseScore 内置算法
   - 改进方向：调用 MuseScore 命令行的"自下而上合并谱表 (implode)"，但 MU3 不支持
   - **MU4 有 `--gp-linked` 选项**（已发现但当前未集成）
2. **只支持 4/4 拍号**：其他拍号需扩展 `_split_into_measures`
3. **measure 数限制 64**：超过会被截断，可在 `TabMscxBuilder(num_measures=N)` 调整

## 开发历史

- v3.0（当前）：基于 MuseScore 吉他+六线谱模板 + 智能指法
- v2.0：自研 mscx 生成器（已被替代）
- v1.x：基于 music21 + matplotlib PNG 渲染

## License

MIT
