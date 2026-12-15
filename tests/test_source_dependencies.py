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
