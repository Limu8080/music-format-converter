"""
MusicFormatConverter - Python 后端 (基于 MuseScore 模板 + 智能指法)

核心流程：
1. 上传 MIDI 文件
2. music21 解析 MIDI -> 音符列表
3. TabMscxBuilder 用 MuseScore 吉他模板生成 mscx (含五线谱+六线谱)
4. MuseScore 命令行转 PDF / PNG
5. 返回下载链接
"""
import os
import sys
import uuid
import subprocess
import shutil
from datetime import datetime
from typing import List

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

# 支持从任何目录启动：自动把可能包含 tab_mscx_builder.py 的目录加进 sys.path
_this_dir = os.path.dirname(os.path.abspath(__file__))
for _cand in (
    _this_dir,                              # python-backend/
    os.path.dirname(_this_dir),             # MusicFormatConverter/
    os.path.dirname(os.path.dirname(_this_dir)),  # 项目根目录
):
    if _cand not in sys.path:
        sys.path.insert(0, _cand)

# 核心转换器
from tab_mscx_builder import TabMscxBuilder

# ==================== 应用配置 ====================
app = FastAPI(
    title="MusicFormatConverter API",
    version="3.0.0",
    description="MIDI文件转乐谱格式转换器（基于 MuseScore 模板 + 智能指法）"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 目录（相对 main.py 所在目录 = python-backend）
BACKEND_DIR = _this_dir
UPLOAD_DIR = os.path.join(BACKEND_DIR, "uploads")
OUTPUT_DIR = os.path.join(BACKEND_DIR, "outputs")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

# MuseScore 路径
MUSESCORE_EXE_PATHS = [
    r"D:\WindowsApps\64051MuseScoreBVBA.MuseScoreNotationSoftware_3.3.4.0_x64__pz631wrhsw9tj\bin\MuseScore3.exe",
    r"D:\xiaz\musescore4\bin\MuseScore4.exe",
    r"C:\Program Files\MuseScore 3\bin\MuseScore3.exe",
    r"C:\Program Files (x86)\MuseScore 3\bin\MuseScore3.exe",
    r"C:\Program Files\MuseScore\bin\MuseScore.exe",
]
MUSESCORE_TEMPLATE = r"D:\WindowsApps\64051MuseScoreBVBA.MuseScoreNotationSoftware_3.3.4.0_x64__pz631wrhsw9tj\templates\04-Solo\02-Guitar_+_Tablature.mscx"

# 缓存
_musescore_exe_cache = None


# ==================== 辅助函数 ====================
def find_musescore() -> str:
    """查找 MuseScore 可执行文件"""
    global _musescore_exe_cache
    if _musescore_exe_cache and os.path.exists(_musescore_exe_cache):
        return _musescore_exe_cache

    # 优先用环境变量
    env_exe = os.environ.get("MUSESCORE_EXE", "").strip()
    if env_exe and os.path.exists(env_exe):
        _musescore_exe_cache = env_exe
        return env_exe

    for p in MUSESCORE_EXE_PATHS:
        if os.path.exists(p):
            _musescore_exe_cache = p
            return p

    windowsapps = r"D:\WindowsApps"
    if os.path.exists(windowsapps):
        try:
            for item in os.listdir(windowsapps):
                if "musescore" in item.lower():
                    for sub in ["bin", "MuseScore 3", "MuseScore"]:
                        exe = os.path.join(windowsapps, item, sub, "MuseScore3.exe")
                        if os.path.exists(exe):
                            _musescore_exe_cache = exe
                            return exe
        except Exception:
            pass
    return ""


def parse_midi_to_notes(midi_path: str) -> List[dict]:
    """用 music21 解析 MIDI，返回 notes 列表"""
    try:
        from music21 import converter
        score = converter.parse(midi_path)
    except ImportError:
        raise HTTPException(status_code=500, detail="music21 未安装")

    notes = []
    for element in score.flatten().notesAndRests:
        if element.isNote:
            notes.append({
                'pitches': [element.pitch.midi],
                'duration': element.duration.quarterLength
            })
        elif element.isChord:
            notes.append({
                'pitches': [p.midi for p in element.pitches],
                'duration': element.duration.quarterLength
            })
        elif element.isRest:
            notes.append({
                'pitches': [],
                'duration': element.duration.quarterLength,
                'is_rest': True
            })
    return notes


def call_musescore(input_path: str, output_path: str, timeout: int = 60) -> bool:
    """调用 MuseScore 命令行转换文件"""
    exe = find_musescore()
    if not exe:
        raise HTTPException(status_code=500, detail="MuseScore3 未找到")

    if not os.path.exists(input_path):
        raise HTTPException(status_code=500, detail=f"输入文件不存在: {input_path}")

    cmd = [exe, input_path, "-o", output_path]
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        if os.path.exists(output_path):
            return True
        err = r.stderr.decode('utf-8', errors='ignore')[:200] if r.stderr else "未知错误"
        raise HTTPException(status_code=500, detail=f"MuseScore 转换失败: {err}")
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=500, detail="MuseScore 转换超时")


