"""Celery application configuration for SantePublique AOF."""

import structlog
from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_process_init, worker_ready

import app.domain.models  # noqa: F401 — register all SQLAlchemy models with the mapper
from app.domain.services.platform_settings_service import SettingsCache
from app.infrastructure.config.settings import settings

logger = structlog.get_logger(__name__)

# Learner-facing generation must not wait on a throttle: a learner opening a
# lesson that isn't cached waits for this task. Celery applies rate limits per
# worker with a one-token bucket, so the old 5/m held a fifth concurrent
# learner ~48 s before generation even started (#2783). Provider 429s are
# retried by the SDKs.
LEARNER_RATE_LIMIT = "60/m"

# Long admin/batch jobs (indexation, backfills, syllabus, story, bundles) are
# sent at the lowest Redis priority so learner requests queued behind them are
# served first. kombu's Redis transport serves lower numbers first (default
# steps 0/3/6/9; unset = 0). See #2783.
BATCH_PRIORITY = 9

# Initialize Celery app
celery_app = Celery(
    "santepublique_aof",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=[
        "app.tasks.content_generation",
        "app.tasks.data_etl",
        "app.tasks.file_cleanup",
        "app.tasks.heygen_poll",
        "app.tasks.image_indexation",
        "app.tasks.image_translation",
        "app.tasks.preassessment_generation",
        "app.tasks.qbank_processing",
        "app.tasks.quality_assessment",
        "app.tasks.quiz_backfill",
        "app.tasks.rag_indexation",
        "app.tasks.resource_extraction",
        "app.tasks.syllabus_generation",
        "app.tasks.story_art",
        "app.tasks.story_props",
        "app.tasks.subscription",
        "app.tasks.sms_relay",
        "app.tasks.course_bundle",
    ],
)

# Celery configuration
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_always_eager=False,
    task_eager_propagates=True,
    task_ignore_result=False,
    # Without this, AsyncResult.state is "PENDING" both for queued tasks
    # AND for unknown task IDs — making "stuck on Generating" indistinguishable
    # from a worker outage in /content/status. STARTED transitions let the
    # status endpoint surface real progress.
    task_track_started=True,
    result_expires=3600,  # 1 hour
    result_backend_always_retry=True,
    result_backend_max_retries=3,
    # One message per process: with 4, each worker reserved up to 16 messages
    # whatever their priority, so a learner task could sit behind batch work
    # it had already prefetched (#2783).
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    worker_disable_rate_limits=False,
    task_default_rate_limit="10/m",  # 10 tasks per minute default
    # Retry configuration
    task_default_retry_delay=60,  # 1 minute
    task_max_retries=3,
)

# Beat schedule for periodic tasks
celery_app.conf.beat_schedule = {
    "refresh-dhis2-data": {
        "task": "app.tasks.data_etl.refresh_dhis2_data",
        "schedule": 3600 * 24,  # Daily
    },
    "refresh-who-data": {
        "task": "app.tasks.data_etl.refresh_who_data",
        "schedule": 3600 * 24 * 7,  # Weekly
    },
    "cleanup-expired-cache": {
        "task": "app.tasks.data_etl.cleanup_expired_cache",
        "schedule": 3600 * 6,  # Every 6 hours
    },
    "cleanup-expired-uploads": {
        "task": "app.tasks.file_cleanup.cleanup_expired_uploads",
        "schedule": 3600,  # Every hour
    },
    "expire-subscriptions": {
        "task": "app.tasks.subscription.expire_subscriptions",
        "schedule": crontab(hour=0, minute=30),
    },
    "check-relay-heartbeat": {
        "task": "app.tasks.sms_relay.check_relay_heartbeat",
        "schedule": crontab(minute="*/15"),
    },
    # HeyGen video-summary poller (#1796). Every minute the task walks
    # `ModuleMedia` rows still `generating` and asks HeyGen for their
    # terminal status. Replaces the per-tenant webhook dance; no public
    # ingress configuration is required to complete a video job.
    "poll-heygen-videos": {
        "task": "app.tasks.heygen_poll.poll_pending_heygen_videos",
        "schedule": 60.0,
    },
}


# Logging configuration for Celery
@celery_app.task(bind=True)
def debug_task(self):
    logger.info(f"Request: {self.request!r}")


@worker_ready.connect
def _on_worker_ready(**kwargs):
    try:
        SettingsCache.instance().refresh()
        logger.info("settings_cache.loaded_on_worker_start")
    except Exception as exc:
        logger.warning("settings_cache.load_skipped_on_worker_start", error=str(exc))


@worker_process_init.connect
def _on_worker_process_init(**kwargs):
    # worker_ready fires only in the MainProcess AFTER fork, so the
    # ForkPoolWorker children that actually execute tasks inherit an
    # empty cache. Refresh in each child too, or every gated task
    # silently returns {'status': 'skipped', 'reason': 'feature_off'}.
    try:
        SettingsCache.instance().refresh()
        logger.info("settings_cache.loaded_on_worker_process_init")
    except Exception as exc:
        logger.warning("settings_cache.load_skipped_on_worker_process_init", error=str(exc))


if __name__ == "__main__":
    celery_app.start()
