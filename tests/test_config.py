from workbench import config


def test_settings_loads():
    s = config.settings()
    assert "paths" in s


def test_missing_secret_message(monkeypatch):
    monkeypatch.delenv("WORKBENCH_FAKE_KEY", raising=False)
    try:
        config.get_secret("WORKBENCH_FAKE_KEY")
    except RuntimeError as e:
        assert ".env" in str(e)
    else:
        raise AssertionError("应当抛出 RuntimeError")
