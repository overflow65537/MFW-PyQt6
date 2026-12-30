"""Read the execution subset of config.json. No desktop configuration singleton."""

from dataclasses import dataclass, field
from pathlib import Path

from .locks import write_lock
from .repository import JsonConfigRepository


def read_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    return JsonConfigRepository._load_json(path)


def save_preferences(path: Path, data: dict) -> None:
    """An older editor must not undo another process's resource acknowledgement."""
    with write_lock(path):
        security = read_settings(path).get("Security", {})
        key = "acknowledged_resource_runs"
        if key in security:
            data.setdefault("Security", {})[key] = security[key]
        JsonConfigRepository._save_json(path, data)


@dataclass(frozen=True, slots=True)
class CoreSettings:
    language: str = "zh_cn"
    cache_limit_mb: int = 0
    wechat_ocr: str | dict | None = field(default=None, repr=False)
    roi_enabled: bool = True
    preview_fps: int = 30
    enable_gpu: bool = True
    save_draw: bool = False
    telemetry: bool = True
    channel: int = 2

    @classmethod
    def read(cls, workdir: Path):
        data = read_settings(workdir / "config/config.json")
        task = data.get("Task", {})
        language = str(data.get("MainWindow", {}).get("Language", "")).lower()
        languages = {
            "chinese_traditional": "zh_tw",
            "chinese_traditional_tw": "zh_tw",
            "zh_hk": "zh_tw",
            "zh_tw": "zh_tw",
            "english": "en_us",
            "en_us": "en_us",
            "japanese": "ja_jp",
            "ja_jp": "ja_jp",
        }
        return cls(
            language=languages.get(language, "zh_cn"),
            cache_limit_mb=max(
                0, min(4096, int(task.get("reco_image_cache_limit_mb", 0)))
            ),
            wechat_ocr=task.get("wechat_ocr_config", "")
            if task.get("wechat_ocr_enabled") is True
            else None,
            roi_enabled=task.get("monitor_recognition_roi_enabled", True) is True,
            preview_fps=max(1, min(120, int(task.get("monitor_capture_fps", 30)))),
            enable_gpu=task.get("enable_gpu_acceleration", True) is True,
            save_draw=data.get("Compatibility", {}).get("save_screenshot") is True,
            telemetry=data.get("Privacy", {}).get("telemetry_enabled", True) is True,
            channel=data.get("Update", {}).get("resource_update_channel", 2),
        )
