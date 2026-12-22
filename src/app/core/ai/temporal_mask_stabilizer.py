#!/usr/bin/env python3
"""
视频批量掩码时序稳定器。

在单进程批处理（以及跨批衔接）场景下，利用前后邻帧对检测掩码做轻量级时序稳定：
1. Step A（瞬态误检抑制）：移除在 ±window 邻帧中完全无重叠的单帧孤立连通域；
2. Step B（短时丢检桥接）：对 1..max_gap 帧空掩码，若前后最近非空帧 IoU 足够大则双向桥接；
3. Step C（局部包络并集防抖）：仅合并与当前帧连通域重叠率 >= min_overlap_ratio 的邻帧连通域，
   避免检测框偶发收缩切掉半行文字，同时不把无关角落的误检并入当前帧。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np


@dataclass(frozen=True)
class _MaskComponent:
    """单个 8 邻域连通域的紧凑 ROI 表示。"""

    x1: int
    y1: int
    x2: int
    y2: int
    area: int
    roi_mask: np.ndarray


@dataclass
class _HeldTrack:
    """静止水印角标的持续包络轨。"""

    component: _MaskComponent
    ttl: int
    consecutive_hits: int = 1
    empty_hold_remaining: int = 0


def _merge_two_components(comp_a: _MaskComponent, comp_b: _MaskComponent) -> _MaskComponent:
    """将两个紧凑连通域合并为单一包络连通域。"""
    x1 = min(comp_a.x1, comp_b.x1)
    y1 = min(comp_a.y1, comp_b.y1)
    x2 = max(comp_a.x2, comp_b.x2)
    y2 = max(comp_a.y2, comp_b.y2)
    merged = np.zeros((y2 - y1, x2 - x1), dtype=np.bool_)
    merged[comp_a.y1 - y1 : comp_a.y2 - y1, comp_a.x1 - x1 : comp_a.x2 - x1] |= comp_a.roi_mask
    merged[comp_b.y1 - y1 : comp_b.y2 - y1, comp_b.x1 - x1 : comp_b.x2 - x1] |= comp_b.roi_mask
    return _MaskComponent(
        x1=x1, y1=y1, x2=x2, y2=y2, area=int(np.count_nonzero(merged)), roi_mask=merged
    )


def _extract_components(mask: Optional[np.ndarray]) -> list[_MaskComponent]:
    """从二值掩码提取紧凑连通域列表（避免整图逐像素集合运算）。"""
    if mask is None or mask.size == 0 or not np.any(mask):
        return []
    binary = (mask > 0).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if count <= 1:
        return []

    components: list[_MaskComponent] = []
    for label in range(1, int(count)):
        area = int(stats[label, cv2.CC_STAT_AREA] or 0)
        if area <= 0:
            continue
        x1 = int(stats[label, cv2.CC_STAT_LEFT] or 0)
        y1 = int(stats[label, cv2.CC_STAT_TOP] or 0)
        width = int(stats[label, cv2.CC_STAT_WIDTH] or 0)
        height = int(stats[label, cv2.CC_STAT_HEIGHT] or 0)
        if width <= 0 or height <= 0:
            continue
        x2 = x1 + width
        y2 = y1 + height
        roi_mask = labels[y1:y2, x1:x2] == label
        components.append(_MaskComponent(x1=x1, y1=y1, x2=x2, y2=y2, area=area, roi_mask=roi_mask))
    return components


def _components_overlap_pixels(comp_a: _MaskComponent, comp_b: _MaskComponent) -> int:
    """计算两个紧凑连通域的重叠像素数。"""
    ix1 = max(comp_a.x1, comp_b.x1)
    iy1 = max(comp_a.y1, comp_b.y1)
    ix2 = min(comp_a.x2, comp_b.x2)
    iy2 = min(comp_a.y2, comp_b.y2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0
    slice_a = comp_a.roi_mask[iy1 - comp_a.y1 : iy2 - comp_a.y1, ix1 - comp_a.x1 : ix2 - comp_a.x1]
    slice_b = comp_b.roi_mask[iy1 - comp_b.y1 : iy2 - comp_b.y1, ix1 - comp_b.x1 : ix2 - comp_b.x1]
    return int(np.count_nonzero(slice_a & slice_b))


def _components_to_mask(components: list[_MaskComponent], shape: tuple[int, int]) -> np.ndarray:
    """将连通域列表合成为二值掩码。"""
    out = np.zeros(shape, dtype=np.uint8)
    for comp in components:
        roi = out[comp.y1 : comp.y2, comp.x1 : comp.x2]
        roi[comp.roi_mask] = 255
    return out


def _compute_mask_iou(mask_a: Optional[np.ndarray], mask_b: Optional[np.ndarray]) -> float:
    """计算两张同尺寸二值掩码的 IoU。"""
    if mask_a is None or mask_b is None or mask_a.shape != mask_b.shape:
        return 0.0
    bool_a = mask_a > 0
    bool_b = mask_b > 0
    if not np.any(bool_a) or not np.any(bool_b):
        return 0.0
    inter = int(np.count_nonzero(bool_a & bool_b))
    if inter <= 0:
        return 0.0
    union = int(np.count_nonzero(bool_a | bool_b))
    return float(inter / union) if union > 0 else 0.0


def _ensure_2d_uint8(mask: Optional[np.ndarray]) -> Optional[np.ndarray]:
    if mask is None:
        return None
    arr = np.asarray(mask, dtype=np.uint8)
    if arr.ndim == 3:
        arr = arr[..., 0]
    if arr.ndim != 2:
        return None
    return arr


class TemporalMaskStabilizer:
    """基于紧凑连通域 ROI 索引的轻量级视频掩码时序稳定器。"""

    def __init__(
        self,
        *,
        window: int = 3,
        max_gap: int = 4,
        bridge_iou_threshold: float = 0.25,
        min_overlap_ratio: float = 0.20,
        envelope_hold_frames: int = 16,
        empty_hold_frames: int = 2,
    ) -> None:
        self.window = max(1, int(window))
        self.max_gap = max(1, int(max_gap))
        self.bridge_iou_threshold = max(0.0, min(1.0, float(bridge_iou_threshold)))
        self.min_overlap_ratio = max(0.0, min(1.0, float(min_overlap_ratio)))
        self.envelope_hold_frames = max(0, int(envelope_hold_frames))
        self.empty_hold_frames = max(0, int(empty_hold_frames))
        self._tail_cache: list[Optional[np.ndarray]] = []
        self._held_tracks: list[_HeldTrack] = []
        self._last_track_shape: Optional[tuple[int, int]] = None

    def reset(self) -> None:
        """清空跨批尾部缓存与持续包络轨（新视频任务开始时调用）。"""
        self._tail_cache.clear()
        self._held_tracks.clear()
        self._last_track_shape = None

    def _suppress_transient_components(
        self,
        masks: list[Optional[np.ndarray]],
        components_by_frame: list[list[_MaskComponent]],
    ) -> tuple[list[Optional[np.ndarray]], list[list[_MaskComponent]]]:
        """Step A：仅在序列足够长且处于严格内部帧时移除孤立瞬态连通域。"""
        total_len = len(masks)
        if total_len < 5:
            return list(masks), [list(comps) for comps in components_by_frame]

        filtered_masks: list[Optional[np.ndarray]] = list(masks)
        filtered_comps: list[list[_MaskComponent]] = [list(comps) for comps in components_by_frame]
        for idx in range(1, total_len - 1):
            current_mask = masks[idx]
            current_comps = components_by_frame[idx]
            if current_mask is None or not current_comps:
                continue

            neighbor_comps: list[_MaskComponent] = []
            lo = max(0, idx - self.window)
            hi = min(total_len, idx + self.window + 1)
            for nb_idx in range(lo, hi):
                if nb_idx == idx:
                    continue
                nb_mask = masks[nb_idx]
                if nb_mask is not None and nb_mask.shape == current_mask.shape:
                    neighbor_comps.extend(components_by_frame[nb_idx])

            if not neighbor_comps:
                filtered_comps[idx] = []
                filtered_masks[idx] = np.zeros(current_mask.shape, dtype=np.uint8)
                continue

            kept = [
                comp
                for comp in current_comps
                if any(_components_overlap_pixels(comp, nb) > 0 for nb in neighbor_comps)
            ]
            if len(kept) != len(current_comps):
                filtered_comps[idx] = kept
                filtered_masks[idx] = _components_to_mask(kept, current_mask.shape)

        return filtered_masks, filtered_comps

    def _bridge_short_dropouts(
        self,
        masks: list[Optional[np.ndarray]],
        components_by_frame: list[list[_MaskComponent]],
    ) -> tuple[list[Optional[np.ndarray]], list[list[_MaskComponent]]]:
        """Step B：双向桥接 1..max_gap 帧短时丢检。"""
        total_len = len(masks)
        filled_masks = [None if m is None else m.copy() for m in masks]
        filled_comps = [list(comps) for comps in components_by_frame]

        idx = 0
        while idx < total_len:
            if filled_comps[idx]:
                idx += 1
                continue
            end = idx
            while end < total_len and not filled_comps[end]:
                end += 1
            gap_len = end - idx
            if 0 < gap_len <= self.max_gap and idx > 0 and end < total_len:
                prev_mask = filled_masks[idx - 1]
                next_mask = filled_masks[end]
                if (
                    prev_mask is not None
                    and next_mask is not None
                    and prev_mask.shape == next_mask.shape
                    and _compute_mask_iou(prev_mask, next_mask) >= self.bridge_iou_threshold
                ):
                    bridge = np.maximum(prev_mask, next_mask).astype(np.uint8)
                    bridge_comps = _extract_components(bridge)
                    for fill_idx in range(idx, end):
                        filled_masks[fill_idx] = bridge.copy()
                        filled_comps[fill_idx] = list(bridge_comps)
            idx = end

        return filled_masks, filled_comps

    def _apply_local_envelope_union(
        self,
        masks: list[Optional[np.ndarray]],
        components_by_frame: list[list[_MaskComponent]],
    ) -> list[Optional[np.ndarray]]:
        """Step C：对 ±window 内与当前帧重叠率达标的邻帧连通域做局部 ROI 并集。"""
        total_len = len(masks)
        stabilized: list[Optional[np.ndarray]] = []
        for idx in range(total_len):
            current_mask = masks[idx]
            current_comps = components_by_frame[idx]
            if current_mask is None or not current_comps:
                stabilized.append(current_mask)
                continue

            out = current_mask.copy()
            lo = max(0, idx - self.window)
            hi = min(total_len, idx + self.window + 1)
            for nb_idx in range(lo, hi):
                if nb_idx == idx:
                    continue
                nb_mask = masks[nb_idx]
                if nb_mask is None or nb_mask.shape != current_mask.shape:
                    continue
                for nb_comp in components_by_frame[nb_idx]:
                    matched = False
                    for cur_comp in current_comps:
                        inter = _components_overlap_pixels(nb_comp, cur_comp)
                        if inter > 0 and (inter / max(1, nb_comp.area)) >= self.min_overlap_ratio:
                            matched = True
                            break
                    if matched:
                        roi = out[nb_comp.y1 : nb_comp.y2, nb_comp.x1 : nb_comp.x2]
                        roi[nb_comp.roi_mask] = 255
            stabilized.append(out)
        return stabilized

    def _apply_persistent_envelope_hold(  # noqa: C901
        self,
        masks: list[Optional[np.ndarray]],
    ) -> list[Optional[np.ndarray]]:
        """Step D：静止水印角标持续包络保持，防止副模型低谷期回缩成半截框。"""
        if self.envelope_hold_frames <= 0:
            return masks

        held_outputs: list[Optional[np.ndarray]] = []
        for mask in masks:
            if mask is None or mask.size == 0 or not np.any(mask):
                fill_out: Optional[np.ndarray] = None
                if (
                    mask is not None
                    and mask.size > 0
                    and self.empty_hold_frames > 0
                    and self._held_tracks
                ):
                    if self._last_track_shape is not None and mask.shape != self._last_track_shape:
                        self._held_tracks.clear()
                        self._last_track_shape = None
                    else:
                        hold_candidates = [
                            t
                            for t in self._held_tracks
                            if t.consecutive_hits >= 3 and t.empty_hold_remaining > 0
                        ]
                        if hold_candidates:
                            fill_out = np.zeros(mask.shape, dtype=np.uint8)
                            for track in hold_candidates:
                                c = track.component
                                if c.y2 <= mask.shape[0] and c.x2 <= mask.shape[1]:
                                    roi = fill_out[c.y1 : c.y2, c.x1 : c.x2]
                                    roi[c.roi_mask] = 255
                                track.empty_hold_remaining -= 1
                for track in self._held_tracks:
                    track.ttl -= 1
                self._held_tracks = [t for t in self._held_tracks if t.ttl > 0]
                if not self._held_tracks:
                    self._last_track_shape = None
                held_outputs.append(fill_out if fill_out is not None and np.any(fill_out) else mask)
                continue

            if self._last_track_shape is not None and mask.shape != self._last_track_shape:
                self._held_tracks.clear()
            self._last_track_shape = mask.shape

            cur_comps = _extract_components(mask)
            out = mask.copy()
            matched_track_indices: set[int] = set()
            next_tracks: list[_HeldTrack] = []

            for cur_comp in cur_comps:
                merged_comp = cur_comp
                matched_any = False
                for t_idx, track in enumerate(self._held_tracks):
                    inter = _components_overlap_pixels(cur_comp, track.component)
                    min_area = max(1, min(cur_comp.area, track.component.area))
                    max_allowed_area = max(int(cur_comp.area * 2.5), cur_comp.area + 1)
                    if (inter / min_area) >= 0.45 and track.component.area <= max_allowed_area:
                        matched_any = True
                        matched_track_indices.add(t_idx)
                        track.consecutive_hits += 1
                        track.empty_hold_remaining = self.empty_hold_frames
                        c = track.component
                        if c.y2 <= out.shape[0] and c.x2 <= out.shape[1]:
                            roi = out[c.y1 : c.y2, c.x1 : c.x2]
                            roi[c.roi_mask] = 255
                        if cur_comp.area >= int(c.area * 0.90):
                            merged_comp = _merge_two_components(merged_comp, c)
                            track.component = merged_comp
                            track.ttl = self.envelope_hold_frames
                        else:
                            track.ttl -= 1
                if not matched_any:
                    next_tracks.append(
                        _HeldTrack(
                            component=cur_comp,
                            ttl=self.envelope_hold_frames,
                            consecutive_hits=1,
                            empty_hold_remaining=self.empty_hold_frames,
                        )
                    )

            for t_idx, track in enumerate(self._held_tracks):
                if t_idx not in matched_track_indices:
                    track.ttl -= 1
                if track.ttl > 0:
                    next_tracks.append(track)

            self._held_tracks = next_tracks
            held_outputs.append(out)

        return held_outputs

    def stabilize_batch(self, masks: list[Optional[np.ndarray]]) -> list[Optional[np.ndarray]]:
        """对一批顺序视频帧掩码执行时序稳定，自动利用最多 window 帧跨批尾部上下文。"""
        if not masks:
            return []

        normalized_current = [_ensure_2d_uint8(m) for m in masks]
        prefix: list[Optional[np.ndarray]] = []
        if self._tail_cache:
            # 尺寸不匹配时视为分辨率切换，自动重置尾部缓存与持续包络轨
            expected_shape = next((m.shape for m in normalized_current if m is not None), None)
            if expected_shape is not None and all(
                m is None or m.shape == expected_shape for m in self._tail_cache
            ):
                prefix = [None if m is None else m.copy() for m in self._tail_cache[-self.window :]]
            else:
                self._held_tracks.clear()
                self._last_track_shape = None

        combined = prefix + normalized_current
        components_by_frame = [_extract_components(m) for m in combined]

        filtered_masks, filtered_comps = self._suppress_transient_components(
            combined, components_by_frame
        )
        filled_masks, filled_comps = self._bridge_short_dropouts(filtered_masks, filtered_comps)
        stabilized_all = self._apply_local_envelope_union(filled_masks, filled_comps)

        # 缓存当前批原始末尾帧（最多 window 帧），供下一批边界无缝衔接
        self._tail_cache = [
            None if m is None else m.copy() for m in normalized_current[-self.window :]
        ]

        current_slice = stabilized_all[len(prefix) :]
        return self._apply_persistent_envelope_hold(current_slice)
