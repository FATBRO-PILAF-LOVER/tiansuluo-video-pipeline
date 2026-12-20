"""Story length policy shared by the workbench and its standalone CLI."""

DEFAULT_LIMIT = 48
LONG_LIMIT = 60


def check_total(seconds, *, long_story=False):
    """Never stretch, trim or add shots to meet a duration limit."""
    limit = LONG_LIMIT if long_story is True else DEFAULT_LIMIT
    if seconds > limit:
        hint = "。可为本稿启用长故事，或缩短部分段落" if seconds <= LONG_LIMIT else "，请缩短部分段落"
        raise ValueError(f"故事共 {seconds} 秒，超过 {limit} 秒上限{hint}")
