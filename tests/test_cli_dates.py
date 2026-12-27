from typer.testing import CliRunner

from travel_parser.cli import app


def test_run_requires_an_explicit_checkin_date():
    result = CliRunner().invoke(app, ["run"])

    assert result.exit_code != 0
    assert "--checkin" in result.output
