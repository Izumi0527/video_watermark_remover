"""代码审查修复与夜间主题对比度的定向单元测试。"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from app.config.preferences.storage import PreferencesStorage
from app.config.preferences.validator import PreferencesValidator
from app.config.styles.colors import THEME_COLORS
from app.config.styles.sections.combobox import combobox_styles
from app.config.styles.sections.spinbox import spinbox_styles
from app.config.validators import ConfigValidator
from app.core.audio.audio_extractor import AudioExtractor
from app.core.audio.ffmpeg_detector import FFmpegDetector
from app.utils.metrics import ProcessingMetrics


def _relative_luminance(hex_color: str) -> float:
    color = hex_color.lstrip("#")
    r, g, b = (int(color[i : i + 2], 16) / 255.0 for i in (0, 2, 4))

    def _linearize(channel: float) -> float:
        return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4

    return 0.2126 * _linearize(r) + 0.7152 * _linearize(g) + 0.0722 * _linearize(b)


def _contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = (l1, l2) if l1 >= l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


def test_dark_theme_wcag_contrast_ratios() -> None:
    dark = THEME_COLORS["dark"]
    pairs = [
        ("text_primary", "background"),
        ("text_primary", "surface"),
        ("text_primary", "card"),
        ("text_secondary", "background"),
        ("text_secondary", "surface"),
        ("text_secondary", "card"),
        ("accent_text", "surface"),
        ("warning_dark", "warning_light"),
        ("on_primary", "primary"),
    ]
    for fg_key, bg_key in pairs:
        ratio = _contrast_ratio(dark[fg_key], dark[bg_key])
        assert ratio >= 4.5 or (fg_key == "on_primary" and ratio >= 3.5), (
            f"dark.{fg_key} ({dark[fg_key]}) on dark.{bg_key} ({dark[bg_key]}) "
            f"contrast={ratio:.2f} too low"
        )


def test_combobox_and_spinbox_arrows_use_local_svg_icons() -> None:
    dark_combo = combobox_styles(THEME_COLORS["dark"])
    light_combo = combobox_styles(THEME_COLORS["light"])
    dark_spin = spinbox_styles(THEME_COLORS["dark"])
    light_spin = spinbox_styles(THEME_COLORS["light"])

    for css in (dark_combo, light_combo, dark_spin, light_spin):
        assert "data:image/svg+xml" not in css
        urls = re.findall(r'url\("([^"]+\.svg)"\)', css)
        assert urls
        for url in urls:
            assert Path(url).exists(), f"Missing icon asset: {url}"

    assert "chevron_down_dark.svg" in dark_combo
    assert "chevron_down_light.svg" in light_combo
    assert "chevron_up_dark.svg" in dark_spin
    assert "chevron_down_dark.svg" in dark_spin
    assert "chevron_up_light.svg" in light_spin
    assert "chevron_down_light.svg" in light_spin
    assert f"selection-color: {THEME_COLORS['dark']['on_primary']};" in dark_combo
    assert (
        re.search(
            rf"(?<!background-)color:\s*{re.escape(THEME_COLORS['dark']['surface'])};",
            dark_combo,
        )
        is None
    )


def test_ai_params_builder_defaults_disable_harmful_preprocess_and_use_025(monkeypatch) -> None:
    from app.ui.utils.ai_params_builder import AIParamsBuilder

    class _DummyPrefs:
        def get_preference(self, _section, _key, default=None):
            return default

    builder = AIParamsBuilder()
    monkeypatch.setattr(builder, "_is_cuda_available", lambda: False)
    params = builder.build_from_ui(
        preferences=_DummyPrefs(),
        advanced_params={},
        manual_selections=None,
        input_file_path="demo.mp4",
    )

    assert params["conf_threshold"] == 0.25
    assert params["enable_blur_preprocess"] is False
    assert params["enable_denoise_preprocess"] is False


def test_ai_handler_preprocessing_does_not_pollute_inpainting_or_clean_output(monkeypatch) -> None:
    from tests.unit.test_dynamic_watermark_tracking import _load_test_targets

    ai_handler_cls, _ = _load_test_targets(monkeypatch)
    import sys

    ai_handler_mod = sys.modules[ai_handler_cls.__module__]
    monkeypatch.setattr(
        ai_handler_mod,
        "apply_preprocessing",
        lambda frame, **_kwargs: np.full_like(frame, 42),
    )

    handler = ai_handler_cls.__new__(ai_handler_cls)
    handler.enable_blur_preprocess = True
    handler.enable_denoise_preprocess = False
    handler.enable_sharp_preprocess = False
    handler.enable_smooth_postprocess = False
    handler.enable_blend_postprocess = False
    handler.enable_enhance_postprocess = False
    handler.enable_mask_shrink = False
    handler.mask_shrink_pixels = 0
    handler.enable_mask_tracking = False
    handler.quality_level = 3
    handler.inpaint_radius = 3
    handler.requested_inpainting_backend = "opencv"
    handler.inpainting_algorithm = "auto"
    handler.gpu_inpainting_fallback_reason = None
    handler.configured_inpainting_model_path = None
    handler.configured_inpainting_asset_ref = None
    handler.loaded_inpainting_model_path = None
    handler.loaded_inpainting_asset_ref = None
    handler.last_inpainting_method_used = None
    handler.last_inpainting_backend = None
    handler.device = "cpu"
    handler.logger = MagicMock()
    handler._mask_tracking_next_frame_index = 0
    handler._reset_runtime_trace_fields = lambda: None
    handler._derive_requested_inpainting_backend = lambda: "opencv"

    raw_frame = np.zeros((32, 32, 3), dtype=np.uint8)
    raw_frame[16, 16] = (255, 255, 255)
    seen_detect_frames: list[np.ndarray] = []
    seen_inpaint_frames: list[np.ndarray] = []

    def _fake_resolve(frame, *_args, **_kwargs):
        seen_detect_frames.append(frame)
        return None, None

    handler._resolve_mask = _fake_resolve
    out_clean, _ = handler._process_frame_internal(raw_frame, {"auto_detect": True})
    assert len(seen_detect_frames) == 1
    assert not np.array_equal(seen_detect_frames[0], raw_frame)
    assert np.array_equal(out_clean, raw_frame)

    def _fake_resolve_with_mask(frame, *_args, **_kwargs):
        mask = np.zeros((32, 32), dtype=np.uint8)
        mask[10:20, 10:20] = 255
        return mask, None

    def _fake_inpaint(frame, mask):
        seen_inpaint_frames.append(frame)
        return frame

    handler._resolve_mask = _fake_resolve_with_mask
    handler.inpaint_frame = _fake_inpaint
    handler._process_frame_internal(raw_frame, {"auto_detect": True})
    assert len(seen_inpaint_frames) == 1
    assert np.array_equal(seen_inpaint_frames[0], raw_frame)


def test_yolo_detector_uses_fp16_on_cuda_and_falls_back_on_runtime_error() -> None:
    from app.core.ai.yolo_detector import YOLOWatermarkDetector

    detector = YOLOWatermarkDetector.__new__(YOLOWatermarkDetector)
    detector.device = "cuda"
    detector.conf_threshold = 0.25
    detector.iou_threshold = 0.45
    detector._use_half = True
    detector.logger = MagicMock()

    calls: list[dict] = []

    def _fake_model(inputs, **kwargs):
        calls.append(dict(kwargs))
        if kwargs.get("half") is True:
            raise RuntimeError("half unsupported")
        return ["ok"]

    detector.model = _fake_model
    result = detector._run_model_inference(np.zeros((16, 16, 3), dtype=np.uint8))

    assert result == ["ok"]
    assert detector._use_half is False
    assert calls[0].get("half") is True
    assert "half" not in calls[1]


def test_ffmpeg_detector_get_ffprobe_path_preserves_parent_dir() -> None:
    detector = FFmpegDetector.__new__(FFmpegDetector)
    detector.config = None
    detector.logger = MagicMock()
    detector.ffmpeg_path = r"C:\ffmpeg\bin\ffmpeg.exe"

    seen_paths: list[str] = []

    def _fake_test(path: str, exe_name: str) -> bool:
        seen_paths.append(path)
        return True

    detector._test_executable = _fake_test  # type: ignore[method-assign]
    result = detector.get_ffprobe_path()

    assert result is not None
    assert "ffprobe" in Path(result).name.lower()
    assert "ffmpeg" in Path(result).parent.as_posix().lower()
    assert seen_paths


def test_audio_extractor_segment_uses_ss_and_t_and_unique_temp_paths(tmp_path: Path) -> None:
    detector = MagicMock()
    detector.is_available.return_value = True
    detector.get_ffmpeg_path.return_value = "ffmpeg"

    extractor = AudioExtractor(detector)
    path1 = extractor._generate_temp_audio_path("aac")
    path2 = extractor._generate_temp_audio_path("aac")
    assert path1 != path2

    captured_cmds: list[list[str]] = []
    out_file = tmp_path / "segment.aac"

    def _fake_run(cmd, **kwargs):
        captured_cmds.append(list(cmd))
        out_file.write_bytes(b"audio")
        res = MagicMock()
        res.returncode = 0
        res.stderr = ""
        return res

    with patch("app.core.audio.audio_extractor.subprocess.run", side_effect=_fake_run):
        result = extractor.extract_audio_segment(
            "input.mp4", start_time=12.5, duration=5.0, output_path=str(out_file)
        )

    assert result == str(out_file)
    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert "-ss" in cmd and "12.5" in cmd
    assert "-t" in cmd and "5.0" in cmd


def test_processing_metrics_failed_frames_and_reentrant_callback() -> None:
    metrics = ProcessingMetrics()
    metrics.start_session(total_frames=2)

    callback_done = threading.Event()
    observed_stats = []

    def _reentrant_cb(stats) -> None:
        # 若仍在锁内调用回调，这里会直接死锁
        queried = metrics.get_stats()
        observed_stats.append((stats.failed_frames, queried.processed_frames))
        callback_done.set()

    metrics.register_progress_callback(_reentrant_cb)
    metrics.start_frame(0)
    metrics.end_frame(success=False)

    assert callback_done.wait(timeout=2.0), "callback deadlocked or was not invoked"
    assert observed_stats == [(1, 1)]
    assert metrics.get_stats().failed_frames == 1


def test_preferences_storage_rejects_non_dict_and_saves_atomically(tmp_path: Path) -> None:
    storage = PreferencesStorage(config_dir=str(tmp_path))
    storage.preferences_file.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")

    loaded = storage.load_preferences()
    assert isinstance(loaded, dict)
    assert "ui" in loaded

    assert storage.save_preferences({"ui": {"theme": "dark"}}) is True
    saved = json.loads(storage.preferences_file.read_text(encoding="utf-8"))
    assert saved == {"ui": {"theme": "dark"}}
    assert not list(tmp_path.glob("*.tmp"))


def test_validators_reject_bool_and_non_finite_float() -> None:
    prefs_validator = PreferencesValidator()
    assert prefs_validator._validate_advanced("max_threads", True) is False
    assert prefs_validator._validate_advanced_params("gpu_memory_limit_mb", True) is False
    assert (
        prefs_validator._validate_advanced_params(
            "mask_tracking_motion_iou_threshold", float("nan")
        )
        is False
    )
    assert prefs_validator._validate_processing("detection_sensitivity", float("nan")) is False
    assert prefs_validator._validate_processing("detection_sensitivity", True) is False

    cfg_validator = ConfigValidator()
    assert cfg_validator.validate("conf_threshold", float("nan"), fallback=0.25) == 0.25
    assert cfg_validator.validate("conf_threshold", float("inf"), fallback=0.25) == 0.25
    assert cfg_validator.validate("conf_threshold", True, fallback=0.25) == 0.25


def test_log_panel_filters_entries_by_selected_level(qtbot) -> None:
    from app.ui.components.log_panel import LogPanel

    panel = LogPanel()
    qtbot.addWidget(panel)

    panel.log_level_combo.setCurrentText("INFO")
    panel._add_log_message("DEBUG", "debug-msg")
    panel._add_log_message("INFO", "info-msg")
    panel._add_log_message("WARNING", "warn-msg")
    panel._add_log_message("ERROR", "error-msg")

    text_info = panel.log_text_edit.toPlainText()
    assert "debug-msg" not in text_info
    assert "info-msg" in text_info
    assert "warn-msg" in text_info
    assert "error-msg" in text_info

    panel.log_level_combo.setCurrentText("WARNING")
    text_warn = panel.log_text_edit.toPlainText()
    assert "info-msg" not in text_warn
    assert "warn-msg" in text_warn
    assert "error-msg" in text_warn

    panel.log_level_combo.setCurrentText("ERROR")
    text_error = panel.log_text_edit.toPlainText()
    assert "warn-msg" not in text_error
    assert "error-msg" in text_error


def test_mask_refiner_roi_and_vectorized_gap_fill_fast_and_exact() -> None:
    import time

    from app.core.ai.mask_refiner import MaskRefiner

    mask = np.zeros((720, 1280), dtype=np.uint8)
    # 左侧矩形水印中间留 2px 垂直裂缝
    mask[40:100, 40:80] = 255
    mask[40:100, 82:120] = 255
    # 右侧矩形水印内部留 20x20 稳定空洞
    mask[200:260, 200:260] = 255
    mask[220:240, 220:240] = 0

    refiner = MaskRefiner(profile="complex_logo", close_kernel=7)
    start = time.perf_counter()
    refined = refiner.refine(mask, frame_shape=(720, 1280, 3))
    elapsed = time.perf_counter() - start

    assert refined is not None
    assert refined.shape == (720, 1280)
    assert elapsed < 0.1, f"MaskRefiner.refine took too long: {elapsed:.4f}s"
    # 2px 裂缝应被桥接
    assert np.all(refined[50:90, 80:82] == 255)
    # 内部 20x20 空洞中心应保持 0
    assert refined[230, 230] == 0
    # 远离水印的区域应保持 0
    assert not np.any(refined[500:, 700:])


def test_yolo_detector_fp16_cuda_index_and_does_not_swallow_oom() -> None:
    import pytest

    from app.core.ai.yolo_detector import YOLOWatermarkDetector

    detector = YOLOWatermarkDetector.__new__(YOLOWatermarkDetector)
    detector.device = "cuda:0"
    detector.conf_threshold = 0.25
    detector.iou_threshold = 0.45
    detector._use_half = str(detector.device).startswith("cuda")
    detector.logger = MagicMock()
    assert detector._use_half is True

    def _oom_model(_inputs, **_kwargs):
        raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")

    detector.model = _oom_model
    with pytest.raises(RuntimeError, match="out of memory"):
        detector._run_model_inference(np.zeros((16, 16, 3), dtype=np.uint8))

    # OOM 不应触发 FP32 降级，避免进一步加重显存压力
    assert detector._use_half is True


def test_temporal_mask_stabilizer_suppresses_fp_bridges_gap_and_unions_overlap() -> None:
    from app.core.ai.temporal_mask_stabilizer import TemporalMaskStabilizer

    h, w = 120, 160
    base = np.zeros((h, w), dtype=np.uint8)
    base[10:40, 10:60] = 255

    shrunk = np.zeros((h, w), dtype=np.uint8)
    shrunk[10:30, 10:55] = 255

    transient_fp = base.copy()
    transient_fp[85:105, 110:140] = 255

    empty = np.zeros((h, w), dtype=np.uint8)

    stabilizer = TemporalMaskStabilizer(window=2, max_gap=4)
    batch1 = [base.copy(), base.copy(), transient_fp, empty.copy(), empty.copy(), shrunk.copy()]
    out1 = stabilizer.stabilize_batch(batch1)

    # 1) 严格内部帧的孤立瞬态误检应被移除
    assert not np.any(out1[2][85:105, 110:140])
    # 2) 短时 2 帧空缺应被桥接
    assert np.any(out1[3][10:40, 10:60])
    assert np.any(out1[4][10:40, 10:60])
    # 3) 收缩框应被邻帧局部包络并集补回底部高度
    assert np.all(out1[5][30:40, 10:55] == 255)

    # 4) 跨批边界无缝衔接（第 2 批首帧空缺也能由上一批尾部缓存 + 本批后帧桥接）
    batch2 = [empty.copy(), base.copy(), base.copy(), base.copy()]
    out2 = stabilizer.stabilize_batch(batch2)
    assert np.any(out2[0][10:40, 10:60])


def test_postprocess_smooth_edges_does_not_leak_original_inside_mask() -> None:
    from app.core.ai.image_processor import postprocess_smooth_edges

    original = np.zeros((64, 64, 3), dtype=np.uint8)
    processed = np.full((64, 64, 3), 200, dtype=np.uint8)
    mask = np.zeros((64, 64), dtype=np.uint8)
    mask[16:48, 16:48] = 255

    result = postprocess_smooth_edges(original, processed, mask, blur_radius=5, feather_amount=3)

    # 原始 mask 内部必须 100% 保留修复像素，不允许反渗原图水印
    assert np.all(result[16:48, 16:48] == 200)
    # 远离 mask 的区域保持原图
    assert np.all(result[0:4, 0:4] == 0)


def test_resolve_ffmpeg_reencode_args_maps_quality_and_compatibility() -> None:
    from app.core.video.output_strategy import resolve_ffmpeg_reencode_args

    mp4_default = resolve_ffmpeg_reencode_args("out.mp4")
    assert "-crf" in mp4_default and mp4_default[mp4_default.index("-crf") + 1] == "17"
    assert "-pix_fmt" in mp4_default and "yuv420p" in mp4_default
    assert "-movflags" in mp4_default and "+faststart" in mp4_default

    mp4_mid = resolve_ffmpeg_reencode_args("out.mp4", compression_quality=50)
    assert int(mp4_mid[mp4_mid.index("-crf") + 1]) > int(mp4_default[mp4_default.index("-crf") + 1])

    avi_args = resolve_ffmpeg_reencode_args("out.avi", compression_quality=95)
    assert avi_args[0] == "-q:v"

    webm_args = resolve_ffmpeg_reencode_args("out.webm", compression_quality=95)
    assert "-crf" in webm_args and "-b:v" in webm_args


def test_selectable_image_label_respects_rgb_default_and_bgr_flag(qtbot) -> None:
    from app.ui.widgets.selectable_image_label import SelectableImageLabel

    label = SelectableImageLabel()
    qtbot.addWidget(label)

    # 纯红 RGB 像素 [255, 0, 0]
    rgb_arr = np.zeros((20, 20, 3), dtype=np.uint8)
    rgb_arr[:, :, 0] = 255

    assert label.setImageFromArray(rgb_arr) is True
    assert label.original_pixmap is not None
    c_rgb = label.original_pixmap.toImage().pixelColor(10, 10)
    assert (c_rgb.red(), c_rgb.green(), c_rgb.blue()) == (255, 0, 0)

    # 显式传入 bgr 时，[255, 0, 0] 应翻转为纯蓝 RGB (0, 0, 255)
    assert label.setImageFromArray(rgb_arr, color_format="bgr") is True
    c_bgr = label.original_pixmap.toImage().pixelColor(10, 10)
    assert (c_bgr.red(), c_bgr.green(), c_bgr.blue()) == (0, 0, 255)


def test_preview_panel_scales_dynamically_with_container_size(qtbot) -> None:
    from app.ui.components.preview_panel import PreviewPanel

    panel = PreviewPanel()
    qtbot.addWidget(panel)
    panel.resize(1280, 900)
    panel.show()
    qtbot.waitExposed(panel)

    # 竖屏 720x1280 原图不应再被写死在 640x360 小缩略图
    arr = np.full((1280, 720, 3), 180, dtype=np.uint8)
    panel.set_image_from_array(arr)
    pixmap = panel.preview_area.pixmap()
    assert pixmap is not None and not pixmap.isNull()
    assert pixmap.height() > 500, f"Expected dynamic scale > 500px, got {pixmap.height()}"


def test_advanced_parameters_widget_uses_per_tab_scroll_and_wheel_guard(qtbot) -> None:
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtWidgets import QScrollArea

    from app.ui.widgets.advanced.advanced_parameters_widget import AdvancedParametersWidget

    widget = AdvancedParametersWidget()
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitExposed(widget)

    # 1) 顶层 tab_widget 不得包裹在外层 QScrollArea 中（保证 4 个 Tab 标题固定）
    parent = widget.tab_widget.parentWidget()
    while parent is not None and parent is not widget:
        assert not isinstance(parent, QScrollArea)
        parent = parent.parentWidget()

    # 2) 每个 Tab 都是独立的 QScrollArea
    assert widget.tab_widget.count() == 4
    seen_scrolls = set()
    for i in range(4):
        page = widget.tab_widget.widget(i)
        assert isinstance(page, QScrollArea)
        seen_scrolls.add(id(page))
    assert len(seen_scrolls) == 4

    # 3) 未获焦点的数字框/滑块/下拉框应忽略滚轮事件且不改变参数值，同时驱动所属 Tab 滚动
    widget.resize(400, 320)
    qtbot.waitExposed(widget)
    det_scroll = widget.tab_scroll_areas["detection"]
    bar = det_scroll.verticalScrollBar()
    assert bar is not None and bar.maximum() > 0
    spin = widget.min_area_spin
    assert spin is not None
    spin.clearFocus()
    old_val = spin.value()
    wheel_evt = QWheelEvent(
        QPointF(10, 10),
        QPointF(10, 10),
        QPoint(0, -120),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    widget.eventFilter(spin, wheel_evt)
    assert wheel_evt.isAccepted() is False
    assert spin.value() == old_val
    assert bar.value() > 0


def test_yolo_anchored_rescue_accepts_adjacent_and_rejects_isolated() -> None:
    from app.core.ai.yolo_detector import YOLOWatermarkDetector

    detector = YOLOWatermarkDetector.__new__(YOLOWatermarkDetector)
    detector.conf_threshold = 0.25
    detector.ensemble_conf_threshold = 0.20
    detector.ensemble_rescue_conf_threshold = 0.14
    detector.min_area_pixels = 100
    detector.mask_padding_px = 0
    detector.mask_padding_ratio = 0.0
    detector.mask_padding_max = 0
    detector.mask_refiner = MagicMock()
    detector.mask_refiner.refine.side_effect = lambda m, frame_shape=None: m

    class _FakeTensor:
        def __init__(self, arr):
            self._arr = np.asarray(arr, dtype=np.float32)

        def detach(self):
            return self

        def cpu(self):
            return self

        def numpy(self):
            return self._arr

    class _FakeBoxes:
        def __init__(self, xyxy, conf):
            self.xyxy = _FakeTensor(xyxy)
            self.conf = _FakeTensor(conf)

        def __len__(self):
            return len(self.xyxy._arr)

    class _FakeResult:
        def __init__(self, xyxy, conf):
            self.masks = None
            self.boxes = _FakeBoxes(xyxy, conf)

    # 主模型检出右下角 1-2 行锚框
    primary = _FakeResult([[392, 1108, 700, 1200]], [0.45])
    # 副模型检出紧邻的第 3 行低置信度框(0.15) + 远离主区域的孤立噪声框(0.15)
    secondary = _FakeResult(
        [[396, 1226, 704, 1258], [50, 50, 150, 100]],
        [0.15, 0.15],
    )

    mask = detector._merge_results_to_mask(primary, secondary, (1280, 720, 3))
    # 邻接第 3 行框应被采纳
    assert np.any(mask[1230:1255, 410:690])
    # 孤立远端低置信度框必须被拒绝
    assert not np.any(mask[50:100, 50:150])


def test_temporal_mask_stabilizer_holds_static_envelope_and_drops_on_jump() -> None:
    from app.core.ai.temporal_mask_stabilizer import TemporalMaskStabilizer

    h, w = 240, 240
    full_br = np.zeros((h, w), dtype=np.uint8)
    full_br[160:230, 120:230] = 255  # 3 行完整框

    short_br = np.zeros((h, w), dtype=np.uint8)
    short_br[160:200, 120:230] = 255  # 收缩为 2 行

    jumped_tl = np.zeros((h, w), dtype=np.uint8)
    jumped_tl[10:60, 10:90] = 255  # 跳到左上角

    stab = TemporalMaskStabilizer(window=2, max_gap=4, envelope_hold_frames=16)
    # 连续 2 帧完整 + 10 帧收缩（> window*2），验证静止包络持续保持
    seq = [full_br.copy(), full_br.copy()] + [short_br.copy() for _ in range(10)]
    out = stab.stabilize_batch(seq)
    for idx in range(2, 12):
        assert np.all(out[idx][205:228, 125:225] == 255), f"Envelope dropped at frame {idx}"

    # 下一批水印跳到左上角：右下角旧包络绝不能残留在输出中
    out_jump = stab.stabilize_batch([jumped_tl.copy(), jumped_tl.copy(), jumped_tl.copy()])
    for frame_mask in out_jump:
        assert not np.any(frame_mask[160:230, 120:230])
        assert np.any(frame_mask[10:60, 10:90])


def test_yolo_cross_model_consensus_promotes_overlapping_low_conf_boxes() -> None:
    from app.core.ai.yolo_detector import YOLOWatermarkDetector

    detector = YOLOWatermarkDetector.__new__(YOLOWatermarkDetector)
    detector.conf_threshold = 0.25
    detector.ensemble_conf_threshold = 0.20
    detector.ensemble_rescue_conf_threshold = 0.14
    detector.min_area_pixels = 100
    detector.mask_padding_px = 0
    detector.mask_padding_ratio = 0.0
    detector.mask_padding_max = 0
    detector.mask_refiner = MagicMock()
    detector.mask_refiner.refine.side_effect = lambda m, frame_shape=None: m

    class _FakeTensor:
        def __init__(self, arr):
            self._arr = np.asarray(arr, dtype=np.float32)

        def detach(self):
            return self

        def cpu(self):
            return self

        def numpy(self):
            return self._arr

    class _FakeBoxes:
        def __init__(self, xyxy, conf):
            self.xyxy = _FakeTensor(xyxy)
            self.conf = _FakeTensor(conf)

        def __len__(self):
            return len(self.xyxy._arr)

    class _FakeResult:
        def __init__(self, xyxy, conf):
            self.masks = None
            self.boxes = _FakeBoxes(xyxy, conf)

    # 主模型 0.17（低于 0.25）+ 孤立噪声 0.16
    primary = _FakeResult([[390, 1108, 703, 1196], [20, 20, 120, 80]], [0.17, 0.16])
    # 副模型 0.19（低于 0.20）与主模型右下角高度重叠 + 远离的不相关噪声 0.16
    secondary = _FakeResult([[389, 1106, 703, 1248], [500, 100, 620, 180]], [0.19, 0.16])

    mask = detector._merge_results_to_mask(primary, secondary, (1280, 720, 3))
    # 重叠共识区域（含副模型覆盖的第 3 行）应被晋升采纳
    assert np.any(mask[1110:1245, 400:700])
    # 两侧各自孤立的低置信度噪声必须被拒绝
    assert not np.any(mask[20:80, 20:120])
    assert not np.any(mask[100:180, 500:620])

    # 副模型异常回退（secondary=None 且 primary_uses_rescue_conf=True）时，低置信度噪声也不得泄漏
    fallback_mask = detector._merge_results_to_mask(
        primary, None, (1280, 720, 3), primary_uses_rescue_conf=True
    )
    assert not np.any(fallback_mask)


def test_temporal_mask_stabilizer_bridges_batch_tail_empty_frames() -> None:
    from app.core.ai.temporal_mask_stabilizer import TemporalMaskStabilizer

    h, w = 120, 120
    wm = np.zeros((h, w), dtype=np.uint8)
    wm[60:110, 50:110] = 255
    empty = np.zeros((h, w), dtype=np.uint8)

    stab = TemporalMaskStabilizer(window=2, max_gap=4, envelope_hold_frames=16, empty_hold_frames=2)
    out = stab.stabilize_batch(
        [wm.copy(), wm.copy(), wm.copy(), empty.copy(), empty.copy(), empty.copy()]
    )
    # 前 2 帧空缺应由批尾短保持填补
    assert np.any(out[3][60:110, 50:110])
    assert np.any(out[4][60:110, 50:110])
    # 第 3 帧空缺超过 empty_hold_frames=2，应停止保持
    assert not np.any(out[5])

    # 跨批 _tail_cache 全 None 后切换更小分辨率不得越界
    stab.stabilize_batch([None, None])
    small = np.zeros((40, 40), dtype=np.uint8)
    small[10:20, 10:20] = 255
    small_out = stab.stabilize_batch([small])
    assert small_out[0].shape == (40, 40)
