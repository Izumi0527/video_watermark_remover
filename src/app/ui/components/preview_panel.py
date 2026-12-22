import logging
import time
from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QGroupBox,
    QLabel,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

# 导入图像选择器组件
from ..widgets.image_selector_widget import ImageSelectorWidget


class PreviewPanel(QWidget):
    """
    预览面板组件
    提供图像预览、对比和手动选择功能
    """

    # 信号定义
    manual_selection_changed = pyqtSignal(list)  # 手动选择区域变化

    # 统一预览区留白比例（与 SelectableImageLabel 保持一致）
    _PREVIEW_MARGIN_RATIO = 0.1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.logger = logging.getLogger(__name__)
        self._current_image = None
        self._processed_image = None
        self._original_pixmap: Optional[QPixmap] = None
        self._processed_pixmap: Optional[QPixmap] = None
        self._last_processing_preview_ts = 0.0
        self._init_ui()

    def _init_ui(self):
        """初始化用户界面"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 创建外层分组框 - 模拟截图样式
        self.preview_group = QGroupBox("预览区域")
        self.preview_group.setObjectName("preview_group")

        group_layout = QVBoxLayout(self.preview_group)
        group_layout.setContentsMargins(0, 0, 0, 0)  # 去除所有边距
        group_layout.setSpacing(0)

        # 创建标签页
        self.preview_tabs = QTabWidget()

        # 简单预览标签页
        self._create_simple_preview_tab()

        # 手动选择标签页
        self._create_manual_select_tab()

        # 效果对比标签页
        self._create_comparison_tab()

        group_layout.addWidget(self.preview_tabs)
        layout.addWidget(self.preview_group)

        # 切换标签页或拖动对比分割条时同步按实际可视尺寸刷新缩放
        self.preview_tabs.currentChanged.connect(self._on_preview_tab_changed)
        self.comparison_splitter.splitterMoved.connect(lambda *_: self._refresh_all_previews())

    def _create_simple_preview_tab(self):
        """创建简单预览标签页"""
        self.simple_preview_tab = QWidget()
        simple_layout = QVBoxLayout(self.simple_preview_tab)

        self.preview_area = QLabel("🖼️ 文件预览区域\n\n请选择图片或视频文件进行预览")
        self.preview_area.setObjectName("preview_placeholder")
        self.preview_area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_area.setMinimumSize(200, 180)
        # 使用 Ignored 策略避免 QLabel.sizeHint 反推撑大布局，改由 _render_scaled_pixmap 动态缩放
        self.preview_area.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        simple_layout.addWidget(self.preview_area, 1)

        self.preview_tabs.addTab(self.simple_preview_tab, "📷 简单预览")

    def _create_manual_select_tab(self):
        """创建手动选择标签页"""
        self.manual_select_tab = QWidget()
        manual_layout = QVBoxLayout(self.manual_select_tab)
        manual_layout.setContentsMargins(0, 0, 0, 0)  # 移除容器边距，确保内容充满

        # 使用真正的ImageSelectorWidget替换占位符
        self.image_selector = ImageSelectorWidget()
        self.image_selector.selection_changed.connect(self._on_manual_selection_changed)
        manual_layout.addWidget(self.image_selector, 1)  # 添加伸缩因子，让内容充满容器

        self.preview_tabs.addTab(self.manual_select_tab, "✏️ 手动选择")

    def _create_comparison_tab(self):
        """创建效果对比标签页"""
        self.comparison_tab = QWidget()
        comparison_layout = QVBoxLayout(self.comparison_tab)
        comparison_layout.setContentsMargins(0, 0, 0, 0)  # 移除容器边距，确保内容充满

        # 添加对比信息显示区域
        self.comparison_info_label = QLabel("📊 对比信息：请先处理文件")
        self.comparison_info_label.setObjectName("comparison_info")
        self.comparison_info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.comparison_info_label.setMinimumHeight(28)  # 设置最小高度防止被压缩
        comparison_layout.addWidget(self.comparison_info_label)

        # 创建分割器用于左右对比
        self.comparison_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.comparison_splitter.setMinimumHeight(340)  # 设置分割器最小高度，确保边框闭合

        # 原图区域
        original_frame = self._create_image_frame("📷 原图")
        self.original_image_label = original_frame.findChild(QLabel, "image_label")

        # 处理后区域
        processed_frame = self._create_image_frame("✨ 处理后")
        self.processed_image_label = processed_frame.findChild(QLabel, "image_label")

        self.comparison_splitter.addWidget(original_frame)
        self.comparison_splitter.addWidget(processed_frame)

        # 设置分割器比例
        self.comparison_splitter.setStretchFactor(0, 1)
        self.comparison_splitter.setStretchFactor(1, 1)

        comparison_layout.addWidget(self.comparison_splitter, 1)  # 添加伸缩因子，让内容充满容器

        self.preview_tabs.addTab(self.comparison_tab, "⚖️ 效果对比")

    def _create_image_frame(self, title):
        """创建图像框架"""
        frame = QFrame()
        frame.setObjectName("preview_container")
        frame.setFrameShape(QFrame.Shape.StyledPanel)
        frame.setMinimumHeight(400)  # 增加最小高度
        # 设置frame的size policy
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(8, 8, 8, 8)  # 遵循8dp栅格
        layout.setSpacing(8)  # 遵循8dp栅格

        # 标题
        title_label = QLabel(title)
        title_label.setObjectName("preview_title")  # Add object name for styling
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title_label)

        # 图像显示区域
        image_label = QLabel("暂无文件")
        image_label.setObjectName("image_label")  # 设置对象名以便查找
        image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image_label.setMinimumSize(200, 180)
        # 使用 Ignored 策略配合动态缩放，确保对比双栏与简单/手动预览尺寸比例一致
        image_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        layout.addWidget(image_label, 1)

        return frame

    def _resolve_target_size(self, label: QLabel) -> tuple[int, int]:
        """计算标签的可用缩放尺寸（带统一 0.1 留白比例，与手动选择区域一致）。"""
        rect = label.contentsRect()
        avail_w = rect.width()
        avail_h = rect.height()
        if avail_w < 64 or avail_h < 64:
            # 标签处于未激活 Tab 时尺寸可能尚未完成布局，回退到外层预览容器尺寸
            tabs_rect = self.preview_tabs.contentsRect()
            avail_w = max(avail_w, tabs_rect.width() - 32)
            avail_h = max(avail_h, tabs_rect.height() - 64)
            if label in (self.original_image_label, self.processed_image_label):
                avail_w = max(120, avail_w // 2 - 24)
                avail_h = max(120, avail_h - 64)
        scale_ratio = 1.0 - self._PREVIEW_MARGIN_RATIO
        target_w = max(64, int(avail_w * scale_ratio))
        target_h = max(64, int(avail_h * scale_ratio))
        return target_w, target_h

    def _render_scaled_pixmap(self, label: Optional[QLabel], pixmap: Optional[QPixmap]) -> None:
        """按标签实际可视尺寸平滑等比缩放渲染，避免硬编码小尺寸缩略图。"""
        if label is None or pixmap is None or pixmap.isNull():
            return
        target_w, target_h = self._resolve_target_size(label)
        scaled = pixmap.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        label.setPixmap(scaled)
        label.setText("")

    def _refresh_all_previews(self) -> None:
        """刷新三个预览区域的自适应缩放图像。"""
        if self._original_pixmap is not None and not self._original_pixmap.isNull():
            self._render_scaled_pixmap(self.preview_area, self._original_pixmap)
            self._render_scaled_pixmap(self.original_image_label, self._original_pixmap)
        if self._processed_pixmap is not None and not self._processed_pixmap.isNull():
            self._render_scaled_pixmap(self.processed_image_label, self._processed_pixmap)
        if (
            hasattr(self, "image_selector")
            and self.image_selector.image_label.original_pixmap is not None
        ):
            self.image_selector.image_label._update_scaled_pixmap()

    def _on_preview_tab_changed(self, _index: int) -> None:
        """切换标签页后按新可视尺寸重算缩放。"""
        self._refresh_all_previews()

    def resizeEvent(self, event) -> None:
        """窗口或面板尺寸变化时同步刷新三个预览区域。"""
        super().resizeEvent(event)
        self._refresh_all_previews()

    def set_image(self, image_path):
        """设置预览图像"""
        try:
            pixmap = QPixmap(image_path)
            if not pixmap.isNull():
                self._original_pixmap = pixmap
                self._render_scaled_pixmap(self.preview_area, pixmap)
                self._render_scaled_pixmap(self.original_image_label, pixmap)

                self._current_image = image_path
                self.logger.info(f"Image preview updated: {image_path}")
            else:
                self.logger.error(f"Failed to load image: {image_path}")
        except Exception as e:
            self.logger.error(f"Error setting preview image: {e}")

    def set_image_from_array(self, image_array):
        """从 numpy 数组设置预览图像（RGB 格式，用于视频第一帧）"""
        try:
            import numpy as np
            from PyQt6.QtGui import QImage

            if image_array.dtype != np.uint8:
                image_array = (image_array * 255).astype(np.uint8)
            contiguous_array = np.ascontiguousarray(image_array)

            h, w, _c = contiguous_array.shape
            bytes_per_line = 3 * w
            q_image = QImage(
                contiguous_array.data, w, h, bytes_per_line, QImage.Format.Format_RGB888
            ).copy()
            pixmap = QPixmap.fromImage(q_image)

            if not pixmap.isNull():
                self._original_pixmap = pixmap
                self._render_scaled_pixmap(self.preview_area, pixmap)
                self._render_scaled_pixmap(self.original_image_label, pixmap)

                self.logger.info("Video first frame preview set")
            else:
                self.logger.error("Failed to create pixmap from array")
        except Exception as e:
            self.logger.error(f"Error setting image from array: {e}")

    def show_video_placeholder(self, video_path):
        """显示视频文件占位符信息"""
        try:
            import cv2

            cap = None
            try:
                cap = cv2.VideoCapture(video_path)
                if cap.isOpened():
                    fps = cap.get(cv2.CAP_PROP_FPS)
                    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                    duration = frame_count / fps if fps > 0 else 0
                    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

                    placeholder_text = (
                        f"🎬 视频文件\n\n"
                        f"分辨率: {width}x{height}\n"
                        f"帧率: {fps:.2f} fps\n"
                        f"总帧数: {frame_count}\n"
                        f"时长: {duration:.2f} 秒"
                    )
                else:
                    placeholder_text = "🎬 视频文件\n\n无法读取视频信息"
            finally:
                if cap is not None:
                    cap.release()

            self.preview_area.clear()
            self.preview_area.setText(placeholder_text)
            # 使用属性选择器而不是内联样式
            self.preview_area.setProperty("state", "video")
            style = self.preview_area.style()
            if style is not None:
                style.unpolish(self.preview_area)
                style.polish(self.preview_area)
            self.logger.info(f"Video placeholder shown for: {video_path}")
        except Exception as e:
            self.logger.error(f"Error showing video placeholder: {e}")

    def set_processed_image(self, processed_pixmap, processing_info=None):
        """设置处理后的图像"""
        if processed_pixmap and not processed_pixmap.isNull():
            self._processed_pixmap = processed_pixmap
            self._processed_image = processed_pixmap
            self._render_scaled_pixmap(self.processed_image_label, processed_pixmap)

            # 更新对比信息显示
            self._update_comparison_info(processing_info)

            # 自动切换到对比标签页并按新可视尺寸刷新双栏
            self.preview_tabs.setCurrentWidget(self.comparison_tab)
            self._refresh_all_previews()
            self.logger.info("Processed image preview updated")

    def update_processing_preview_from_bgr(self, frame_bgr) -> None:
        """
        处理过程中实时更新“处理后”预览图。

        说明：
        - 输入为 OpenCV 常见的 BGR numpy 数组
        - 这里做 BGR -> RGB 转换，并对刷新频率做简单节流，避免 UI 卡顿
        """
        try:
            if frame_bgr is None:
                return

            now = time.monotonic()
            if now - self._last_processing_preview_ts < 0.12:
                return
            self._last_processing_preview_ts = now

            if not hasattr(frame_bgr, "shape") or len(frame_bgr.shape) != 3:
                return

            h, w, c = frame_bgr.shape
            if h <= 0 or w <= 0 or c < 3:
                return

            # BGR -> RGB（确保连续内存避免 QImage 行错位或花屏）
            import numpy as np
            from PyQt6.QtGui import QImage, QPixmap

            frame_rgb = np.ascontiguousarray(frame_bgr[:, :, :3][:, :, ::-1])
            bytes_per_line = 3 * w
            q_image = QImage(
                frame_rgb.data, w, h, bytes_per_line, QImage.Format.Format_RGB888
            ).copy()
            pixmap = QPixmap.fromImage(q_image)
            if pixmap.isNull():
                return

            self._processed_pixmap = pixmap
            self._render_scaled_pixmap(self.processed_image_label, pixmap)

        except Exception as e:
            self.logger.debug(f"更新处理中预览失败: {e}")

    def clear_preview(self):
        """清空预览"""
        self.preview_area.clear()
        self.preview_area.setText("🖼️ 文件预览区域\n\n请选择图片或视频文件进行预览")

        self.original_image_label.clear()
        self.original_image_label.setText("暂无文件")

        self.processed_image_label.clear()
        self.processed_image_label.setText("暂无文件")

        # 重置对比信息显示
        self.reset_comparison_display()

        self._current_image = None
        self._processed_image = None
        self._original_pixmap = None
        self._processed_pixmap = None

    def get_current_tab_index(self):
        """获取当前标签页索引"""
        return self.preview_tabs.currentIndex()

    def set_current_tab_index(self, index):
        """设置当前标签页"""
        if 0 <= index < self.preview_tabs.count():
            self.preview_tabs.setCurrentIndex(index)

    # 手动选择功能相关方法
    def _on_manual_selection_changed(self, selections):
        """处理手动选择区域变化"""
        self.logger.debug(f"Manual selection changed: {len(selections)} regions")
        # 发射信号给主窗口
        self.manual_selection_changed.emit(selections)

    def set_manual_selection_image(self, image_path):
        """为手动选择设置图像"""
        try:
            success = self.image_selector.setImage(image_path)
            if success:
                self.logger.info(f"Manual selection image set: {image_path}")
            else:
                self.logger.warning(f"Failed to set manual selection image: {image_path}")
            return success
        except Exception as e:
            self.logger.error(f"Error setting manual selection image: {e}")
            return False

    def set_manual_selection_image_from_array(self, image_array, color_format: str = "rgb"):
        """从数组为手动选择设置图像（默认 RGB，可显式指定 bgr）。"""
        try:
            success = self.image_selector.setImageFromArray(image_array, color_format=color_format)
            if success:
                self.logger.info("Manual selection image set from array")
            else:
                self.logger.warning("Failed to set manual selection image from array")
            return success
        except Exception as e:
            self.logger.error(f"Error setting manual selection image from array: {e}")
            return False

    def get_manual_selections(self):
        """获取手动选择的区域"""
        try:
            selections = self.image_selector.getSelections()
            self.logger.debug(f"Retrieved {len(selections)} manual selections")
            return selections
        except Exception as e:
            self.logger.error(f"Error getting manual selections: {e}")
            return []

    def clear_manual_selections(self):
        """清空手动选择"""
        try:
            self.image_selector.clearSelections()
            self.logger.info("Manual selections cleared")
        except Exception as e:
            self.logger.error(f"Error clearing manual selections: {e}")

    def switch_to_manual_tab(self):
        """切换到手动选择标签页"""
        self.preview_tabs.setCurrentWidget(self.manual_select_tab)
        self.logger.debug("Switched to manual selection tab")

    # 预览对比功能增强方法
    def _update_comparison_info(self, processing_info=None):
        """更新对比信息显示"""
        if processing_info:
            # 从处理信息中提取统计数据
            method = processing_info.get("detection_method", "未知")
            regions_count = processing_info.get("manual_regions_count", 0) or processing_info.get(
                "auto_regions_count", 0
            )
            process_time = processing_info.get("processing_time", 0)

            # 格式化显示信息
            info_text = f"📊 处理完成 | 方法: {method}"
            if regions_count > 0:
                info_text += f" | 处理区域: {regions_count}个"
            if process_time > 0:
                info_text += f" | 耗时: {process_time:.2f}秒"

            self.comparison_info_label.setText(info_text)
        else:
            # 基本的完成信息
            self.comparison_info_label.setText("✅ 文件处理完成 - 对比效果如下")

        # 使用属性选择器设置成功状态
        self._set_comparison_state("success")

    def show_processing_progress(self, message: str = "⏳ 正在处理文件，请稍候..."):
        """显示处理中的进度状态"""
        self.comparison_info_label.setText(message)
        # 使用属性选择器设置处理中状态
        self._set_comparison_state("processing")

    def reset_comparison_display(self):
        """重置对比显示状态"""
        self.comparison_info_label.setText("📊 对比信息：请先处理文件")
        # 使用属性选择器重置为默认状态
        self._set_comparison_state("")

        # 清空处理后图像
        self.processed_image_label.clear()
        self.processed_image_label.setText("暂无文件")
        self._processed_image = None
        self._processed_pixmap = None

    def _set_comparison_state(self, state: str):
        """设置对比信息标签的状态（用于样式切换）"""
        self.comparison_info_label.setProperty("state", state)
        # 强制刷新样式
        style = self.comparison_info_label.style()
        if style is not None:
            style.unpolish(self.comparison_info_label)
            style.polish(self.comparison_info_label)

    def switch_to_comparison_tab(self):
        """切换到对比标签页"""
        self.preview_tabs.setCurrentWidget(self.comparison_tab)
        self.logger.debug("Switched to comparison tab")
