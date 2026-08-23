"""元数据清除核心逻辑（不依赖 ComfyUI，可独立测试）。"""
import os
import shutil
import subprocess

# PNG 中承载文本/元数据的块（prompt、workflow、parameters 均在此类块中）
PNG_DROP_CHUNKS = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

# 图片扩展名（Pillow 字节级处理）
PIL_IMAGE_EXTS = {".png", ".jpg", ".jpeg"}


def clean_png_bytes(data: bytes) -> bytes:
    """删除 PNG 中所有文本/EXIF 块，图像数据原样保留（完全无损）。"""
    if data[:8] != PNG_MAGIC:
        raise ValueError("不是有效的 PNG 文件")
    out = [PNG_MAGIC]
    pos = 8
    n = len(data)
    while pos + 12 <= n:
        length = int.from_bytes(data[pos:pos + 4], "big")
        chunk_end = pos + 12 + length
        if chunk_end > n:
            break  # 文件截断，剩余原样保留
        ctype = data[pos + 4:pos + 8]
        if ctype not in PNG_DROP_CHUNKS:
            out.append(data[pos:chunk_end])
        pos = chunk_end
    if pos < n:
        out.append(data[pos:])
    return b"".join(out)


def clean_jpeg_bytes(data: bytes) -> bytes:
    """删除 JPEG 中 APP1(EXIF/XMP)/APPn/COM 段，图像数据原样保留（完全无损）。"""
    if data[:2] != b"\xff\xd8":
        raise ValueError("不是有效的 JPEG 文件")
    out = bytearray(b"\xff\xd8")
    pos = 2
    n = len(data)
    while pos + 4 < n:
        if data[pos] != 0xFF:
            # 非标记对齐（异常文件），剩余原样保留
            out.extend(data[pos:])
            pos = n
            break
        marker = data[pos + 1]
        if marker == 0xFF:  # 填充字节
            pos += 1
            continue
        if marker == 0xDA or marker == 0xD9:
            # SOS 及之后的熵编码数据全部保留
            out.extend(data[pos:])
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            out.extend(data[pos:pos + 2])
            pos += 2
            continue
        seg_len = int.from_bytes(data[pos + 2:pos + 4], "big")
        if seg_len < 2:
            out.extend(data[pos:])
            break
        # 删除 APPn（EXIF/XMP/ICC外的附属信息）与 COM 注释段
        if not (0xE0 <= marker <= 0xEF or marker == 0xFE):
            out.extend(data[pos:pos + 2 + seg_len])
        pos += 2 + seg_len
    return bytes(out)


_ffmpeg_cap_cache = {}


def _ffmpeg_candidates():
    """按优先级返回 ffmpeg 候选列表：系统 PATH → ComfyUI 根目录 → imageio-ffmpeg。"""
    cands = []
    exe = shutil.which("ffmpeg")
    if exe:
        cands.append(exe)
    try:
        import folder_paths
        for p in (os.path.join(os.path.dirname(folder_paths.base_path), "ffmpeg.exe"),
                  os.path.join(folder_paths.base_path, "ffmpeg.exe")):
            if os.path.isfile(p):
                cands.append(p)
    except Exception:
        pass
    try:
        import imageio_ffmpeg
        cands.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    seen = set()
    out = []
    for c in cands:
        key = os.path.normcase(os.path.normpath(c))
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def _ffmpeg_has(ffmpeg, kind, name):
    """检测 ffmpeg 是否支持指定 demuxer/encoder（结果缓存）。"""
    key = (ffmpeg, kind, name)
    if key not in _ffmpeg_cap_cache:
        try:
            flag = "-demuxers" if kind == "demuxer" else "-encoders"
            r = subprocess.run([ffmpeg, "-hide_banner", flag],
                               capture_output=True, text=True, timeout=30)
            _ffmpeg_cap_cache[key] = name in r.stdout
        except Exception:
            _ffmpeg_cap_cache[key] = False
    return _ffmpeg_cap_cache[key]


def find_ffmpeg(needs=()):
    """查找第一个满足全部能力需求的 ffmpeg；needs 为 (类型, 名称) 元组，如 ("encoder", "libx264")。"""
    for c in _ffmpeg_candidates():
        if all(_ffmpeg_has(c, kind, name) for kind, name in needs):
            return c
    return None