# ==================== API 路由 ====================
FRONTEND_HTML = os.path.join(os.path.dirname(BACKEND_DIR), "vue-frontend", "index.html")


@app.get("/")
async def root():
    """返回前端页面 index.html（如果存在），否则返回 JSON API 信息"""
    if os.path.exists(FRONTEND_HTML):
        return FileResponse(FRONTEND_HTML, media_type="text/html")
    return {
        "message": "MusicFormatConverter API v3.0",
        "version": "3.0.0",
        "endpoints": ["/health", "/find-musescore", "/convert-guitar", "/convert", "/download/{file_id}"]
    }


@app.get("/index.html")
async def index_page():
    if os.path.exists(FRONTEND_HTML):
        return FileResponse(FRONTEND_HTML, media_type="text/html")
    return {"error": "Frontend not found"}


@app.get("/api")
async def api_info():
    return {
        "message": "MusicFormatConverter API v3.0",
        "version": "3.0.0",
        "endpoints": ["/health", "/find-musescore", "/convert-guitar", "/convert", "/download/{file_id}"]
    }


@app.get("/health")
async def health():
    exe = find_musescore()
    return {
        "status": "ok",
        "timestamp": datetime.now().isoformat(),
        "musescore_found": bool(exe),
        "musescore_path": exe,
        "template_exists": os.path.exists(MUSESCORE_TEMPLATE)
    }


@app.get("/find-musescore")
async def find_musescore_api():
    exe = find_musescore()
    return {
        "available": bool(exe),
        "path": exe,
        "message": "已找到 MuseScore3" if exe else "未找到 MuseScore3"
    }


@app.post("/convert-guitar")
async def convert_to_guitar_tab(
    file: UploadFile = File(...),
    max_fret_span: int = 5,
    target_format: str = "pdf"
):
    """将 MIDI 转换为吉他六线谱（五线谱+六线谱双 staff）"""
    if not (file.filename.endswith('.mid') or file.filename.endswith('.midi')):
        raise HTTPException(status_code=400, detail="只支持 MIDI 文件")

    if target_format not in ("pdf", "png", "mscx"):
        raise HTTPException(status_code=400, detail="target_format 必须是 pdf, png, mscx")

    file_id = str(uuid.uuid4())
    midi_path = os.path.join(UPLOAD_DIR, f"{file_id}.mid")
    content = await file.read()
    with open(midi_path, "wb") as f:
        f.write(content)

    try:
        notes = parse_midi_to_notes(midi_path)
        if not notes:
            raise HTTPException(status_code=400, detail="MIDI 文件没有音符")

        if not os.path.exists(MUSESCORE_TEMPLATE):
            raise HTTPException(status_code=500, detail=f"模板不存在: {MUSESCORE_TEMPLATE}")

        mscx_path = os.path.join(OUTPUT_DIR, f"{file_id}.mscx")
        builder = TabMscxBuilder(MUSESCORE_TEMPLATE, num_measures=64)
        if not builder.build(notes, mscx_path):
            raise HTTPException(status_code=500, detail="mscx 生成失败")

        formats_available = ["mscx"]

        if target_format in ("pdf", "png"):
            output_path = os.path.join(OUTPUT_DIR, f"{file_id}.{target_format}")
            call_musescore(mscx_path, output_path)
            formats_available.append(target_format)

        return {
            "success": True,
            "message": "六线谱转换成功",
            "file_id": file_id,
            "note_count": sum(1 for n in notes if n.get('pitches')),
            "max_fret_span": max_fret_span,
            "formats_available": formats_available,
            "download_url": f"/download/{file_id}"
        }

    finally:
        if os.path.exists(midi_path):
            try:
                os.remove(midi_path)
            except Exception:
                pass


