"""Learner-facing generation is not throttled or queued behind batch work (#2783)."""

import pytest

from app.tasks.celery_app import BATCH_PRIORITY, LEARNER_RATE_LIMIT, celery_app
from app.tasks.content_generation import (
    generate_case_study_task,
    generate_flashcard_task,
    generate_lesson_task,
    generate_module_story_task,
    generate_quiz_task,
)
from app.tasks.image_indexation import reindex_course_images
from app.tasks.rag_indexation import index_course_resources
from app.tasks.syllabus_generation import generate_course_syllabus

LEARNER_TASKS = [
    generate_lesson_task,
    generate_quiz_task,
    generate_flashcard_task,
    generate_case_study_task,
]
BATCH_TASKS = [
    index_course_resources,
    reindex_course_images,
    generate_course_syllabus,
    generate_module_story_task,
]


@pytest.mark.parametrize("task", LEARNER_TASKS, ids=lambda t: t.name)
def test_learner_tasks_keep_top_priority_and_a_loose_rate_limit(task):
    assert task.rate_limit == LEARNER_RATE_LIMIT == "60/m"
    assert task.priority is None  # unset = 0 = served first on Redis


@pytest.mark.parametrize("task", BATCH_TASKS, ids=lambda t: t.name)
def test_batch_tasks_go_after_learner_requests(task):
    assert task.priority == BATCH_PRIORITY == 9


def test_workers_prefetch_one_message_per_process():
    assert celery_app.conf.worker_prefetch_multiplier == 1


def test_redis_serves_lower_priority_numbers_first():
    from kombu.transport.redis import PRIORITY_STEPS

    # BRPOP keys are built in this order, so priority 0 lists are read first.
    assert sorted(PRIORITY_STEPS) == PRIORITY_STEPS
    assert PRIORITY_STEPS[0] == 0 and PRIORITY_STEPS[-1] == BATCH_PRIORITY
