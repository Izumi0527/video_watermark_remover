"""样式图标路径与深浅背景判定辅助函数。"""

from pathlib import Path


def is_dark_background(hex_color: str) -> bool:
    """根据十六进制背景色估算是否为深色主题。"""
    color = str(hex_color or "").lstrip("#")
    if len(color) != 6:
        return True
    try:
        r, g, b = (int(color[i : i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return True
    return (0.299 * r + 0.587 * g + 0.114 * b) < 128


def get_chevron_icon_path(colors: dict, direction: str = "down") -> str:
    """按主题深浅与方向返回本地静态 chevron SVG 的 POSIX 路径。"""
    suffix = "dark" if is_dark_background(colors.get("background", "#121316")) else "light"
    normalized_direction = "up" if direction == "up" else "down"
    icon_path = (
        Path(__file__).resolve().parents[3]
        / "assets"
        / "icons"
        / f"chevron_{normalized_direction}_{suffix}.svg"
    )
    return icon_path.as_posix()
