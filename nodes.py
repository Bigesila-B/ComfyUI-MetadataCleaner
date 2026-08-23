"""ComfyUI 节点：元数据清除（中文界面）。"""
import os

import numpy as np
from PIL import Image

import folder_paths

from . import cleaner

# 扩展名 → 前端视频预览格式（与 VHS VideoHelperSuite 的格式串一致）
VIDEO_FORMATS = {
    ".mp4": "video/h264-mp4", ".mov": "video/h264-mp4", ".m4v": "video/h264-mp4",
    ".mkv": "video/h264-mp4", ".avi": "video/h264-mp4",
    ".webm": "video/webm",
    ".gif": "video/ffmpeg-gif",
}


def next_counter_path(directory: str, prefix: str, ext: str) -> str:
    """生成官方保存节点风格的自增文件名：prefix_00001_.ext"""
    counter = 1
    while os.path.exists(os.path.join(directory, f"{prefix}_{counter:05}_.{ext}")):
        counter += 1
    return os.path.join(directory, f"{prefix}_{counter:05}_.{ext}")


class CleanMetadataSaveImage:
    """保存图像，不写入任何 prompt / workflow / EXIF 等元数据，并在节点上直接显示。"""

    CATEGORY = "元数据清除"
    OUTPUT_NODE = True

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "filename_prefix": ("STRING", {"default": "CleanedImage"}),
                "image_format": (["png", "jpeg", "webp"], {"default": "png"}),
            }
        }

    RETURN_TYPES = ("IMAGE", "STRING")
    RETURN_NAMES = ("图像", "文件路径")
    FUNCTION = "save"

    def save(self, images, filename_prefix, image_format):
        output_dir = folder_paths.get_output_directory()
        ext = image_format
        results = []
        saved_paths = []
        for tensor in images:
            arr = (tensor.cpu().numpy() * 255.0).round().clip(0, 255).astype(np.uint8)
            pil = Image.fromarray(arr)
            path = next_counter_path(output_dir, filename_prefix, ext)
            if image_format == "png":
                pil.save(path, format="PNG")
            elif image_format == "jpeg":
                if arr.shape[-1] == 4:
                    pil = pil.convert("RGB")
                pil.save(path, format="JPEG", quality=95)
            else:
                pil.save(path, format="WEBP", quality=95)
            saved_paths.append(path)
            results.append({
                "filename": os.path.basename(path),
                "subfolder": "",
                "type": "output",
            })
        return {
            "ui": {"images": results},
            "result": (images, "\n".join(saved_paths)),
        }


class CleanMetadataSaveVideo:
    """与官方保存视频节点同款用法：接入 VIDEO，保存为不含元数据的视频。"""

    CATEGORY = "元数据清除"
    OUTPUT_NODE = True

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "video": ("VIDEO", {"tooltip": "要保存的视频（与官方保存视频节点相同的接口）"}),
                "filename_prefix": ("STRING", {"default": "CleanedVideo"}),
                "video_format": (["auto", "mp4", "webm", "gif"], {
                    "default": "auto",
                    "tooltip": "auto：保持原格式，流复制无损清理（推荐）"}),
            }
        }

    RETURN_TYPES = ("VIDEO", "STRING")
    RETURN_NAMES = ("视频", "文件路径")
    FUNCTION = "save_video"

    def save_video(self, video, filename_prefix, video_format="auto"):
        output_dir = folder_paths.get_output_directory()
        tmp_dir = folder_paths.get_temp_directory()
        tmp = cleaner.unique_path(tmp_dir, "mc_export.mp4")
        try:
            video.save_to(tmp)
            ext = video_format
            if video_format == "auto":
                ext = cleaner.detect_container(tmp) or "mp4"
            path = next_counter_path(output_dir, filename_prefix, ext)
            cleaner.convert_video_clean(tmp, path, video_format)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return {
            "ui": {
                "images": [{
                    "filename": os.path.basename(path),
                    "subfolder": "",
                    "type": "output",
                }],
                "animated": (True,),
            },
            "result": (video, path),
        }


class CleanMetadataFile:
    """清除任意输出文件（图片/视频/动图等）中的元数据与工作流信息，并显示清理后的文件。"""

    CATEGORY = "元数据清除"
    OUTPUT_NODE = True

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "file_path": ("STRING", {"default": "", "placeholder": "文件名或完整路径，如 ComfyUI_00001_.png"}),
            }
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("文件路径",)
    FUNCTION = "clean"

    @staticmethod
    def _locate(name: str) -> str:
        name = name.strip().strip('"')
        if not name:
            raise ValueError("请输入文件名或文件路径")
        if os.path.isabs(name) and os.path.isfile(name):
            return name
        base_name = os.path.basename(name)
        for base in (folder_paths.get_output_directory(), folder_paths.get_temp_directory()):
            direct = os.path.join(base, name)
            if os.path.isfile(direct):
                return direct
            for root, _, files in os.walk(base):
                if base_name in files:
                    return os.path.join(root, base_name)
        raise FileNotFoundError(f"未找到文件：{name}（已在 output、temp 目录及其子目录中搜索）")

    def clean(self, file_path):
        src = self._locate(file_path)
        out_dir = os.path.join(folder_paths.get_output_directory(), "cleaned")
        os.makedirs(out_dir, exist_ok=True)
        base, ext = os.path.splitext(os.path.basename(src))
        dst = cleaner.unique_path(out_dir, f"{base}_cleaned{ext}")
        cleaner.clean_file(src, dst)

        ui = {}
        ext_lower = ext.lower()
        if ext_lower in VIDEO_FORMATS:
            ui["gifs"] = [{
                "filename": os.path.basename(dst),
                "subfolder": "cleaned",
                "type": "output",
                "format": VIDEO_FORMATS[ext_lower],
            }]
        elif ext_lower in {".png", ".jpg", ".jpeg", ".webp"}:
            ui["images"] = [{
                "filename": os.path.basename(dst),
                "subfolder": "cleaned",
                "type": "output",
            }]
        return {"ui": ui, "result": (dst,)}


NODE_CLASS_MAPPINGS = {
    "CleanMetadataSaveImage": CleanMetadataSaveImage,
    "CleanMetadataSaveVideo": CleanMetadataSaveVideo,
    "CleanMetadataFile": CleanMetadataFile,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "CleanMetadataSaveImage": "保存图像（去除元数据）",
    "CleanMetadataSaveVideo": "保存视频（去除元数据）",
    "CleanMetadataFile": "清除文件元数据",
}
