from xibmc import domestic_gpu_profiles, storage


def test_domestic_gpu_profiles_cover_ascend_and_support_custom_versions(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "domestic-gpu.db")
    storage.init_db()
    profiles = domestic_gpu_profiles.list_profiles()
    assert any(item["driver_version"] == "24.1.rc3" and item["cann_version"] == "8.0.RC3" for item in profiles)
    assert {item["arch"] for item in profiles} == {"x86_64", "aarch64"}
    created = domestic_gpu_profiles.save_profile({
        "name": "Ascend custom", "gpu_models": ["Ascend 910B", "Ascend 910B2"],
        "systems": ["openeuler2203sp4"], "arch": "aarch64",
        "driver_version": "25.0.0", "cann_version": "8.1.0",
        "firmware_cann_version_id": "firmware-version", "firmware_cann_version": "9.2.3",
        "ascend_user": "HwHiAiUser", "ascend_group": "HwHiAiUser",
    })
    assert created["id"].startswith("domestic-")
    assert domestic_gpu_profiles.get_profile(created["id"])["cann_version"] == "8.1.0"
    assert domestic_gpu_profiles.get_profile(created["id"])["firmware_cann_version"] == "9.2.3"
    assert domestic_gpu_profiles.delete_profile(created["id"]) is True


def test_builtin_domestic_profiles_can_be_edited_and_deleted(tmp_path, monkeypatch):
    from xibmc import domestic_gpu_profiles, storage

    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "domestic-gpu.db")
    storage.init_db()
    builtin = domestic_gpu_profiles.list_profiles()[0]
    updated = domestic_gpu_profiles.update_profile(builtin["id"], {**builtin, "driver_version": "custom-driver"})
    assert updated["driver_version"] == "custom-driver"
    assert domestic_gpu_profiles.get_profile(builtin["id"])["driver_version"] == "custom-driver"
    assert domestic_gpu_profiles.delete_profile(builtin["id"]) is True
    assert all(item["id"] != builtin["id"] for item in domestic_gpu_profiles.list_profiles())


def test_ascend_catalog_extracts_only_runfile_links():
    from xibmc.ascend_catalog import _arch, _runfiles

    assert _arch("AArch64") == "aarch64"
    assert _arch("X86_64") == "x86_64"
    html = 'wget https://example.com/Ascend-cann-toolkit_9.2.3_linux-aarch64.run\nwget https://example.com/Ascend-hdk-950-npu-driver_25.6.rc5_linux-aarch64.run\napt-get install cuda'
    assert _runfiles(html) == [
        "https://example.com/Ascend-cann-toolkit_9.2.3_linux-aarch64.run",
        "https://example.com/Ascend-hdk-950-npu-driver_25.6.rc5_linux-aarch64.run",
    ]


def test_legacy_driver_options_follow_model_cann_and_architecture(monkeypatch):
    from xibmc import ascend_catalog

    cann_id = "7a2975af8318444a821d2575bb9b90dc"
    package_id = "f1ac817b236342ab968cb360fe302b7a"

    def fake_get(path, params, referer):
        if path.endswith("getCannVersion"):
            return [{"cannId": cann_id, "cannVersion": "8.3.RC1"}]
        if path.endswith("getFirmwareVersion"):
            return ["Ascend HDK 25.2.0"]
        if path.endswith("queryResourceCenterList"):
            return [
                {"packageId": "firmware", "packageName": "Ascend-hdk-310p-npu-firmware.run", "softwareType": "run", "cpuArchitecture": "AArch64"},
                {"packageId": package_id, "packageName": "Ascend-hdk-310p-npu-driver_25.2.0_linux-aarch64.run", "softwareType": "run", "cpuArchitecture": "AArch64", "downloadUrl": "https://example.com/driver.run"},
                {"packageId": "x86", "packageName": "Ascend-hdk-310p-npu-driver_25.2.0_linux-x86_64.run", "softwareType": "run", "cpuArchitecture": "X86_64", "downloadUrl": "https://example.com/x86.run"},
            ]
        raise AssertionError(path)

    monkeypatch.setattr(ascend_catalog, "_get", fake_get)
    monkeypatch.setattr(ascend_catalog, "_firmware_tree", lambda: [{"id": "d500", "name": "310P 系列产品"}])
    monkeypatch.setattr(ascend_catalog, "_legacy_models", lambda hardware_id: [{"product_id": "1", "model_id": "20", "hardware_id": "d500"}])

    options = ascend_catalog._legacy_driver_options("d500", "aarch64", cann_id, "8.3.RC1")

    assert len(options) == 1
    assert options[0]["driver_id"] == package_id
    assert options[0]["cann_name"] == "8.3.RC1"
    assert options[0]["driver_name"] == "Ascend HDK 25.2.0"
    assert options[0]["source"] == "legacy"
    assert options[0]["model_id"] == "20"


