from xibmc import storage, user_manager


def test_user_crud_password_and_audit(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "users.db")
    storage.init_db()

    user = user_manager.create_user({
        "username": "admin01", "real_name": "管理员", "email": "admin@example.com",
        "phone": "13800000000", "role": "admin", "status": "enabled", "password": "secret123",
    })
    assert user["has_password"] is True
    assert "secret123" not in str(user)
    assert "password_enc" not in user
    assert user_manager.reveal_password(user["id"]) == "secret123"

    updated = user_manager.update_user(user["id"], {"real_name": "新管理员", "role": "operator", "status": "disabled"})
    assert updated["real_name"] == "新管理员"
    assert updated["role"] == "operator"
    assert updated["status"] == "disabled"

    user_manager.reset_password(user["id"], "newsecret123")
    assert user_manager.reveal_password(user["id"]) == "newsecret123"
    assert len(user_manager.list_users()) == 1
    assert user_manager.delete_user(user["id"]) is True
    assert user_manager.list_users() == []


def test_user_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "users-validation.db")
    storage.init_db()
    try:
        user_manager.create_user({"username": "ab", "password": "123"})
    except ValueError:
        pass
    else:
        raise AssertionError("invalid username should fail")
    user = user_manager.create_user({"username": "viewer01", "password": "secret123"})
    try:
        user_manager.create_user({"username": "viewer01", "password": "secret123"})
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate username should fail")
    assert user["role"] == "viewer"
