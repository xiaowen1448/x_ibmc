"""远端日志拉取：Linux 走 SSH，Windows 走 OpenSSH/WinRM，隔离网络走推送。

对外只暴露少量入口，路由层与启动层都从这里取：

- :func:`start` / :func:`enqueue` / :func:`cancel`：后台执行器（service）
- :func:`run_job` / :func:`cleanup`：单次采集（runner）
- :func:`source_catalog` / :func:`resolve_sources` / :func:`default_keys`：源定义（sources）
- :func:`probe_transports` / :func:`pick_transport`：传输探测（probe）
- :func:`render_push_script` / :func:`push_install_hint`：推送脚本（agent_script）
"""

from __future__ import annotations

from . import agent_script, archives, probe, runner, service, sources, transports
from .agent_script import describe as push_describe
from .agent_script import push_install_hint, render_push_script, script_media_type, script_name
from .archives import entries as archive_entries
from .archives import read_entry, entry_size
from .probe import pick_transport, probe_transports
from .runner import cleanup, job_root, run_job
from .service import cancel, enqueue, start, status
from .sources import ALL_SOURCES, DEFAULT_SOURCES, default_keys, resolve_sources, source_catalog

__all__ = [
    "agent_script", "archives", "probe", "runner", "service", "sources", "transports",
    "ALL_SOURCES", "DEFAULT_SOURCES", "archive_entries", "cancel", "cleanup",
    "default_keys", "enqueue", "entry_size", "job_root", "pick_transport", "probe_transports",
    "push_describe", "push_install_hint", "read_entry", "render_push_script",
    "resolve_sources", "run_job", "script_media_type", "script_name",
    "source_catalog", "start", "status",
]