def test_legacy_resolve_uses_selected_driver_without_current_cann_api(monkeypatch):
    from xibmc import ascend_catalog

    cann_id = "7a2975af8318444a821d2575bb9b90dc"
    package_id = "f1ac817b236342ab968cb360fe302b7a"
    monkeypatch.setattr(ascend_catalog, "_cann_versions", lambda: [{"versionId": 845, "versionName": "9.2.5"}])
    monkeypatch.setattr(ascend_catalog, "_legacy_cann_versions", lambda hardware_id: [{"versionId": cann_id, "versionName": "8.3.RC1"}])
    monkeypatch.setattr(ascend_catalog, "_legacy_driver_options", lambda *args: [{
        "driver_id": package_id, "driver_name": "Ascend HDK 25.2.0", "cann_name": "8.3.RC1",
        "hardware_name": "310P 系列产品", "package_name": "driver.run", "url": "https://example.com/driver.run",
        "source": "legacy",
    }])

    result = ascend_catalog.resolve({
        "cann_version_id": cann_id, "hardware_id": "d500", "arch": "aarch64", "driver_id": package_id,
    })

    assert result["driver_url"] == "https://example.com/driver.run"
    assert result["driver_version"] == "Ascend HDK 25.2.0"
    assert result["cann_version"] == "8.3.RC1"


def test_hardware_dropdown_shows_only_product_series(monkeypatch):
    from xibmc import ascend_catalog

    monkeypatch.setattr(ascend_catalog, "_get", lambda *args: [])
    options = ascend_catalog._catalog_hardware_options([{"id": "d500", "name": "310P 系列产品", "type": "hardware"}])

    assert [item["id"] for item in options] == ["d500"]
    assert all(not item["id"].startswith("compat-") for item in options)


def test_hardware_dropdown_uses_configured_series_order():
    from xibmc.ascend_catalog import _catalog_hardware_options

    names = {
        "d806": "950PR/DT 系列产品", "d803": "A3 系列产品", "d802": "A2 系列产品",
        "d801": "910 系列产品", "d500": "310P 系列产品", "d105": "310B 系列产品",
    }
    tree = [{"id": hardware_id, "name": name, "type": "hardware", "children": []} for hardware_id, name in reversed(list(names.items()))]
    tree.append({"id": "d999", "name": "其他系列", "type": "hardware", "children": []})

    options = _catalog_hardware_options(tree)

    assert [item["id"] for item in options] == ["d806", "d803", "d802", "d801", "d500", "d105"]
    assert [item["name"] for item in options] == list(names.values())


def test_options_fall_back_to_latest_cann_with_matching_driver(monkeypatch):
    from xibmc import ascend_catalog

    versions = [{"versionId": 999, "versionName": "9.9.0"}, {"versionId": 828, "versionName": "9.2.1"}]
    driver = {"cann_name": "9.2.1", "driver_name": "Ascend HDK 26.2.RC1", "driver_id": "31"}
    monkeypatch.setattr(ascend_catalog, "_cann_versions", lambda: versions)
    monkeypatch.setattr(ascend_catalog, "_driver_options", lambda hardware_id="", arch="", cann_version_name="": [driver] if cann_version_name in ("", "9.2.1") else [])
    monkeypatch.setattr(ascend_catalog, "_cann_tree", lambda version_id: [])
    monkeypatch.setattr(ascend_catalog, "_catalog_hardware_options", lambda tree: [])
    monkeypatch.setattr(ascend_catalog, "_legacy_cann_versions", lambda hardware_id: [])

    result = ascend_catalog.options(999, "d802", "aarch64")

    assert result["selected_cann_version_id"] == "828"
    assert result["driver_options"] == [driver]


