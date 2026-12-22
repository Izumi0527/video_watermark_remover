import logging
import os
from datetime import datetime
from typing import TYPE_CHECKING, Dict, Optional

from PyQt6.QtCore import Qt, pyqtSlot
from PyQt6.QtGui import QCursor, QFont, QTextCursor
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from ...config.styles.manager import ModernStyleManager

from .log_rendering import LogEntry, render_log_document_html, render_log_entry_html

_LOG_LEVEL_PRIORITY = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
}


class LogPanel(QWidget):
    """
    日志面板组件
    显示实时处理日志和状态信息
    """

    def __init__(self, parent=None, style_manager: Optional["ModernStyleManager"] = None):
        super().__init__(parent)
        self.logger = logging.getLogger(__name__)
        self._max_lines = 1000  # 最大显示行数
        self._log_entries: list[LogEntry] = []
        self._style_manager = style_manager
        self._init_ui()
        self._setup_log_handler()

    def set_style_manager(self, style_manager: "ModernStyleManager") -> None:
        """
        设置样式管理器引用

        Args:
            style_manager: ModernStyleManager 实例
        """
        self._style_manager = style_manager
        self.refresh_log_view()

    def _should_display_entry(self, entry_level: str) -> bool:
        """根据当前日志级别下拉选项判断是否展示该条目。"""
        if not hasattr(self, "log_level_combo") or self.log_level_combo is None:
            return True
        threshold_name = self.log_level_combo.currentText().upper()
        threshold = _LOG_LEVEL_PRIORITY.get(threshold_name, _LOG_LEVEL_PRIORITY["INFO"])
        level_value = _LOG_LEVEL_PRIORITY.get(entry_level.upper(), _LOG_LEVEL_PRIORITY["INFO"])
        return level_value >= threshold

    def _filtered_entries(self) -> list[LogEntry]:
        return [entry for entry in self._log_entries if self._should_display_entry(entry.level)]

    def refresh_log_view(self) -> None:
        """按当前主题和级别过滤重新渲染日志内容。"""
        if not hasattr(self, "log_text_edit") or self.log_text_edit is None:
            return

        log_colors = self._get_log_colors()
        html = render_log_document_html(self._filtered_entries(), log_colors)
        self.log_text_edit.setHtml(html)

        cursor = self.log_text_edit.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.log_text_edit.setTextCursor(cursor)

        if self.auto_scroll_checkbox.isChecked():
            self.log_text_edit.ensureCursorVisible()

    def _get_log_colors(self) -> Dict[str, str]:
        """
        获取当前主题的日志颜色

        Returns:
            日志颜色映射字典
        """
        if self._style_manager is not None:
            colors = self._style_manager.colors
            return {
                "DEBUG": colors.get("log_debug", "#888888"),
                "INFO": colors.get("log_info", colors.get("text_primary", "#FFFFFF")),
                "WARNING": colors.get("log_warning", "#FFAA00"),
                "ERROR": colors.get("log_error", "#FF4444"),
                "TIMESTAMP": colors.get("log_timestamp", "#888888"),
                "MESSAGE": colors.get("text_primary", "#FFFFFF"),
            }
        else:
            # 无 style_manager 时使用中性高对比回退色，避免亮/暗底不可读
            return {
                "DEBUG": "#7C8598",
                "INFO": "#4B5563",
                "WARNING": "#D97706",
                "ERROR": "#DC2626",
                "TIMESTAMP": "#6B7280",
                "MESSAGE": "#4B5563",
            }

    def _init_ui(self):
        """初始化用户界面"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)  # 统一顶部边距为0，确保与左侧预览区域对齐
        layout.setSpacing(0)  # 统一间距设置

        # 限制日志面板的最大高度，让窗口更紧凑
        self.setMaximumHeight(280)

        # 创建日志显示组
        log_group = QGroupBox("处理日志")
        log_group.setObjectName("log_group")

        log_layout = QVBoxLayout(log_group)
        log_layout.setContentsMargins(6, 0, 6, 8)
        log_layout.setSpacing(6)

        # 日志控制栏
        self._create_log_controls(log_layout)

        # 日志文本区域
        self._create_log_text_area(log_layout)

        layout.addWidget(log_group)

    def _create_log_controls(self, parent_layout):
        """创建日志控制栏"""
        controls_layout = QHBoxLayout()
        controls_layout.setContentsMargins(6, 6, 6, 0)
        controls_layout.setSpacing(8)

        # 日志级别选择
        level_label = QLabel("日志级别:")
        level_label.setFixedHeight(34)
        level_label.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        controls_layout.addWidget(level_label)

        self.log_level_combo = QComboBox()
        self.log_level_combo.setObjectName("log_toolbar_combo")
        self.log_level_combo.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        self.log_level_combo.setCurrentText("INFO")
        self.log_level_combo.setFixedHeight(34)
        self.log_level_combo.setFixedWidth(96)
        self.log_level_combo.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        if self.log_level_combo.view() is not None:
            self.log_level_combo.view().setObjectName("log_toolbar_combo_view")
            self.log_level_combo.view().setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.log_level_combo.setToolTip("控制日志面板显示的最低日志等级。")
        self.log_level_combo.currentTextChanged.connect(self._on_log_level_changed)
        controls_layout.addWidget(self.log_level_combo)

        controls_layout.addStretch()

        # 自动滚动选项
        self.auto_scroll_checkbox = QCheckBox("自动滚动")
        self.auto_scroll_checkbox.setObjectName("log_toolbar_checkbox")
        self.auto_scroll_checkbox.setChecked(True)
        self.auto_scroll_checkbox.setFixedHeight(34)
        self.auto_scroll_checkbox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        controls_layout.addWidget(self.auto_scroll_checkbox)

        # 清空日志按钮
        self.btn_clear_log = QPushButton("清空")
        self.btn_clear_log.setObjectName("btn_clear_log")
        self.btn_clear_log.clicked.connect(self._clear_log)
        self.btn_clear_log.setFixedHeight(34)
        self.btn_clear_log.setMaximumWidth(60)
        self.btn_clear_log.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        controls_layout.addWidget(self.btn_clear_log)

        # 保存日志按钮
        self.btn_save_log = QPushButton("保存")
        self.btn_save_log.setObjectName("btn_save_log")
        self.btn_save_log.clicked.connect(self._save_log)
        self.btn_save_log.setFixedHeight(34)
        self.btn_save_log.setMaximumWidth(60)
        self.btn_save_log.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        controls_layout.addWidget(self.btn_save_log)

        parent_layout.addLayout(controls_layout)

    def _create_log_text_area(self, parent_layout):
        """创建日志文本显示区域"""
        self.log_text_edit = QTextEdit()
        self.log_text_edit.setReadOnly(True)
        self.log_text_edit.setMinimumHeight(200)
        self.log_text_edit.document().setDocumentMargin(10)

        # 设置字体
        font = QFont("Consolas", 10)
        if not font.exactMatch():
            font = QFont("Courier New", 10)
        self.log_text_edit.setFont(font)

        # 设置样式
        self.log_text_edit.setObjectName("log_output")

        parent_layout.addWidget(self.log_text_edit)

        # 添加初始日志
        self._add_log_message("INFO", "🚀 日志系统已启动")

    def _setup_log_handler(self):
        """设置日志处理器"""
        # 这里可以添加自定义的日志处理器
        # 将日志消息重定向到本面板
        pass

    def _on_log_level_changed(self, level):
        """日志级别变化处理并刷新过滤视图"""
        self.logger.info(f"Log level changed to: {level}")
        self.refresh_log_view()

    def _clear_log(self):
        """清空日志"""
        self._log_entries.clear()
        self._add_log_message("INFO", "📝 日志已清空")

    def _save_log(self):
        """保存日志到文件"""
        try:
            os.makedirs("logs", exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"logs/processing_log_{timestamp}.txt"

            with open(filename, "w", encoding="utf-8") as f:
                f.write(self.log_text_edit.toPlainText())

            self._add_log_message("INFO", f"📁 日志已保存到: {filename}")
        except Exception as e:
            self._add_log_message("ERROR", f"❌ 保存日志失败: {str(e)}")

    def _add_log_message(self, level, message):
        """添加日志消息（优先增量追加，超上限时全量重建）"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        entry = LogEntry(timestamp=timestamp, level=level, message=message)
        self._log_entries.append(entry)

        trimmed = len(self._log_entries) > self._max_lines
        if trimmed:
            self._limit_log_lines()
            self.refresh_log_view()
            return

        if not self._should_display_entry(entry.level):
            return

        if hasattr(self, "log_text_edit") and self.log_text_edit is not None:
            entry_html = render_log_entry_html(entry, self._get_log_colors())
            self.log_text_edit.append(entry_html)
            if self.auto_scroll_checkbox.isChecked():
                cursor = self.log_text_edit.textCursor()
                cursor.movePosition(QTextCursor.MoveOperation.End)
                self.log_text_edit.setTextCursor(cursor)
                self.log_text_edit.ensureCursorVisible()

    def _limit_log_lines(self):
        """限制日志行数"""
        if len(self._log_entries) > self._max_lines:
            self._log_entries = self._log_entries[-self._max_lines :]

    @pyqtSlot(str)
    def add_info_log(self, message):
        """添加信息日志"""
        self._add_log_message("INFO", message)

    @pyqtSlot(str)
    def add_warning_log(self, message):
        """添加警告日志"""
        self._add_log_message("WARNING", message)

    @pyqtSlot(str)
    def add_error_log(self, message):
        """添加错误日志"""
        self._add_log_message("ERROR", message)

    @pyqtSlot(str)
    def add_debug_log(self, message):
        """添加调试日志"""
        if self.log_level_combo.currentText() == "DEBUG":
            self._add_log_message("DEBUG", message)

    def add_status_message(self, message):
        """添加状态消息（信息级别）"""
        self.add_info_log(f"📊 {message}")

    def add_progress_message(self, message):
        """添加进度消息"""
        self.add_info_log(f"⏳ {message}")

    def add_success_message(self, message):
        """添加成功消息"""
        self.add_info_log(f"✅ {message}")

    def add_error_message(self, message):
        """添加错误消息"""
        self.add_error_log(f"❌ {message}")
