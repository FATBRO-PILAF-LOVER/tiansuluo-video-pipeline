"""A portable text storyboard. No job IDs, credentials, workflow graphs or remote actions."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

import cast
import config
import module1_编剧 as planner


class _TextRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Reference(_TextRecord):
    kind: Literal["char", "env"]
    folder: str = ""
    image: str = ""


class Shot(_TextRecord):
    id: int
    duration_sec: int = Field(ge=config.STORY_SEGMENT_DURATION_MIN, le=config.STORY_SEGMENT_DURATION_MAX)
    summary: str
    opening: str = ""
    ending: str = ""
    prompt: str
    cut: bool = False


class Board(_TextRecord):
    format: Literal["tiansuluo.story.v1"]
    story_title: str
    outline: str
    aspect_ratio: Literal["9:16", "16:9", "1:1"]
    ref_images: list[Reference] = Field(default_factory=list, max_length=config.REF_IMAGE_MAX)
    cast_id: str = ""
    cues: list[str] = Field(default_factory=list, max_length=config.STORY_SEGMENT_MAX)
    segments: list[Shot] = Field(min_length=config.STORY_SEGMENT_MIN, max_length=config.STORY_SEGMENT_MAX)


def review(board: Board):
    """Resolve the selected files again, without trusting or updating a caller's cast stamp."""
    data = board.model_dump()
    if not board.outline.strip():
        raise ValueError("分镜缺少故事主题")
    entries, _ = cast.prepare(data["ref_images"])
    expected = cast.fingerprint(entries) if entries else ""
    if board.cast_id != expected:
        raise ValueError("分镜中的角色描述或参考图与本机不一致，请先恢复原角色资料和图片")
    planner.validate_segments(data["segments"])
    data["cues"] = planner.timeline_cues(data["cues"], len(board.segments))
    for i, shot in enumerate(data["segments"], 1):
        if shot["id"] != i:
            raise ValueError("请按从 1 开始的分镜顺序排列")
        # The editor supports uniform duration for all shots in a storyboard.
        if shot["duration_sec"] != board.segments[0].duration_sec:
            raise ValueError("请在导入前统一每段时长")
        shot["prompt"] = cast.bind(shot["prompt"], entries, board.outline)
    return data
