"""测试共用的隔离夹具。

为什么需要：``media.iso_dir()`` 默认指向 ``data/images``，开发机上**真实存在**
一整套安装 ISO。菜单测试如果看到它们，就会按真实 ISO 的内容生成条目——
测试结果取决于开发机上放了哪些镜像，这是不可接受的。这里默认把 ISO 目录
隔离到一个独立的临时空目录：

* 打在 ``config.ISO_DIR``（``media.iso_dir()`` 的兜底值）而不是
  ``media.iso_dir()`` 本身：用例自己 ``set_image_dir`` 写 settings、
  或直接 monkeypatch ``media_svc.iso_dir``，都仍然能覆盖本默认值；
* 同时清掉 settings 里的自定义目录，免得开发机上配过的路径漏进来；
* ``eiso`` 的索引是进程级单例，必须一起重置，否则会缓存真实目录的扫描结果。
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_iso_dir(monkeypatch):
    """默认把 ISO 服务目录指向独立临时空目录，避免依赖开发机状态。"""
    from xibmc import config, media as media_svc, storage
    from xibmc.imaging import eiso

    empty = Path(tempfile.mkdtemp(prefix="xibmc-iso-test-"))
    monkeypatch.setattr(config, "ISO_DIR", empty)
    # settings 优先于 config.ISO_DIR，不清掉的话开发机上的自定义路径会漏进来
    storage.set_setting(media_svc.SET_ISO_DIR, "")
    eiso.reset_index()
    yield empty
    storage.set_setting(media_svc.SET_ISO_DIR, "")
    eiso.reset_index()
    shutil.rmtree(empty, ignore_errors=True)


@pytest.fixture
def iso_dir(tmp_path, monkeypatch):
    """把 ISO 服务目录指到 ``tmp_path/images``，供用例往里造微型 ISO。

    与 autouse 的 ``_isolate_iso_dir`` 同一机制，只是目录跟 ``tmp_path``
    走，方便用例断言里面的文件。请求本夹具即可覆盖默认隔离。
    """
    from xibmc import config
    from xibmc.imaging import eiso

    root = tmp_path / "images"
    root.mkdir()
    monkeypatch.setattr(config, "ISO_DIR", root)
    eiso.reset_index()
    yield root
    eiso.reset_index()
