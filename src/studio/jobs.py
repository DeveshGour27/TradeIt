"""Optional worker for public OHLCV grids. No account snapshots enter the broker."""

import os

from celery import Celery

from src.studio.analytics import Grid, optimize

broker = os.environ["STUDIO_REDIS_URL"]
worker = Celery("studio", broker=broker, backend=broker)
worker.conf.update(result_expires=600, task_time_limit=90, task_serializer="json", accept_content=["json"])


@worker.task
def run_grid(rows, settings):
    return optimize(rows, Grid.model_validate(settings))