def test_legacy_all_aggregates_only_driver_run_packages(monkeypatch):
    from xibmc import ascend_catalog

    def fake_get(path, params, referer):
        if path.endswith("getCannVersion"):
            return [{"cannId": "0", "cannVersion": "All"}, {"cannId": "cann-1", "cannVersion": "8.3.RC1"}]
        if path.endswith("getFirmwareVersion"):
            return ["Ascend HDK 25.5.2"]
        if path.endswith("queryResourceCenterList"):
            return [
                {"packageId": "run", "packageName": "Ascend-hdk-910b-npu-driver_25.5.2_linux-aarch64.run", "softwareType": "run", "cpuArchitecture": "AArch64", "downloadUrl": "https://example.com/driver.run"},
                {"packageId": "firmware", "packageName": "Ascend-hdk-910b-npu-firmware.run", "softwareType": "run", "cpuArchitecture": None, "downloadUrl": "https://example.com/firmware.run"},
                {"packageId": "zip", "packageName": "Ascend-hdk-910b-npu-driver.zip", "softwareType": "zip", "cpuArchitecture": "AArch64"},
            ]
        raise AssertionError(path)

    monkeypatch.setattr(ascend_catalog, "_get", fake_get)
    monkeypatch.setattr(ascend_catalog, "_firmware_tree", lambda: [{"id": "d802", "name": "A2 系列产品"}])
    monkeypatch.setattr(ascend_catalog, "_legacy_models", lambda hardware_id: [{"product_id": "2", "model_id": "28", "hardware_id": "d802"}])

    options = ascend_catalog._legacy_driver_options("d802", "aarch64", "all", "All")

    assert len(options) == 1
    assert options[0]["driver_id"] == "run"
    assert options[0]["cann_name"] == "8.3.RC1"
    assert options[0]["firmware_url"] == "https://example.com/firmware.run"


def test_compatibility_os_options_remove_zero_width_duplicates(monkeypatch):
    from xibmc import ascend_catalog

    rows = [
        {"id": "1", "name": "Ubuntu 20.04 for x86_64 (5.4.0-26-generic kernel)"},
        {"id": "2", "name": "Ubuntu 20.04 for x86_64 (5.4.0-26-generic kernel)\u200b"},
        {"id": "3", "name": "Ubuntu 20.04 for x86_64 (5.4.0-26-generic kernel)\u200b\u200b"},
    ]
    monkeypatch.setattr(ascend_catalog, "_get", lambda *args: rows)

    options = ascend_catalog._compatibility_os_options("d802", "x86_64")

    assert len(options) == 1
    assert options[0]["id"] == "1"


def test_driver_versions_use_natural_descending_order():
    from xibmc.ascend_catalog import _version_sort_key

    versions = ["Ascend HDK 25.9.0", "Ascend HDK 25.10.0", "Ascend HDK 26.0.RC1"]
    assert sorted(versions, key=_version_sort_key, reverse=True) == [
        "Ascend HDK 26.0.RC1", "Ascend HDK 25.10.0", "Ascend HDK 25.9.0",
    ]


def test_hardware_options_prioritize_run_file_support():
    from xibmc.ascend_catalog import _hardware_options

    tree = [
        {"id": "with-run", "name": "With Run", "type": "hardware", "children": [{"children": [{"id": "offline_run_file"}]}]},
        {"id": "without-run", "name": "Without Run", "type": "hardware", "children": []},
    ]

    options = _hardware_options(tree)

    assert options[0]["has_run_files"] is True
    assert options[1]["has_run_files"] is False


