"""按钮样式片段。"""


def button_styles(colors: dict) -> str:
    """按钮样式."""
    on_primary = colors.get("on_primary", "#FFFFFF")
    success_hover = colors.get("success_hover", colors["success"])
    success_pressed = colors.get("success_pressed", colors["success"])
    error_hover = colors.get("error_hover", colors["error"])
    error_pressed = colors.get("error_pressed", colors["error"])
    accent_text = colors.get("accent_text", colors["primary"])
    return f"""
    QPushButton {{
        background-color: {colors['surface']};
        color: {colors['text_primary']};
        border: 1px solid {colors['border']};
        border-radius: 6px;
        padding: 8px 16px;
        font-weight: 500;
        min-height: 25px;
    }}

    QPushButton:hover {{
        background-color: {colors['hover']};
        border-color: {colors['primary_light']};
    }}

    QPushButton:pressed {{
        background-color: {colors['primary_dark']};
        color: {on_primary};
    }}

    QPushButton:disabled {{
        background-color: {colors['surface']};
        color: {colors['text_disabled']};
        border-color: {colors['border']};
    }}

    QPushButton#btn_start {{
        background-color: {colors['success']};
        color: {on_primary};
        border: none;
        font-size: 14px;
        font-weight: bold;
    }}

    QPushButton#btn_start:hover {{ background-color: {success_hover}; }}
    QPushButton#btn_start:pressed {{ background-color: {success_pressed}; }}

    QPushButton#btn_start:disabled {{
        background-color: {colors['surface']};
        color: {colors['text_disabled']};
        border: 1px solid {colors['border']};
    }}

    QPushButton#btn_stop {{
        background-color: {colors['error']};
        color: {on_primary};
        border: none;
        font-size: 14px;
        font-weight: bold;
    }}

    QPushButton#btn_stop:hover {{ background-color: {error_hover}; }}
    QPushButton#btn_stop:pressed {{ background-color: {error_pressed}; }}

    QPushButton#btn_stop:disabled {{
        background-color: {colors['surface']};
        color: {colors['text_disabled']};
        border: 1px solid {colors['border']};
    }}

    QPushButton[class="primary"] {{
        background-color: {colors['primary']};
        color: white;
        border: none;
        font-weight: bold;
    }}

    QPushButton[class="primary"]:hover {{ background-color: {colors['primary_light']}; }}
    QPushButton[class="primary"]:pressed {{ background-color: {colors['primary_dark']}; }}

    QPushButton#btn_import {{
        font-size: 13px;
        min-height: 16px;
        padding: 8px 12px;
    }}

    QPushButton#primary {{
        background-color: {colors['primary']};
        color: white;
        border: none;
        font-weight: bold;
    }}

    QPushButton#primary:hover {{ background-color: {colors['primary_light']}; }}
    QPushButton#primary:pressed {{ background-color: {colors['primary_dark']}; }}
    QPushButton#primary:disabled {{ background-color: {colors['text_disabled']}; }}

    QPushButton#success {{
        background-color: {colors['success']};
        color: {on_primary};
        border: none;
        font-weight: bold;
    }}

    QPushButton#success:hover {{ background-color: {success_hover}; }}
    QPushButton#success:pressed {{ background-color: {success_pressed}; }}

    QPushButton#danger {{
        background-color: {colors['error']};
        color: {on_primary};
        border: none;
        font-weight: bold;
    }}

    QPushButton#danger:hover {{ background-color: {error_hover}; }}
    QPushButton#danger:pressed {{ background-color: {error_pressed}; }}

    QPushButton#btn_clear {{
        background-color: {colors['surface']};
        color: {colors['text_primary']};
        border: 1px solid {colors['border']};
        min-height: 16px;
        padding: 8px 12px;
    }}

    QPushButton#btn_clear_log, QPushButton#btn_save_log {{
        background-color: {colors['surface']};
        color: {colors['text_primary']};
        border: 1px solid {colors['border']};
        border-radius: 8px;
        min-height: 18px;
        padding: 5px 12px;
    }}

    QPushButton#btn_clear:hover, QPushButton#btn_clear_log:hover, QPushButton#btn_save_log:hover {{
         border-color: {colors['primary']};
         color: {accent_text};
    }}

    QPushButton#btn_export, QPushButton#btn_theme_toggle {{
        min-height: 16px;
        padding: 8px 12px;
    }}
    """
