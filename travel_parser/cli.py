"""Интерфейс командной строки (CLI) для Travel Parser & Comparison Bot с использованием Typer и Rich."""
import asyncio
import sys
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional
import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from travel_parser.config import AppConfig, get_config
from travel_parser.domain.models import SearchCriteria
from travel_parser.orchestrator import TravelParserOrchestrator
from travel_parser.services.normalizer import load_mappings
from travel_parser.utils.logger import setup_logger

app = typer.Typer(
    name="travel-parser",
    help="Enterprise Travel Tour Parser & Price Comparison Bot",
    add_completion=False,
)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
console = Console()


def _parse_cli_date(value: str) -> date:
    for date_format in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, date_format).date()
        except ValueError:
            pass
    raise ValueError(value)


@app.command(name="run")
def run_command(
    country: str = typer.Option("Мальдивы", "--country", "-c", help="Страна назначения"),
    city: str = typer.Option("Москва", "--city", help="Город вылета"),
    checkin: str = typer.Option("01.09.2026", "--checkin", "-d", help="Дата заезда (ДД.ММ.ГГГГ)"),
    checkin_end: Optional[str] = typer.Option(None, "--checkin-end", help="Конечная дата диапазона заезда"),
    nights: int = typer.Option(7, "--nights", "-n", help="Количество ночей"),
    adults: int = typer.Option(2, "--adults", "-a", help="Количество взрослых"),
    children: int = typer.Option(0, "--children", help="Количество детей"),
    hotel: Optional[str] = typer.Option(None, "--hotel", "-h", help="Фильтр по названию отеля"),
    tour: Optional[str] = typer.Option(None, "--tour", "-t", help="Фильтр по названию тура"),
    meal: Optional[str] = typer.Option(None, "--meal", "-m", help="Фильтр по типу питания (BB, HB, FB, AI)"),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Пользовательское имя выходного файла Excel"),
    operators: Optional[str] = typer.Option(None, "--operators", help="ID операторов через запятую (например, maldives_bonus,maldiviana)"),
    config_file: Optional[str] = typer.Option(None, "--config", help="Путь к config.yaml"),
    log_level: str = typer.Option("INFO", "--log-level", help="Уровень логирования (DEBUG, INFO, WARNING, ERROR)"),
    with_links: bool = typer.Option(True, "--with-links/--no-links", help="Добавить ссылки на предложения в отчет"),
) -> None:
    """Запуск полного сбора туров, сравнительного анализа цен и формирования отчета Excel."""
    cfg = get_config(config_file)
    setup_logger(log_dir=cfg.log_dir, log_level=log_level)

    try:
        checkin_date = _parse_cli_date(checkin)
    except ValueError:
        console.print(f"[red]Неверный формат даты '{checkin}'. Используйте ДД.ММ.ГГГГ[/red]")
        raise typer.Exit(1)

    checkin_end_date = None
    if checkin_end:
        try:
            checkin_end_date = _parse_cli_date(checkin_end)
        except ValueError:
            console.print(f"[red]Неверный формат даты '{checkin_end}'. Используйте ДД.ММ.ГГГГ[/red]")
            raise typer.Exit(1)

    criteria = SearchCriteria(
        destination_country=country,
        departure_city=city,
        checkin_date_from=checkin_date,
        checkin_date_to=checkin_end_date or checkin_date,
        nights_from=nights,
        nights_to=nights,
        adults=adults,
        children=children,
        hotel_name_filter=hotel,
        tour_name_filter=tour,
        meal_filter=meal,
        usd_to_rub_rate=cfg.usd_to_rub_rate,
    )

    op_id_list = [o.strip() for o in operators.split(",")] if operators else None

    console.print(
        Panel.fit(
            f"[bold cyan]Travel Tour Parser & Price Comparison Bot[/bold cyan]\n"
            f"• Страна: [yellow]{country}[/yellow] | Заезд: [yellow]{checkin}[/yellow] | Ночей: [yellow]{nights}[/yellow] | Туристов: [yellow]{adults}[/yellow] взр.\n"
            f"• Фильтр отеля: [green]{hotel or 'Все отели'}[/green] | Тур: [green]{tour or 'Все туры'}[/green]",
            title="Запуск сбора данных",
            border_style="cyan",
        )
    )

    orchestrator = TravelParserOrchestrator(config=cfg)
    report_path, summary, comparisons, all_offers = asyncio.run(
        orchestrator.run(criteria=criteria, operator_ids=op_id_list, output_filename=output, with_links=with_links)
    )

    # Вывод сводной таблицы KPI в терминал
    table = Table(title="📊 Результаты сравнительного анализа цен", border_style="blue")
    table.add_column("Метрика", style="cyan", no_wrap=True)
    table.add_column("Значение", style="bold green")

    table.add_row("Всего туров собрано", str(summary.total_offers_parsed))
    table.add_row("Предложений нанимателя", str(summary.total_employer_offers))
    table.add_row("Предложений конкурентов", str(summary.total_competitor_offers))
    table.add_row("Уникальных отелей совпало", f"{summary.matched_unique_hotels} из {summary.employer_unique_hotels}")
    table.add_row(
        "Совпало вариантов номер + питание",
        f"{summary.total_matched_comparisons} из {summary.employer_unique_variants}",
    )
    table.add_row("✅ Наниматель дешевле (выиграно)", f"{summary.employer_cheaper_count} ({summary.employer_advantage_percent:.1f}%)")
    table.add_row("⚠️ Конкурент дешевле", str(summary.competitor_cheaper_count))
    table.add_row("⚪ Равная цена", str(summary.equal_price_count))
    table.add_row("Средняя экономия клиента", f"{summary.average_discount_rub / summary.usd_to_rub_rate:,.2f} USD")

    console.print(table)
    console.print(f"\n[bold green]✓ Отчет успешно сохранен в:[/bold green] [underline]{report_path.resolve()}[/underline]\n")