def clean_with_ffmpeg(src: str, dst: str):
    """用 ffmpeg 流复制去除视频/动图等文件的元数据（不重新编码，无损）。"""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "未找到 ffmpeg，无法处理该格式。请安装 ffmpeg（放入系统 PATH 或 "
            "ComfyUI 根目录），或将文件转为 PNG/JPEG 后再处理。"
        )
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-fflags", "+bitexact",
        "-i", src,
        "-map", "0", "-dn",
        "-map_metadata", "-1",
        "-map_metadata:s:v", "-1",
        "-map_metadata:s:a", "-1",
        "-c", "copy",
        "-fflags", "+bitexact",
        "-flags:v", "+bitexact",
        "-flags:a", "+bitexact",
        dst,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.isfile(dst):
        msg = (result.stderr or "").strip().splitlines()
        raise RuntimeError("ffmpeg 处理失败: " + (msg[-1] if msg else "未知错误"))
    # 删除 ffmpeg 可能生成的空文件残留
    if os.path.getsize(dst) == 0:
        os.remove(dst)
        raise RuntimeError("ffmpeg 输出为空文件")


def detect_container(path: str):
    """探测视频文件容器格式，返回扩展名（mp4/webm/gif），失败时返回 None。"""
    try:
        import av
        with av.open(path) as container:
            name = container.format.name or ""
    except Exception:
        return None
    if "webm" in name or "matroska" in name:
        return "webm"
    if "gif" in name:
        return "gif"
    return "mp4"


def convert_video_clean(src: str, dst: str, vformat: str = "auto"):
    """清除视频全部元数据。auto/mp4 为流复制（无损不重编码），webm/gif 需转码。"""
    if vformat in ("auto", "mp4"):
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("未找到 ffmpeg，无法处理视频。请将完整版 ffmpeg.exe 放入系统 PATH 或 ComfyUI 根目录。")
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", src,
               "-map", "0", "-dn",
               "-map_metadata", "-1", "-map_metadata:s:v", "-1", "-map_metadata:s:a", "-1",
               "-c", "copy",
               "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
        if dst.lower().endswith((".mp4", ".mov", ".m4v")):
            cmd += ["-movflags", "+faststart"]
    elif vformat == "webm":
        ffmpeg = find_ffmpeg([("encoder", "libvpx-vp9"), ("encoder", "libopus")])
        if not ffmpeg:
            raise RuntimeError("未找到支持 libvpx-vp9/libopus 的 ffmpeg，无法导出 WebM。")
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", src,
               "-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0",
               "-deadline", "realtime", "-cpu-used", "5",
               "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-pix_fmt", "yuv420p",
               "-c:a", "libopus", "-b:a", "128k",
               "-map_metadata", "-1", "-map_metadata:s:v", "-1", "-map_metadata:s:a", "-1",
               "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
    else:  # gif
        ffmpeg = find_ffmpeg([("encoder", "gif")])
        if not ffmpeg:
            raise RuntimeError("未找到支持 gif 编码的 ffmpeg，无法导出 GIF。")
        cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", src,
               "-vf", "split[a][b];[a]palettegen=max_colors=256[p];[b][p]paletteuse=dither=bayer",
               "-loop", "0", "-an",
               "-map_metadata", "-1", "-map_metadata:s:v", "-1",
               "-fflags", "+bitexact", "-flags:v", "+bitexact"]
    cmd.append(dst)
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not os.path.isfile(dst) or os.path.getsize(dst) == 0:
        if os.path.isfile(dst):
            os.remove(dst)
        msg = (result.stderr or "").strip().splitlines()
        raise RuntimeError("ffmpeg 处理失败: " + (msg[-1] if msg else "未知错误"))


def unique_path(directory: str, filename: str) -> str:
    """在目录中生成不冲突的文件路径（同名时追加 _1、_2 …）。"""
    base, ext = os.path.splitext(filename)
    path = os.path.join(directory, filename)
    i = 1
    while os.path.exists(path):
        path = os.path.join(directory, f"{base}_{i}{ext}")
        i += 1
    return path


def clean_file(src: str, dst: str):
    """按扩展名分流：PNG/JPEG 走字节级清理，其余走 ffmpeg 流复制。"""
    ext = os.path.splitext(src)[1].lower()
    if ext in PIL_IMAGE_EXTS:
        with open(src, "rb") as f:
            data = f.read()
        cleaned = clean_png_bytes(data) if ext == ".png" else clean_jpeg_bytes(data)
        with open(dst, "wb") as f:
            f.write(cleaned)
    else:
        clean_with_ffmpeg(src, dst)
