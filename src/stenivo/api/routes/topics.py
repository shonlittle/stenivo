"""Recurring topics (M18): the Topics page, a topic's page and a meeting's topics."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.topics import (
    BackfillStatus,
    MeetingTopics,
    MeetingTopicsUpdate,
    TopicDetail,
    TopicList,
    TopicMerge,
    TopicUpdate,
)

router = APIRouter(prefix="/api/topics", tags=["topics"])
meeting_router = APIRouter(prefix="/api/meetings/{meeting_id}/topics", tags=["topics"])


@router.get("")
async def list_topics(
    services: ServicesDep, min_meetings: Annotated[int, Query(ge=0, le=1000)] = 2
) -> TopicList:
    """Topics in at least ``min_meetings`` meetings (0: all), newest first, and the scan state."""
    return await services.topics.list(min_meetings)


@router.get("/backfill")
async def backfill_status(services: ServicesDep) -> BackfillStatus:
    return services.topics.backfill_status()


@router.post("/backfill")
async def start_backfill(services: ServicesDep) -> BackfillStatus:
    """Find topics for finished meetings that have none, oldest first (409 while running)."""
    return await services.topics.start_backfill()


@router.delete("/backfill")
async def stop_backfill(services: ServicesDep) -> BackfillStatus:
    """Stop after the meeting being looked at."""
    return services.topics.stop_backfill()


@router.get("/{topic_id}")
async def get_topic(services: ServicesDep, topic_id: int) -> TopicDetail:
    return await services.topics.detail(topic_id)


@router.patch("/{topic_id}")
async def update_topic(services: ServicesDep, topic_id: int, body: TopicUpdate) -> TopicDetail:
    return await services.topics.update(topic_id, body)


@router.post("/{topic_id}/merge")
async def merge_topic(services: ServicesDep, topic_id: int, body: TopicMerge) -> TopicDetail:
    """Move this topic's meetings to another topic and delete it."""
    return await services.topics.merge(topic_id, body)


@router.delete("/{topic_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_topic(services: ServicesDep, topic_id: int) -> Response:
    await services.topics.delete(topic_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@meeting_router.get("")
async def get_meeting_topics(services: ServicesDep, meeting_id: str) -> MeetingTopics:
    return await services.topics.for_meeting(meeting_id)


@meeting_router.put("")
async def set_meeting_topics(
    services: ServicesDep, meeting_id: str, body: MeetingTopicsUpdate
) -> MeetingTopics:
    """The meeting's topics as the user wants them; a topic left out stays removed."""
    return await services.topics.set_for_meeting(meeting_id, body)


@meeting_router.post("/scan")
async def scan_meeting_topics(services: ServicesDep, meeting_id: str) -> MeetingTopics:
    """Find the meeting's topics again (Retry). Removed topics are not put back."""
    return await services.topics.scan(meeting_id)
