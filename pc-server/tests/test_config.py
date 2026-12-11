import json

from config import TOKEN_ALPHABET, generate_token, load_config, save_config


def test_generate_token_shape():
    token = generate_token()
    assert len(token) == 8
    assert set(token) <= set(TOKEN_ALPHABET)
    assert not set(token) & set("0O1I")


def test_config_first_run_creates_and_persists(tmp_path):
    path = tmp_path / "config.json"
    config = load_config(path)
    assert path.exists()
    assert len(config["token"]) == 8
    assert config["port"] == 18765
    assert config["device_keyword"] == "CABLE Input"
    assert config["output_sample_rate"] == 48000
    assert config["fallback_to_default"] is False
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["token"] == config["token"]
    again = load_config(path)
    assert again["token"] == config["token"]


def test_save_config_preserves_other_values(tmp_path):
    path = tmp_path / "config.json"
    config = load_config(path)
    config["device_keyword"] = "CABLE Input (VB-Audio Virtual Cable)"
    save_config(path, config)
    loaded = load_config(path)
    assert loaded["token"] == config["token"]
    assert loaded["device_keyword"] == config["device_keyword"]
