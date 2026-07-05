from celery import Celery
from celery.schedules import crontab

from app.config import settings

celery_app = Celery(
    "worker",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
)

celery_app.conf.beat_schedule = {
    "reap-stuck-processing-orders": {
        "task": "app.tasks.reap_stuck_orders",
        "schedule": crontab(minute="*/5"),
    },
}
