#!/usr/bin/env python3
"""
YOLO水印检测器

基于 YOLOv11 的深度学习水印检测，支持多模型切换和自动下载。

"""

from __future__ import annotations

import logging
from configparser import ConfigParser
from pathlib import Path
from typing import TYPE_CHECKING, Any, List, Optional, Sequence, cast

import cv2
import numpy as np
from numpy.typing import NDArray

from ...config.config_manager import ConfigManager
from ...utils.model_downloader import ModelDownloader
from ..exceptions import DetectionError
from .gpu_monitor import ensure_gpu_memory, get_safe_batch_size
from .mask_refiner import MaskRefiner

if TYPE_CHECKING:
    from ultralytics import YOLO  # type: ignore[import-not-found]
    from ultralytics.engine.results import Results  # type: ignore[import-not-found]


class YOLOWatermarkDetector:
    """
    基于 YOLOv11 的水印检测器（纯 GPU）

    特性:
    - 纯 GPU pipeline（预处理 → 推理 → 后处理）
    - 支持批处理检测
    - 自动 boxes → mask 转换
    - 多模型支持（yolo11s/yolo11x-watermark/yolo11x-watermark-corzent/custom）
    - 自动模型下载功能
    - 配置文件驱动
    """

    def __init__(
        self,
        config: Optional[ConfigParser] = None,
        model_path: Optional[str] = None,
        conf_threshold: Optional[float] = None,
        iou_threshold: Optional[float] = None,
        device: Optional[str] = None,
        min_area_pixels: Optional[int] = None,
    ):
        """
        初始化 YOLO 检测器

        Args:
            config: 配置对象（默认使用默认配置）
            model_path: 模型路径（覆盖配置文件，用于向后兼容）
            conf_threshold: 置信度阈值（覆盖配置文件）
            iou_threshold: IoU 阈值（覆盖配置文件）
            device: 设备 ('cuda' or 'cpu', None=自动检测)
            min_area_pixels: 最小检测区域像素数（过滤过小检测框）
        """
        self.logger = logging.getLogger(__name__)
        self.model: Optional["YOLO"] = None
        self.secondary_model: Optional["YOLO"] = None
        self.secondary_model_path: Optional[str] = None

        # 加载配置（如果未提供则加载默认配置）
        config = config or ConfigManager.load_config()

        # 设备检测
        if device is None:
            # 说明：避免在模块导入阶段强依赖 torch，降低在部分 Windows/Qt 环境下触发
            # WinError 1114（DLL 初始化失败）的概率；仅在确需自动检测时再尝试导入。
            try:
                import torch

                self.device = "cuda" if torch.cuda.is_available() else "cpu"
            except Exception as e:  # noqa: BLE001
                self.logger.warning(f"PyTorch 初始化失败，默认使用 CPU: {e}")
                self.device = "cpu"
        else:
            self.device = device

        # 从配置读取YOLO参数（支持参数覆盖）
        self.model_type = config.get("YOLO", "model_type", fallback="yolo11x-watermark")
        self.custom_model_path = config.get("YOLO", "custom_model_path", fallback="")
        self.conf_threshold = (
            conf_threshold
            if conf_threshold is not None
            else config.getfloat("YOLO", "conf_threshold", fallback=0.25)
        )
        self.iou_threshold = (
            iou_threshold
            if iou_threshold is not None
            else config.getfloat("YOLO", "iou_threshold", fallback=0.45)
        )
        self.batch_size = config.getint("YOLO", "batch_size", fallback=16)
        self._use_half: bool = str(self.device).startswith("cuda")
        self.auto_download = config.getboolean("YOLO", "auto_download_model", fallback=True)
        self.enable_ensemble_detection = config.getboolean(
            "YOLO", "enable_ensemble_detection", fallback=True
        )
        self.ensemble_conf_threshold = config.getfloat(
            "YOLO", "ensemble_conf_threshold", fallback=0.20
        )
        self.ensemble_rescue_conf_threshold = config.getfloat(
            "YOLO", "ensemble_rescue_conf_threshold", fallback=0.14
        )
        self.model_dir = Path(config.get("Paths", "default_model_dir", fallback="./models"))
        configured_min_area = config.getint("YOLO", "min_area_pixels", fallback=0)
        self.min_area_pixels = max(
            0,
            int(min_area_pixels if min_area_pixels is not None else configured_min_area),
        )
        # 掩码生成参数：用于改善 C（边界不准：偏移/过大/过小）
        # 说明：当前模型输出为检测框（boxes），需要通过 bbox→mask 生成修复区域。
        # 这里将固定 padding 改为“自适应 padding + 可配置微调”，避免不同分辨率/水印尺寸下边界失真。
        self.mask_padding_px = max(0, config.getint("YOLO", "mask_padding_px", fallback=8))
        self.mask_padding_ratio = max(
            0.0, config.getfloat("YOLO", "mask_padding_ratio", fallback=0.04)
        )
        self.mask_padding_max = max(0, config.getint("YOLO", "mask_padding_max", fallback=28))
        self.mask_erode_iterations = max(
            0, config.getint("YOLO", "mask_erode_iterations", fallback=0)
        )
        self.mask_dilate_iterations = max(
            0, config.getint("YOLO", "mask_dilate_iterations", fallback=0)
        )
        self.mask_close_kernel = max(0, config.getint("YOLO", "mask_close_kernel", fallback=7))
        self.mask_refiner = MaskRefiner(
            profile="complex_logo",
            close_kernel=self.mask_close_kernel,
            erode_iterations=self.mask_erode_iterations,
            dilate_iterations=self.mask_dilate_iterations,
        )

        # 确定模型路径（优先级：参数 > 配置 > 自动选择）
        if model_path:
            # 向后兼容：直接使用传入的model_path
            self.model_path = model_path
            self.logger.info(f"Using custom model path from parameter: {model_path}")
        else:
            # 根据配置选择模型
            self.model_path = self._resolve_model_path()

        self.logger.info("YOLOWatermarkDetector v2.0 initialized")
        self.logger.info(f"  - Device: {self.device}")
        self.logger.info(f"  - Model Type: {self.model_type}")
        self.logger.info(f"  - Model Path: {self.model_path}")
        self.logger.info(f"  - Conf Threshold: {self.conf_threshold}")
        self.logger.info(f"  - IoU Threshold: {self.iou_threshold}")
        self.logger.info(f"  - Batch Size: {self.batch_size}")
        self.logger.info(f"  - Min Area Pixels: {self.min_area_pixels}")

    def _resolve_model_path(self) -> str:  # noqa: C901
        """
        根据配置解析模型路径

        Returns:
            模型文件路径

        Raises:
            DetectionError: 模型路径无效或模型不存在
        """
        # 情况1：使用自定义模型路径
        if self.model_type == "custom":
            if not self.custom_model_path:
                raise DetectionError("model_type=custom 但未指定 custom_model_path")

            custom_path = Path(self.custom_model_path)
            if custom_path.exists():
                return str(custom_path)
            else:
                raise DetectionError(f"自定义模型文件不存在: {self.custom_model_path}")

        # 情况2：使用预定义模型（yolo11s / yolo11x-watermark / yolo11x-watermark-corzent）
        if self.model_type not in ["yolo11s", "yolo11x-watermark", "yolo11x-watermark-corzent"]:
            raise DetectionError(
                f"未知的model_type: {self.model_type}，"
                f"支持的类型: yolo11s, yolo11x-watermark, yolo11x-watermark-corzent, custom"
            )

        # 获取模型文件名
        downloader = ModelDownloader(str(self.model_dir))
        model_info = downloader.MODELS.get(self.model_type)
        if not model_info:
            raise DetectionError(f"未找到模型配置: {self.model_type}")

        model_file = self.model_dir / model_info["filename"]

        # 检查模型是否存在
        if not model_file.exists():
            if self.auto_download:
                self.logger.warning(f"模型文件不存在: {model_file}")
                self.logger.info(f"自动下载 {self.model_type} 模型...")

                # 自动下载模型
                downloaded_path = downloader.download_model(self.model_type, force=False)
                if not downloaded_path:
                    if self.model_type == "yolo11x-watermark-corzent":
                        self.logger.warning("corzent 版本模型下载失败，自动降级到默认模型 yolo11x-watermark")
                        self.model_type = "yolo11x-watermark"
                        return self._resolve_model_path()
                    raise DetectionError(f"模型下载失败: {self.model_type}")

                self.logger.info(f"✅ 模型下载成功: {downloaded_path}")
                return str(downloaded_path)
            else:
                if self.model_type == "yolo11x-watermark-corzent":
                    self.logger.warning(f"corzent 版本模型文件不存在且自动下载已禁用：{model_file}")
                    self.logger.info("自动降级到默认模型 yolo11x-watermark")
                    self.model_type = "yolo11x-watermark"
                    return self._resolve_model_path()
                raise DetectionError(
                    f"模型文件不存在且自动下载已禁用: {model_file}\n" f"请手动下载或设置 auto_download_model=yes"
                )

        return str(model_file)

    def load_model(self) -> bool:  # noqa: C901
        """
        加载 YOLO 模型到 GPU/CPU

        Returns:
            bool: 加载是否成功
        """
        try:
            from ultralytics import YOLO

            self.logger.info(f"Loading YOLO model from: {self.model_path}")

            # 加载模型
            model = YOLO(self.model_path)

            # 移动到设备
            model.to(self.device)
            self.model = model

            # 双模型互补集成：仅当主模型为 yolo11x-watermark 且本地已有 corzent 权重时自动加载
            self.secondary_model = None
            self.secondary_model_path = None
            if self.enable_ensemble_detection and self.model_type == "yolo11x-watermark":
                corzent_path = self.model_dir / "yolo11x-watermark-corzent.pt"
                if corzent_path.exists():
                    try:
                        secondary = YOLO(str(corzent_path))
                        secondary.to(self.device)
                        self.secondary_model = secondary
                        self.secondary_model_path = str(corzent_path)
                        self.logger.info(
                            f"✅ Ensemble secondary model loaded: {self.secondary_model_path} "
                            f"(conf={min(self.conf_threshold, self.ensemble_conf_threshold):.2f})"
                        )
                    except Exception as sec_exc:  # noqa: BLE001
                        self.secondary_model = None
                        self.secondary_model_path = None
                        self.logger.warning(
                            "Secondary ensemble model failed to load, continuing with primary model: %s",
                            sec_exc,
                        )

            self.logger.info("✅ YOLO model loaded successfully")
            self.logger.info(f"  - Model Type: {self.model_type}")
            self.logger.info(f"  - Device: {self.device}")
            self.logger.info(f"  - Conf threshold: {self.conf_threshold}")
            self.logger.info(f"  - IoU threshold: {self.iou_threshold}")
            self.logger.info(f"  - Batch size: {self.batch_size}")

            return True

        except FileNotFoundError:
            self.logger.error(f"❌ Model file not found: {self.model_path}")

            # 如果是预定义模型且auto_download开启，尝试下载
            if (
                self.model_type in ["yolo11s", "yolo11x-watermark", "yolo11x-watermark-corzent"]
                and self.auto_download
            ):
                self.logger.info("Attempting to download missing model...")
                try:
                    downloader = ModelDownloader(str(self.model_dir))
                    downloaded_path = downloader.download_model(self.model_type, force=False)
                    if downloaded_path:
                        self.model_path = str(downloaded_path)
                        # 递归调用load_model重新加载
                        return self.load_model()
                except Exception as e:
                    self.logger.error(f"Failed to download model: {e}")
                    return False

            # 模型下载失败或auto_download未开启，直接返回False
            self.logger.error(
                "Model loading failed. Please ensure model file exists or enable auto_download_model."
            )
            return False

        except Exception as e:
            self.logger.error(f"❌ Failed to load YOLO model: {e}")
            return False

    @staticmethod
    def _is_cuda_oom_error(exc: BaseException) -> bool:
        """判断异常是否为 CUDA OOM，避免在 OOM 时误回退到更占显存的 FP32。"""
        return "out of memory" in str(exc).lower()

    def _run_model_inference(
        self,
        inputs: Any,
        *,
        model: Optional["YOLO"] = None,
        conf_threshold: Optional[float] = None,
    ) -> Sequence["Results"]:
        """执行 YOLO 推理；CUDA 默认启用 FP16 半精度，非 OOM 失败时自动回退 FP32。"""
        active_model = self.model if model is None else model
        if active_model is None:
            raise RuntimeError("YOLO model not loaded")
        active_conf = self.conf_threshold if conf_threshold is None else float(conf_threshold)
        if self._use_half:
            try:
                return cast(
                    Sequence["Results"],
                    active_model(
                        inputs,
                        conf=active_conf,
                        iou=self.iou_threshold,
                        verbose=False,
                        device=self.device,
                        half=True,
                    ),
                )
            except TypeError:
                self._use_half = False
                self.logger.debug("YOLO model does not accept half kwarg, using default precision")
            except RuntimeError as exc:
                if self._is_cuda_oom_error(exc):
                    raise
                self._use_half = False
                self.logger.warning("YOLO FP16 inference failed, falling back to FP32: %s", exc)
        return cast(
            Sequence["Results"],
            active_model(
                inputs,
                conf=active_conf,
                iou=self.iou_threshold,
                verbose=False,
                device=self.device,
            ),
        )

    @staticmethod
    def _extract_xyxy_array(boxes: Any) -> Optional[np.ndarray]:
        """从 YOLO boxes 对象提取 (N, 4) float32 坐标数组。"""
        xyxy_arr, _confs = YOLOWatermarkDetector._extract_xyxy_and_conf(boxes)
        return xyxy_arr

    @staticmethod
    def _extract_xyxy_and_conf(  # noqa: C901
        boxes: Any,
    ) -> tuple[Optional[np.ndarray], Optional[np.ndarray]]:
        """从 YOLO boxes 对象一次性提取 (N, 4) xyxy 与 (N,) conf 数组。"""
        if boxes is None or len(boxes) == 0:
            return None, None

        xyxy_arr = None
        conf_arr = None
        try:
            xyxy_arr = boxes.xyxy.detach().cpu().numpy()
        except Exception:  # noqa: BLE001
            xyxy_arr = None

        try:
            raw_conf = getattr(boxes, "conf", None)
            if raw_conf is not None:
                conf_arr = raw_conf.detach().cpu().numpy()
        except Exception:  # noqa: BLE001
            conf_arr = None

        if xyxy_arr is None:
            coords_list = []
            confs_list = []
            for box in boxes:
                coords = None
                try:
                    coords = box.xyxy[0].detach().cpu().numpy()
                except Exception:  # noqa: BLE001
                    coords = None
                if coords is None or len(coords) < 4:
                    continue
                coords_list.append(coords[:4])
                try:
                    c_val = getattr(box, "conf", None)
                    confs_list.append(
                        float(c_val[0].detach().cpu().item()) if c_val is not None else 1.0
                    )
                except Exception:  # noqa: BLE001
                    confs_list.append(1.0)
            if coords_list:
                xyxy_arr = np.asarray(coords_list, dtype=np.float32)
                conf_arr = np.asarray(confs_list, dtype=np.float32)

        if xyxy_arr is None or xyxy_arr.size == 0 or xyxy_arr.size % 4 != 0:
            return None, None

        xyxy_out = np.asarray(xyxy_arr, dtype=np.float32).reshape(-1, 4)
        if conf_arr is None or conf_arr.size != xyxy_out.shape[0]:
            conf_out = np.ones((xyxy_out.shape[0],), dtype=np.float32)
        else:
            conf_out = np.asarray(conf_arr, dtype=np.float32).reshape(-1)
        return xyxy_out, conf_out

    @staticmethod
    def _filter_anchored_rescue_boxes(
        anchors: np.ndarray,
        candidates: np.ndarray,
        frame_shape: Sequence[int],
    ) -> Optional[np.ndarray]:
        """仅保留与本帧确认水印框空间邻接且水平有投影重叠的低置信度候选框。"""
        if anchors is None or anchors.size == 0 or candidates is None or candidates.size == 0:
            return None
        h, w = frame_shape[:2]
        margin = float(max(48, int(round(min(h, w) * 0.08))))
        kept = []
        for cand in candidates:
            cx1, cy1, cx2, cy2 = (float(v) for v in cand[:4])
            if not np.all(np.isfinite((cx1, cy1, cx2, cy2))):
                continue
            for anchor in anchors:
                ax1, ay1, ax2, ay2 = (float(v) for v in anchor[:4])
                if not np.all(np.isfinite((ax1, ay1, ax2, ay2))):
                    continue
                has_x_overlap = min(cx2, ax2) > max(cx1, ax1)
                close_y = cy2 >= (ay1 - margin) and cy1 <= (ay2 + margin)
                if has_x_overlap and close_y:
                    kept.append(cand[:4])
                    break
        if not kept:
            return None
        return np.asarray(kept, dtype=np.float32).reshape(-1, 4)

    @staticmethod
    def _find_cross_model_consensus_boxes(  # noqa: C901
        primary_candidates: Optional[np.ndarray],
        secondary_candidates: Optional[np.ndarray],
    ) -> Optional[np.ndarray]:
        """双模型空间共识：两套独立网络低置信度候选框高度重叠时共同晋升为锚框。"""
        if (
            primary_candidates is None
            or primary_candidates.size == 0
            or secondary_candidates is None
            or secondary_candidates.size == 0
        ):
            return None

        matched_primary: set[int] = set()
        matched_secondary: set[int] = set()
        for p_idx, p_box in enumerate(primary_candidates):
            px1, py1, px2, py2 = (float(v) for v in p_box[:4])
            if not np.all(np.isfinite((px1, py1, px2, py2))):
                continue
            p_area = max(0.0, px2 - px1) * max(0.0, py2 - py1)
            if p_area <= 0.0:
                continue
            for s_idx, s_box in enumerate(secondary_candidates):
                sx1, sy1, sx2, sy2 = (float(v) for v in s_box[:4])
                if not np.all(np.isfinite((sx1, sy1, sx2, sy2))):
                    continue
                s_area = max(0.0, sx2 - sx1) * max(0.0, sy2 - sy1)
                if s_area <= 0.0:
                    continue
                ix1, iy1 = max(px1, sx1), max(py1, sy1)
                ix2, iy2 = min(px2, sx2), min(py2, sy2)
                if ix2 <= ix1 or iy2 <= iy1:
                    continue
                inter = (ix2 - ix1) * (iy2 - iy1)
                union = p_area + s_area - inter
                iou = (inter / union) if union > 0.0 else 0.0
                min_ratio = inter / min(p_area, s_area)
                if iou >= 0.30 or min_ratio >= 0.50:
                    matched_primary.add(p_idx)
                    matched_secondary.add(s_idx)

        promoted = [primary_candidates[i][:4] for i in sorted(matched_primary)]
        promoted.extend(secondary_candidates[j][:4] for j in sorted(matched_secondary))
        if not promoted:
            return None
        return np.asarray(promoted, dtype=np.float32).reshape(-1, 4)

    def _merge_results_to_mask(  # noqa: C901
        self,
        primary_result: Any,
        secondary_result: Any,
        frame_shape: Sequence[int],
        *,
        primary_uses_rescue_conf: bool = False,
    ) -> NDArray[np.uint8]:
        """合并主/副模型检测框（含双模型空间共识与锚定门控补全）后再统一精修。"""
        if secondary_result is None:
            if not primary_uses_rescue_conf:
                return self._result_to_mask(primary_result, frame_shape)
            primary_masks = getattr(primary_result, "masks", None)
            if primary_masks is not None:
                return self._result_to_mask(primary_result, frame_shape)
            p_xyxy, p_confs = self._extract_xyxy_and_conf(getattr(primary_result, "boxes", None))
            if p_xyxy is None or p_confs is None:
                h, w = frame_shape[:2]
                return np.zeros((h, w), dtype=np.uint8)
            keep = np.isfinite(p_confs) & (p_confs >= float(self.conf_threshold))
            if not np.any(keep):
                h, w = frame_shape[:2]
                return np.zeros((h, w), dtype=np.uint8)
            return self._xyxy_to_mask(p_xyxy[keep], frame_shape)

        primary_masks = getattr(primary_result, "masks", None)
        secondary_masks = getattr(secondary_result, "masks", None)
        if primary_masks is not None or secondary_masks is not None:
            base = self._result_to_mask(primary_result, frame_shape)
            extra = self._result_to_mask(secondary_result, frame_shape)
            if np.any(extra):
                return np.maximum(base, extra).astype(np.uint8)
            return base

        primary_conf = float(self.conf_threshold)
        secondary_conf = self._get_secondary_conf_threshold()
        primary_xyxy, primary_confs = self._extract_xyxy_and_conf(
            getattr(primary_result, "boxes", None)
        )
        sec_xyxy, sec_confs = self._extract_xyxy_and_conf(getattr(secondary_result, "boxes", None))

        anchor_arrays = []
        primary_candidates: Optional[np.ndarray] = None
        if primary_xyxy is not None and primary_confs is not None:
            p_finite = np.isfinite(primary_confs)
            p_confirmed = p_finite & (primary_confs >= primary_conf)
            if np.any(p_confirmed):
                anchor_arrays.append(primary_xyxy[p_confirmed])
            p_cand = p_finite & ~p_confirmed
            if np.any(p_cand):
                primary_candidates = primary_xyxy[p_cand]

        sec_candidates: Optional[np.ndarray] = None
        if sec_xyxy is not None and sec_confs is not None:
            finite_mask = np.isfinite(sec_confs)
            confirmed_mask = finite_mask & (sec_confs >= secondary_conf)
            if np.any(confirmed_mask):
                anchor_arrays.append(sec_xyxy[confirmed_mask])
            candidate_mask = finite_mask & ~confirmed_mask
            if np.any(candidate_mask):
                sec_candidates = sec_xyxy[candidate_mask]

        # 双模型低置信度空间共识晋升为锚框（覆盖主副模型同时短暂跌破阈值的帧）
        consensus = self._find_cross_model_consensus_boxes(primary_candidates, sec_candidates)
        if consensus is not None:
            anchor_arrays.append(consensus)

        if not anchor_arrays:
            h, w = frame_shape[:2]
            return np.zeros((h, w), dtype=np.uint8)

        anchors = np.vstack(anchor_arrays) if len(anchor_arrays) > 1 else anchor_arrays[0]
        rescued_parts = []
        if primary_candidates is not None:
            rescued_p = self._filter_anchored_rescue_boxes(anchors, primary_candidates, frame_shape)
            if rescued_p is not None:
                rescued_parts.append(rescued_p)
        if sec_candidates is not None:
            rescued_s = self._filter_anchored_rescue_boxes(anchors, sec_candidates, frame_shape)
            if rescued_s is not None:
                rescued_parts.append(rescued_s)
        merged_xyxy = np.vstack([anchors, *rescued_parts]) if rescued_parts else anchors
        return self._xyxy_to_mask(merged_xyxy, frame_shape)

    def _get_secondary_conf_threshold(self) -> float:
        return min(float(self.conf_threshold), float(self.ensemble_conf_threshold))

    def _get_secondary_rescue_conf_threshold(self) -> float:
        secondary_conf = self._get_secondary_conf_threshold()
        raw_rescue = float(getattr(self, "ensemble_rescue_conf_threshold", 0.14))
        return min(secondary_conf, max(0.05, raw_rescue))

    def detect_watermark(self, frame: NDArray[np.uint8]) -> Optional[NDArray[np.uint8]]:
        """
        检测水印区域（纯 GPU pipeline）

        Args:
            frame: 输入图像 (H, W, 3) BGR uint8

        Returns:
            二值掩码 (H, W) uint8, 255=水印, 0=干净
            None if detection fails
        """
        model = self.model
        if model is None:
            self.logger.warning("YOLO model not loaded")
            return None

        if frame is None or frame.size == 0:
            self.logger.warning("Invalid input frame")
            return None

        try:
            # GPU 显存检查（仅在 GPU 模式下）
            if str(self.device).startswith("cuda"):
                if not ensure_gpu_memory(min_free_mb=300):
                    self.logger.warning("Insufficient GPU memory for detection")
                    # 不抛出异常，让检测继续（可能会触发 CUDA OOM）

            # YOLO 推理（双模型启用时主/副模型统一使用 rescue_conf 做空间共识，单模型保持 conf_threshold）
            secondary_model = getattr(self, "secondary_model", None)
            use_secondary = secondary_model is not None and getattr(
                self, "enable_ensemble_detection", False
            )
            primary_infer_conf = (
                self._get_secondary_rescue_conf_threshold()
                if use_secondary
                else self.conf_threshold
            )
            results = self._run_model_inference(frame, conf_threshold=primary_infer_conf)
            secondary_result = None
            if use_secondary:
                try:
                    sec_results = self._run_model_inference(
                        frame,
                        model=secondary_model,
                        conf_threshold=self._get_secondary_rescue_conf_threshold(),
                    )
                    secondary_result = sec_results[0] if sec_results else None
                except Exception as sec_exc:  # noqa: BLE001
                    self.logger.warning(
                        "Secondary YOLO detection failed, using primary: %s", sec_exc
                    )

            # Results → Mask 转换（优先使用分割 masks，若无则回退到 boxes）
            mask = self._merge_results_to_mask(
                results[0],
                secondary_result,
                frame.shape,
                primary_uses_rescue_conf=use_secondary,
            )

            return mask

        except Exception as e:
            self.logger.error(f"YOLO detection failed: {e}")
            raise DetectionError(f"YOLO 检测失败: {e}")

    def detect_batch(  # noqa: C901
        self, frames: List[NDArray[np.uint8]]
    ) -> List[Optional[NDArray[np.uint8]]]:
        """
        批量检测水印（GPU 优势）

        使用 GPU 显存监控自动调整批大小，防止 OOM

        Args:
            frames: 帧列表 [(H, W, 3) BGR uint8]

        Returns:
            掩码列表 [(H, W) uint8]
        """
        model = self.model
        if model is None:
            self.logger.warning("YOLO model not loaded")
            return [None] * len(frames)

        if not frames or len(frames) == 0:
            return []

        try:
            secondary_model = getattr(self, "secondary_model", None)
            use_secondary = secondary_model is not None and getattr(
                self, "enable_ensemble_detection", False
            )

            def _detect_chunk(chunk: List[NDArray[np.uint8]]) -> List[Optional[NDArray[np.uint8]]]:
                primary_infer_conf = (
                    self._get_secondary_rescue_conf_threshold()
                    if use_secondary
                    else self.conf_threshold
                )
                results = self._run_model_inference(chunk, conf_threshold=primary_infer_conf)
                sec_results: Optional[Sequence["Results"]] = None
                if use_secondary:
                    try:
                        sec_results = self._run_model_inference(
                            chunk,
                            model=secondary_model,
                            conf_threshold=self._get_secondary_rescue_conf_threshold(),
                        )
                    except Exception as sec_exc:  # noqa: BLE001
                        self.logger.warning(
                            "Secondary YOLO batch detection failed, using primary: %s", sec_exc
                        )
                        sec_results = None
                chunk_masks: List[Optional[NDArray[np.uint8]]] = []
                for idx, result in enumerate(results):
                    sec_result = (
                        sec_results[idx]
                        if sec_results is not None and idx < len(sec_results)
                        else None
                    )
                    chunk_masks.append(
                        self._merge_results_to_mask(
                            result,
                            sec_result,
                            chunk[idx].shape,
                            primary_uses_rescue_conf=use_secondary,
                        )
                    )
                return chunk_masks

            # GPU 显存自适应批大小
            if str(self.device).startswith("cuda") and len(frames) > 0:
                frame_size = frames[0].shape[:2]  # (H, W)
                safe_batch_size = get_safe_batch_size(self.batch_size, frame_size)

                if safe_batch_size < len(frames):
                    self.logger.info(
                        f"Adaptive batch size: processing {len(frames)} frames "
                        f"in batches of {safe_batch_size}"
                    )
                    all_masks: List[Optional[NDArray[np.uint8]]] = []
                    for i in range(0, len(frames), safe_batch_size):
                        batch = frames[i : i + safe_batch_size]
                        ensure_gpu_memory(min_free_mb=300)
                        all_masks.extend(_detect_chunk(batch))
                    return all_masks

            # 标准批量推理（GPU 并行）
            return _detect_chunk(frames)

        except Exception as e:
            self.logger.error(f"Batch detection failed: {e}")
            raise DetectionError(f"批量检测失败: {e}")

    def _compute_axis_padding(self, axis_len: int) -> int:
        """
        计算单个轴方向的自适应 padding。

        规则：
        - 最小 padding：mask_padding_px
        - 动态 padding：axis_len * mask_padding_ratio
        - 最大 padding：mask_padding_max
        """
        dynamic_pad = int(round(axis_len * self.mask_padding_ratio))
        pad = max(self.mask_padding_px, dynamic_pad)
        if self.mask_padding_max > 0:
            pad = min(pad, self.mask_padding_max)
        return max(0, pad)

    def _compute_box_padding(self, box_w: int, box_h: int) -> tuple[int, int]:
        """
        计算检测框在 x/y 两个方向的 padding（避免长条框在短边方向被过度扩张）。
        """
        return self._compute_axis_padding(box_w), self._compute_axis_padding(box_h)

    def _postprocess_mask(
        self,
        mask: NDArray[np.uint8],
        frame_shape: Optional[Sequence[int]] = None,
    ) -> NDArray[np.uint8]:
        """
        对掩码做轻量后处理，用于微调边界与连接断裂区域。
        """
        if mask is None or not np.any(mask):
            return mask
        return self.mask_refiner.refine(
            np.asarray(mask, dtype=np.uint8),
            frame_shape=tuple(frame_shape or mask.shape),
        )

    def _masks_to_mask(  # noqa: C901
        self, masks: Any, frame_shape: Sequence[int]
    ) -> Optional[NDArray[np.uint8]]:
        """
        将 YOLO 分割 masks 转换为二值 mask（若模型为 segmentation，则边界更精准）。
        """
        h, w = frame_shape[:2]
        out: NDArray[np.uint8] = np.zeros((h, w), dtype=np.uint8)

        if masks is None:
            return None

        # 优先尝试使用 masks.data（通常为 (N, H, W) 的张量）
        data = getattr(masks, "data", None)
        if data is not None:
            try:
                arr = data.detach().cpu().numpy()
            except Exception:  # noqa: BLE001
                try:
                    arr = np.asarray(data)
                except Exception:  # noqa: BLE001
                    arr = None

            if arr is not None:
                if arr.ndim == 3:
                    merged = (np.sum(arr, axis=0) > 0).astype(np.uint8) * 255
                elif arr.ndim == 2:
                    merged = (arr > 0).astype(np.uint8) * 255
                else:
                    merged = None

                if merged is not None:
                    if merged.shape != (h, w):
                        merged = cv2.resize(merged, (w, h), interpolation=cv2.INTER_NEAREST)
                    return self._postprocess_mask(np.asarray(merged, dtype=np.uint8), frame_shape)

        # 兜底：使用 masks.xy（多边形点集，坐标通常为原图像素坐标）
        polys = getattr(masks, "xy", None)
        if polys:
            for poly in polys:
                if poly is None or len(poly) == 0:
                    continue
                pts = np.round(np.asarray(poly)).astype(np.int32)
                if pts.ndim != 2 or pts.shape[1] != 2:
                    continue
                cv2.fillPoly(out, [pts], 255)
            return self._postprocess_mask(out, frame_shape)

        return None

    def _result_to_mask(self, result: Any, frame_shape: Sequence[int]) -> NDArray[np.uint8]:
        """
        将单帧推理结果转换为二值 mask：
        - 若存在 segmentation masks，优先使用（边界更准）
        - 否则使用检测框 boxes，并做自适应 padding 与后处理
        """
        masks = getattr(result, "masks", None)
        seg_mask = self._masks_to_mask(masks, frame_shape)
        if seg_mask is not None and np.any(seg_mask):
            return seg_mask
        return self._boxes_to_mask(getattr(result, "boxes", None), frame_shape)

    def _boxes_to_mask(self, boxes: Any, frame_shape: Sequence[int]) -> NDArray[np.uint8]:
        """将 YOLO bounding boxes 转换为二值 mask。"""
        h, w = frame_shape[:2]
        xyxy_arr = self._extract_xyxy_array(boxes)
        if xyxy_arr is None or xyxy_arr.size == 0:
            return np.zeros((h, w), dtype=np.uint8)
        return self._xyxy_to_mask(xyxy_arr, frame_shape)

    def _xyxy_to_mask(self, xyxy_arr: np.ndarray, frame_shape: Sequence[int]) -> NDArray[np.uint8]:
        """将 (N, 4) xyxy 检测框数组转换为经过自适应 padding 与精修的二值 mask。"""
        h, w = frame_shape[:2]
        mask: NDArray[np.uint8] = np.zeros((h, w), dtype=np.uint8)
        if xyxy_arr is None or xyxy_arr.size == 0:
            return mask

        # 遍历所有检测框，生成 mask
        for coord in xyxy_arr:
            x1_f, y1_f, x2_f, y2_f = (
                float(coord[0]),
                float(coord[1]),
                float(coord[2]),
                float(coord[3]),
            )
            if not np.all(np.isfinite((x1_f, y1_f, x2_f, y2_f))):
                continue

            # 起点用 floor，终点用 ceil，确保覆盖完整目标
            x1 = int(np.floor(x1_f))
            y1 = int(np.floor(y1_f))
            x2 = int(np.ceil(x2_f))
            y2 = int(np.ceil(y2_f))

            box_w = max(0, x2 - x1)
            box_h = max(0, y2 - y1)

            # 最小检测区域基于原始检测框面积判断，避免受到 padding 放大的干扰。
            if self.min_area_pixels > 0 and (box_w * box_h) < self.min_area_pixels:
                continue

            pad_x, pad_y = self._compute_box_padding(box_w, box_h)

            x1 = max(0, x1 - pad_x)
            y1 = max(0, y1 - pad_y)
            x2 = min(w - 1, x2 + pad_x)
            y2 = min(h - 1, y2 + pad_y)

            if x2 <= x1 or y2 <= y1:
                continue

            cv2.rectangle(mask, (x1, y1), (x2, y2), 255, -1)

        return self._postprocess_mask(mask, frame_shape)

    def cleanup(self):
        """清理 GPU 内存与模型引用"""
        self.secondary_model = None
        self.secondary_model_path = None
        if not str(self.device).startswith("cuda"):
            return

        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                self.logger.debug("GPU memory cache cleared")
        except Exception as e:  # noqa: BLE001
            self.logger.debug(f"GPU cleanup skipped: {e}")