@app.post("/convert")
async def convert_midi(
    file: UploadFile = File(...),
    target_format: str = "pdf"
):
    """标准 MIDI -> 五线谱（不带六线谱）"""
    if not (file.filename.endswith('.mid') or file.filename.endswith('.midi')):
        raise HTTPException(status_code=400, detail="只支持 MIDI 文件")

    if target_format not in ("pdf", "png", "mscx", "musicxml"):
        raise HTTPException(status_code=400, detail="target_format 必须是 pdf, png, mscx, musicxml")

    file_id = str(uuid.uuid4())
    midi_path = os.path.join(UPLOAD_DIR, f"{file_id}.mid")
    content = await file.read()
    with open(midi_path, "wb") as f:
        f.write(content)

    try:
        output_path = os.path.join(OUTPUT_DIR, f"{file_id}.{target_format}")
        call_musescore(midi_path, output_path)
        return {
            "success": True,
            "message": f"转换成功 ({target_format})",
            "file_id": file_id,
            "format": target_format,
            "download_url": f"/download/{file_id}?format={target_format}"
        }
    finally:
        if os.path.exists(midi_path):
            try:
                os.remove(midi_path)
            except Exception:
                pass


@app.get("/download/{file_id}")
async def download_file(file_id: str, format: str = ""):
    """下载转换结果"""
    if format:
        file_path = os.path.join(OUTPUT_DIR, f"{file_id}.{format}")
        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail=f"文件不存在: {file_id}.{format}")
        return FileResponse(file_path, filename=f"converted.{format}")

    for ext in ["pdf", "png", "mscx", "musicxml"]:
        file_path = os.path.join(OUTPUT_DIR, f"{file_id}.{ext}")
        if os.path.exists(file_path):
            mime = {
                "pdf": "application/pdf",
                "png": "image/png",
                "mscx": "application/vnd.recordare.musicxml+xml",
                "musicxml": "application/vnd.recordare.musicxml+xml",
            }.get(ext, "application/octet-stream")
            return FileResponse(file_path, media_type=mime, filename=f"converted.{ext}")

    raise HTTPException(status_code=404, detail="文件不存在或已过期")


@app.delete("/cleanup/{file_id}")
async def cleanup_file(file_id: str):
    cleaned = []
    for ext in ["pdf", "png", "mscx", "musicxml", "mid", "midi"]:
        p = os.path.join(OUTPUT_DIR, f"{file_id}.{ext}")
        if os.path.exists(p):
            try:
                os.remove(p)
                cleaned.append(f"{file_id}.{ext}")
            except Exception:
                pass
    p = os.path.join(UPLOAD_DIR, f"{file_id}.mid")
    if os.path.exists(p):
        try:
            os.remove(p)
            cleaned.append(f"{file_id}.mid")
        except Exception:
            pass
    return {"success": True, "cleaned_files": cleaned}


# ==================== 启动 ====================
if __name__ == "__main__":
    import uvicorn
    print("=" * 50)
    print("MusicFormatConverter API v3.0")
    print("基于 MuseScore 模板 + 智能指法")
    print("=" * 50)
    print(f"API 地址: http://localhost:8001")
    print(f"文档地址: http://localhost:8001/docs")
    print(f"MuseScore: {find_musescore() or '未找到!'}")
    print(f"模板: {MUSESCORE_TEMPLATE}")
    print("=" * 50)
    uvicorn.run(app, host="0.0.0.0", port=8001)
