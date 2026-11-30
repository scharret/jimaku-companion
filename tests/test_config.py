import pytest

from companion.config import Config, load

BASE = {"JELLYFIN_URL": "http://jellyfin.lan:8096/", "JELLYFIN_API_KEY": " secret-key "}


def test_defaults():
    cfg = load(BASE)
    assert cfg == Config(jellyfin_url="http://jellyfin.lan:8096", api_key="secret-key")
    assert cfg.sub_langs == ("jpn", "ja")
    assert cfg.poll_interval_s == 1.0
    assert (cfg.host, cfg.port, cfg.log_level) == ("0.0.0.0", 8099, "INFO")


@pytest.mark.parametrize("missing", ["JELLYFIN_URL", "JELLYFIN_API_KEY"])
def test_required_vars(missing):
    env = {**BASE, missing: "   "}
    with pytest.raises(SystemExit, match="required"):
        load(env)
    env.pop(missing)
    with pytest.raises(SystemExit, match="required"):
        load(env)


def test_all_vars():
    cfg = load(
        {
            **BASE,
            "JELLYFIN_USER": " alice ",
            "JELLYFIN_DEVICE": " LG ",
            "SUB_LANGS": " JPN , ja,,  eng ",
            "POLL_INTERVAL_S": "0.5",
            "HOST": "127.0.0.1",
            "PORT": "9000",
            "LOG_LEVEL": "debug",
        }
    )
    assert cfg.user == "alice"
    assert cfg.device == "LG"
    assert cfg.sub_langs == ("jpn", "ja", "eng")
    assert cfg.poll_interval_s == 0.5
    assert (cfg.host, cfg.port, cfg.log_level) == ("127.0.0.1", 9000, "DEBUG")


def test_poll_interval_floor():
    assert load({**BASE, "POLL_INTERVAL_S": "0.2"}).poll_interval_s == 0.2
    with pytest.raises(SystemExit, match="POLL_INTERVAL_S"):
        load({**BASE, "POLL_INTERVAL_S": "0.1"})


def test_repr_hides_api_key():
    cfg = load(BASE)
    assert "secret-key" not in repr(cfg)
    assert "secret-key" not in str(cfg)
    assert "jellyfin.lan" in repr(cfg)
