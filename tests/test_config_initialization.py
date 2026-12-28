import yaml
from typer.testing import CliRunner

from travel_parser.cli import app
from travel_parser.config import AppConfig, get_default_operator_configs


def test_init_config_uses_current_bundled_operators(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    config_path = tmp_path / "config.yaml"

    result = CliRunner().invoke(app, ["init-config", "--output", str(config_path)])

    assert result.exit_code == 0, result.output
    assert "operators" not in yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert AppConfig.load_from_yaml(config_path).operators == get_default_operator_configs()
