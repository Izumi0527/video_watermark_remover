"""进度条样式片段。"""


def progressbar_styles(colors: dict) -> str:
    """进度条样式."""
    return f"""
    QProgressBar {{
        border: none;
        border-radius: 4px;
        background-color: {colors['hover']};
        text-align: center;
        color: {colors['text_primary']};
        font-weight: bold;
        height: 20px;
    }}

    QProgressBar::chunk {{
        background-color: {colors['primary']};
        border-radius: 4px;
    }}

    QProgressBar#detailed_progress_bar {{
        height: 25px;
        font-size: 12px;
        border: 1px solid {colors['border']};
        background-color: {colors['background']};
    }}

    QProgressBar#detailed_progress_bar[phase="loading_models"]::chunk {{ background-color: {colors['info']}; }}
    QProgressBar#detailed_progress_bar[phase="detecting_watermarks"]::chunk {{ background-color: {colors['warning']}; }}
    QProgressBar#detailed_progress_bar[phase="processing_frames"]::chunk {{ background-color: {colors['success']}; }}
    QProgressBar#detailed_progress_bar[phase="merging_audio"]::chunk {{ background-color: {colors.get('accent_purple', '#A78BFA')}; }}
    QProgressBar#detailed_progress_bar[phase="completed"]::chunk {{ background-color: {colors['success']}; }}
    QProgressBar#detailed_progress_bar[phase="error"]::chunk {{ background-color: {colors['error']}; }}
    """