@app.command(name="test")
def test_command(
    config_file: Optional[str] = typer.Option(None, "--config", help="Путь к config.yaml"),
) -> None:
    """Опрос сайтов всех настроенных операторов и вывод таблицы их доступности."""
    cfg = get_config(config_file)
    setup_logger(log_dir=cfg.log_dir, log_level="INFO")

    console.print("[cyan]Проверка доступности сайтов туроператоров...[/cyan]")
    orchestrator = TravelParserOrchestrator(config=cfg)
    results = asyncio.run(orchestrator.test_all_connections())

    table = Table(title="🌐 Доступность туроператоров", border_style="cyan")
    table.add_column("Туроператор", style="bold")
    table.add_column("Статус соединения", justify="center")

    for name, status in results.items():
        status_text = "[bold green]✓ Доступен (200 OK)[/bold green]" if status else "[bold red]✗ Недоступен / Ошибка[/bold red]"
        table.add_row(name, status_text)

    console.print(table)


@app.command(name="list-operators")
def list_operators_command(
    config_file: Optional[str] = typer.Option(None, "--config", help="Путь к config.yaml"),
) -> None:
    """Отображение всех настроенных туроператоров и их параметров."""
    cfg = get_config(config_file)

    table = Table(title="📋 Список зарегистрированных туроператоров", border_style="green")
    table.add_column("ID", style="cyan")
    table.add_column("Название", style="bold")
    table.add_column("Роль", style="magenta")
    table.add_column("Движок", style="yellow")
    table.add_column("Статус", justify="center")
    table.add_column("URL", style="dim")

    for op in cfg.operators:
        status_str = "[green]Включен[/green]" if op.enabled else "[dim]Отключен[/dim]"
        role_str = "Наниматель" if op.role.value == "employer" else "Конкурент"
        table.add_row(op.id, op.name, role_str, op.engine_type.value, status_str, op.base_url)

    console.print(table)


@app.command(name="init-config")
def init_config_command(
    output_path: str = typer.Option("config.yaml", "--output", "-o", help="Целевой путь к файлу конфигурации"),
) -> None:
    """Создание чистого файла конфигурации YAML по умолчанию."""
    cfg = AppConfig()
    cfg.save_to_yaml(output_path)
    console.print(f"[bold green]✓ Файл конфигурации успешно создан:[/bold green] {output_path}")


@app.command(name="run-bot")
def run_bot_command(
    config_file: Optional[str] = typer.Option(None, "--config", help="Путь к config.yaml"),
    log_level: str = typer.Option("INFO", "--log-level", help="Уровень логирования (DEBUG, INFO, WARNING, ERROR)"),
) -> None:
    """Запуск Telegram-бота (требуются aiogram и токен)."""
    cfg = get_config(config_file)
    setup_logger(log_dir=cfg.log_dir, log_level=log_level)
    
    try:
        from travel_parser.bot.app import run_bot
        run_bot()
    except ImportError as e:
        console.print("[bold red]Failed to load Telegram Bot modules. Make sure 'aiogram' is installed.[/bold red]")
        console.print(str(e))
        raise typer.Exit(1)

if __name__ == "__main__":
    app()
