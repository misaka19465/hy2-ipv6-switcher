"""通过标准库 gettext 加载命令行消息目录。"""

import gettext
from pathlib import Path


_ = gettext.translation(
    'hy2-ipalloc', localedir=Path(__file__).with_name('locales'), fallback=True,
).gettext
