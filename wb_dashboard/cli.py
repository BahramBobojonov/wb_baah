import click
from datetime import datetime, timedelta
import time
from apscheduler.schedulers.background import BackgroundScheduler
from api import call_wb_api
from config import AVAILABLE_METHODS, logger

@click.group()
def cli():
    """Wildberries API Data Collection CLI."""
    pass

@cli.command()
@click.option('--date-from', required=True, help='Start date (YYYY-MM-DD)')
@click.option('--date-to', required=True, help='End date (YYYY-MM-DD)')
@click.option('--methods', '-m', multiple=True, help='API methods to call (repeat for multiple). Defaults to all.')
def run(date_from, date_to, methods):
    """Run data collection for specified methods and date range."""
    if not methods:
        methods = AVAILABLE_METHODS
        click.echo(f"No methods specified. Using all available: {', '.join(methods)}")
    else:
        valid_methods = [m for m in methods if m in AVAILABLE_METHODS]
        invalid = set(methods) - set(valid_methods)
        if invalid:
            click.echo(f"Invalid methods ignored: {', '.join(invalid)}")
        methods = valid_methods
        if not methods:
            raise click.BadOptionUsage('methods', 'No valid methods provided.')

    click.echo(f"Starting data collection for {date_from} to {date_to} using methods: {', '.join(methods)}")
    for method in methods:
        try:
            data = call_wb_api(method, date_from, date_to)
            click.echo(f"Processed {method}: {len(data)} records")
        except Exception as e:
            logger.error(f"Failed to process {method}: {e}")
            click.echo(f"Error processing {method}: {e}")
    click.echo("Data collection completed.")

@cli.command()
@click.option('--interval', type=click.Choice(['daily', 'hourly']), default='daily', help='Scheduling interval.')
@click.option('--methods', '-m', multiple=True, help='Methods for scheduled runs. Defaults to all.')
def schedule(interval, methods):
    """Start scheduled data collection."""
    if not methods:
        methods = AVAILABLE_METHODS
    else:
        valid_methods = [m for m in methods if m in AVAILABLE_METHODS]
        if len(valid_methods) < len(methods):
            click.echo("Using only valid methods.")
        methods = valid_methods

    def job():
        date_to = datetime.now().strftime('%Y-%m-%d')
        date_from = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')
        click.echo(f"Scheduled run: {date_from} to {date_to}")
        for method in methods:
            try:
                data = call_wb_api(method, date_from, date_to)
                logger.info(f"Scheduled: Processed {method}: {len(data)} records")
            except Exception as e:
                logger.error(f"Scheduled failed for {method}: {e}")

    scheduler = BackgroundScheduler()
    if interval == 'daily':
        scheduler.add_job(job, 'cron', hour=0, minute=0)
        click.echo("Daily scheduler started at midnight.")
    else:  # hourly
        scheduler.add_job(job, 'interval', hours=1)
        click.echo("Hourly scheduler started.")

    scheduler.start()
    try:
        click.echo("Scheduler running. Press Ctrl+C to stop.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        scheduler.shutdown()
        click.echo("Scheduler stopped.")

if __name__ == '__main__':
    cli()