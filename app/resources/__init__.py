"""应用内嵌 Qt 资源（由 ``tools/rcc_resources.py`` 生成 ``app_rc.py``）。"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

    # The resource compiler supplies this module only in packaged builds.
    app_rc: ModuleType
