from pathlib import Path
from types import SimpleNamespace

from xibmc import stress_sources


def test_source_dependency_status_detects_cuda(monkeypatch, tmp_path):
    cuda = tmp_path / "cuda" / "bin" / "nvcc"
    cuda.parent.mkdir(parents=True)
    cuda.write_text("nvcc")
    monkeypatch.setenv("CUDA_PATH", str(cuda.parent.parent))
    monkeypatch.setattr(stress_sources.shutil, "which", lambda name: "/usr/bin/gcc" if name == "gcc" else None)
    status = stress_sources._dependency_status("gcc, make, CUDA Toolkit (nvcc)")
    assert status[0]["configured"] is True
    assert status[1]["configured"] is False
    assert status[2]["configured"] is True
    assert status[2]["detail"] == str(cuda)


def test_empty_dependencies_are_reported_as_missing(monkeypatch):
    monkeypatch.setattr(stress_sources.shutil, "which", lambda name: None)
    source = stress_sources._public({"id": "source", "name": "custom", "dependencies": ""})
    assert source["dependency_status"] == []
def test_precompiled_binary_cache_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(stress_sources, "_ROOT", tmp_path)
    source_id = "source-1"
    local = tmp_path / "fio"
    local.write_bytes(b"binary")

    class Transport:
        def run(self, command, timeout=0):
            return SimpleNamespace(stdout="openeuler\n22.03\nx86_64\n")

        def fetch(self, remote, local_path):
            Path(local_path).write_bytes(b"binary")
            return 6

    transport = Transport()
    platform = stress_sources.target_platform(transport)
    assert platform == {"os_family": "openeuler", "os_version": "22.03", "arch": "x86_64"}
    stress_sources.save_precompiled(source_id, transport, "/tmp/fio", "fio", platform)
    cached = stress_sources.find_precompiled(source_id, platform, "fio")
    assert cached and cached["size_bytes"] == 6
    assert stress_sources.find_precompiled(source_id, {**platform, "arch": "aarch64"}, "fio") is None
    assert stress_sources.precompiled_files(source_id)[0]["binary_name"] == "fio"


def test_source_variant_uses_its_own_build_command(monkeypatch):
    from xibmc import stress_tools
    monkeypatch.setattr(stress_sources, "get_source", lambda source_id: {"name": "fio", "kinds": ["disk"]})
    tool = {"id": "combined", "name": "combined", "source_id": "fio-source", "kinds": ["disk"], "build_command": "make stress-ng && make gpu_burn && make fio", "command": "wrong", "kind_commands": {}}
    variant = stress_tools.tool_source_variants(tool)[0]
    assert "stress-ng" not in variant["build_command"]
    assert "gpu_burn" not in variant["build_command"]
    assert "FIO-VERSION-GEN" in variant["build_command"]
