"""静态知识库：服务器机型库 + 主流操作系统镜像库。

这两份数据不依赖数据库，随代码发布；供机型匹配、机型配置查询、装机镜像选择使用。
"""

from .os_images import OS_CATALOG, by_family, family_list, get_os
from .server_models import SERVER_MODELS, delete_custom_model, get_model, match_model, model_list, save_custom_model

__all__ = [
    "SERVER_MODELS",
    "delete_custom_model",
    "save_custom_model",
    "match_model",
    "get_model",
    "model_list",
    "OS_CATALOG",
    "get_os",
    "by_family",
    "family_list",
]