def test_runfile_blocks_are_detected_by_content_not_heading():
    from xibmc.ascend_runfile_catalog import _cann_block, _firmware_block

    cann_html = """
    <h1>任意官方标题</h1><pre>wget https://example.com/Ascend-cann-toolkit_9.2.0_linux-aarch64.run
    bash ./toolkit.run --install
    wget https://example.com/Ascend-cann-950-ops_9.2.0_linux-aarch64.run
    bash ./ops.run --install</pre>
    """
    firmware_html = """
    <h1>另一个标题</h1><pre>wget https://example.com/Ascend-hdk-950-npu-firmware.run
    wget https://example.com/Ascend-hdk-950-npu-driver.run</pre>
    """

    assert len(_cann_block(cann_html)) == 4
    assert len(_firmware_block(firmware_html)) == 2


def test_resolve_matches_current_driver_and_cann_by_name_without_system(monkeypatch):
    from xibmc import ascend_catalog

    calls = []

    def fake_get(path, params, referer):
        calls.append((path, params))
        if path.endswith("downloadCommand") and "cannDownload" in path:
            return "wget https://example.com/Ascend-cann-toolkit_9.2.5_linux-aarch64.run\nwget https://example.com/Ascend-cann-950-ops_9.2.5_linux-aarch64.run"
        return "wget https://example.com/Ascend-hdk-950-npu-driver_26.2.rc1_linux-aarch64.run\nwget https://example.com/Ascend-hdk-950-npu-firmware.run"

    monkeypatch.setattr(ascend_catalog, "_cann_versions", lambda: [{"versionId": 845, "versionName": "9.2.5"}])
    monkeypatch.setattr(ascend_catalog, "_driver_options", lambda *args: [{
        "driver_id": "36", "driver_name": "Ascend HDK 26.2.RC1", "cann_id": "29dc36143a4646c88d98aefaf7b56845",
        "cann_name": "9.2.5", "hardware_name": "A3 系列产品",
    }])
    monkeypatch.setattr(ascend_catalog, "_get", fake_get)

    result = ascend_catalog.resolve({
        "hardware_id": "d803", "arch": "aarch64", "cann_version": "9.2.5", "driver_version": "Ascend HDK 26.2.RC1",
    })

    assert result["driver_id"] == "36"
    assert result["os_id"] == "h0601"
    assert result["driver_url"].endswith("npu-driver_26.2.rc1_linux-aarch64.run")
    assert result["cann_url"].endswith("cann-toolkit_9.2.5_linux-aarch64.run")
    assert "Ascend-cann-toolkit_9.2.5_linux-aarch64.run" in result["cann_ops_url"]
    assert "Ascend-cann-950-ops_9.2.5_linux-aarch64.run" in result["cann_ops_url"]
    assert calls[0][1]["operateSystemId"] == "h0601"


def test_cann_versions_are_not_capped_by_product(monkeypatch):
    from xibmc import ascend_catalog

    rows = [
        {"versionId": 845, "versionName": "9.2.5"},
        {"versionId": 844, "versionName": "9.2.3"},
        {"versionId": 828, "versionName": "9.2.1"},
        {"versionId": 779, "versionName": "9.2.0-beta.1"},
    ]
    monkeypatch.setattr(ascend_catalog, "_get", lambda *args: rows)

    versions = ascend_catalog._cann_versions()
    assert [item["versionName"] for item in versions] == ["9.2.5", "9.2.3", "9.2.1", "9.2.0-beta.1"]

    assert [item["versionName"] for item in ascend_catalog._cann_versions_for_hardware(versions, "d806")] == ["9.2.5", "9.2.3", "9.2.1", "9.2.0-beta.1"]
    assert [item["versionName"] for item in ascend_catalog._cann_versions_for_hardware(versions, "d802")] == ["9.2.5", "9.2.3", "9.2.1", "9.2.0-beta.1"]
    assert [item["versionName"] for item in ascend_catalog._cann_versions_for_hardware(versions, "d803")] == ["9.2.5", "9.2.3", "9.2.1", "9.2.0-beta.1"]


def test_310p_uses_link_default_driver_and_cann(monkeypatch):
    from xibmc import ascend_catalog

    versions = [
        {"versionId": 828, "versionName": "9.2.1"},
        {"versionId": 779, "versionName": "9.1.0"},
        {"versionId": 734, "versionName": "9.0.0"},
    ]
    drivers = [
        {"driver_id": "31", "driver_name": "Ascend HDK 26.2.RC1", "cann_name": "9.2.1"},
        {"driver_id": "28", "driver_name": "Ascend HDK 26.1.1", "cann_name": "9.1.0"},
        {"driver_id": "28", "driver_name": "Ascend HDK 26.1.1", "cann_name": "9.0.0"},
    ]
    monkeypatch.setattr(ascend_catalog, "_cann_versions", lambda: versions)
    monkeypatch.setattr(ascend_catalog, "_driver_options", lambda hardware_id="", arch="", cann_version_name="": [item for item in drivers if not cann_version_name or item["cann_name"] == cann_version_name])
    monkeypatch.setattr(ascend_catalog, "_cann_tree", lambda version_id: [])
    monkeypatch.setattr(ascend_catalog, "_legacy_cann_versions", lambda hardware_id: [])

    result = ascend_catalog.options(828, "d500", "aarch64")

    assert result["selected_cann_version_id"] == "779"
    assert [item["versionName"] for item in result["cann_versions"]] == ["9.1.0", "9.0.0"]
    assert [item["driver_id"] for item in result["driver_options"]] == ["28"]
    assert result["driver_options"][0]["driver_name"] == "Ascend HDK 26.1.1"


def test_quick_install_extracts_and_saves_runfile_sections(tmp_path, monkeypatch):
    from xibmc import ascend_catalog, config

    firmware_html = """
    <h1>获取固件与驱动</h1><pre>wget https://example.com/Ascend-hdk-950-npu-firmware.run
    wget https://example.com/Ascend-hdk-950-npu-driver.run</pre><h1>安装驱动</h1><pre>bash ./driver.run --full</pre>
    """
    cann_html = """
    <h1>安装Toolkit+算子包</h1><pre>wget https://example.com/Ascend-cann-toolkit.run
    bash ./toolkit.run --install

    wget https://example.com/ops.run
    bash ./ops.run --install</pre><h1>安装NNAL</h1><pre>wget https://example.com/nnal.run</pre>
    """
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ascend_catalog, "options", lambda *args: {
        "driver_options": [{
            "driver_id": "36", "driver_name": "Ascend HDK 25.6.RC5",
            "cann_id": "cann-firmware", "cann_name": "9.2.3", "hardware_name": "950PR/DT 系列产品",
        }],
    })
    monkeypatch.setattr(ascend_catalog, "_cann_versions", lambda: [{"versionId": 845, "versionName": "9.2.5"}])

    def fake_get(path, params, referer):
        return firmware_html if "firmware" in path else cann_html

    monkeypatch.setattr(ascend_catalog, "_get", fake_get)

    result = ascend_catalog.quick_install({
        "hardware_id": "d806", "arch": "aarch64",
        "firmware_cann_version_id": "firmware-version", "cann_version_id": "845",
    })

    assert result["firmware_text"] == "获取固件与驱动\nwget https://example.com/Ascend-hdk-950-npu-firmware.run\nwget https://example.com/Ascend-hdk-950-npu-driver.run"
    assert "wget https://example.com/Ascend-cann-toolkit.run\nbash ./toolkit.run --install" in result["cann_text"]
    assert "wget https://example.com/ops.run\nbash ./ops.run --install" in result["cann_text"]
    assert "nnal.run" not in result["cann_text"]
    assert result["firmware_download_url"] == "https://example.com/Ascend-hdk-950-npu-firmware.run"
    assert result["driver_download_url"] == "https://example.com/Ascend-hdk-950-npu-driver.run"
    assert result["cann_download_url"] == "https://example.com/Ascend-cann-toolkit.run"
    assert "offline_run_file" in result["firmware_url"]
    assert "h0703" in result["cann_url"]
    from pathlib import Path
    assert Path(result["saved_file"]).is_file()
