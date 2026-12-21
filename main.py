"""Command-line client of the local workbench. Preview by default. Never resubmit after a timeout."""
import argparse
import json
import re
import sys
import time
import uuid
from pathlib import Path

import requests

import story_timing


def request(client, url, body=None):
    r = client.request("GET" if body is None else "POST", url, json=body,
                       allow_redirects=False, timeout=(5, 30))
    try:
        data = r.json()
    except ValueError as e:
        raise RuntimeError(f"本机工作台返回 HTTP {r.status_code}，请检查启动窗口") from e
    if r.status_code != 200:
        raise RuntimeError(str(data.get("detail", r.status_code)))
    return data


def selected(entries, actor, image):
    if not actor and not image:
        return []
    if not actor:
        raise ValueError("--image 要配合 --character 使用")
    matches = [c for c in entries if actor in (c["folder"], c["name"])]
    if len(matches) != 1:
        raise ValueError("未找到唯一角色，请先在工作台创建角色，或使用唯一文件夹名称")
    item = matches[0]
    if image and image not in item["images"]:
        raise ValueError("请使用角色仓库中已有的图片文件名")
    if not image and len(item["images"]) > 1:
        raise ValueError("该角色有多张参考图，请用 --image 选定一张")
    return [{"kind": "char", "folder": item["folder"], "image": image or next(iter(item["images"]), "")}]


def read_board(name):
    path = Path(name)
    try:
        if path.suffix.lower() != ".json" or not path.is_file():
            raise ValueError("请指定本机分镜 JSON 文件")
        with path.open("rb") as f:
            raw = f.read(1024 * 1024 + 1)
        if not 0 < len(raw) <= 1024 * 1024:
            raise ValueError("分镜文件应为 1 MB 以内的非空 JSON")
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("无法读取分镜，请检查文件和 UTF-8 JSON 格式") from exc
    if not isinstance(data, dict) or data.get("format") != "tiansuluo.story.v1":
        raise ValueError("请使用工作台导出的分镜文件")
    return data


def execute(args, client):
    base = f"http://127.0.0.1:{args.port}/api/"
    if args.job or args.draft:
        key = args.job or args.draft
        if not re.fullmatch(r"[0-9a-f]{32}", key):
            raise ValueError("请求编号应为 32 位小写十六进制")
        url = base + ("generate/" if args.job else "drafts/") + key
        if args.resume:
            request(client, url + "/resume", {})
        return request(client, url)
    if args.board:
        board = request(client, base+"story/review", read_board(args.board))
        if not args.generate:
            return board
        story_timing.check_total(sum(shot["duration_sec"] for shot in board["segments"]),
                                 long_story=args.long_story)
        # Whitelist creative fields only. Never import a request ID, billing options or job state.
        fields = {k: board[k] for k in ("story_title", "outline", "aspect_ratio", "ref_images",
                                         "cast_id", "cues", "segments")}
        fields.update(count=len(board["segments"]), seconds=board["segments"][0]["duration_sec"],
                      auto_plan=False, transition="auto")
    else:
        refs = selected(request(client, base+"characters")["characters"], args.character, args.image)
        fields = dict(ref_images=refs, aspect_ratio=args.ratio)
        if not (args.write_only or args.generate):
            return request(client, base+"prompt/preview", dict(fields, theme=args.theme, script=args.theme))
    if args.story:
        fields.update(outline=args.theme, count=args.story, seconds=args.seconds or 5)
        if args.durations:
            fields.update(durations=args.durations, seconds=args.durations[0])
        if args.cue:
            fields["cues"] = [""] * args.story
            for position, text in args.cue:
                fields["cues"][int(position)-1] = text.strip()
    elif not args.board:
        fields.update(theme=args.theme, duration_sec=args.seconds or 6)
    if args.long_story:
        fields["long_story"] = True
    key = args.request_id or uuid.uuid4().hex
    if not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("--request-id 应为 32 位小写十六进制")
    print(f"请保留编号。断线后用 python main.py --{'job' if args.generate else 'draft'} {key} --port {args.port} 查询",
          file=sys.stderr, flush=True)
    if args.generate:
        backend = getattr(args, "video_backend", "classic")
        fields.update(request_id=key, shutdown_after=backend == "classic", quality=args.quality)
        if backend != "classic":
            if backend == "hosted" and any(r.get("image") for r in fields["ref_images"]):
                raise ValueError("已有图链请用工作台填写。命令行传图请选择 hosted_direct 或 hosted_s3。")
            fields["video_backend"] = backend
            base += "hosted/"
        if args.story:
            fields.update(auto_plan=True, transition="auto")
        elif args.raw:
            fields.update(script=args.theme)
        return request(client, base + ("story/generate" if args.story or args.board else "generate"), fields)
    fields.update(mode="story" if args.story else "single")
    url = base+"drafts/"+key
    result = request(client, url, fields)
    while result["status"] == "writing":
        time.sleep(2)
        result = request(client, url)
    return result


def arguments(argv=None):
    p = argparse.ArgumentParser(description="本机工作台命令行。默认仅预览角色绑定，生成需要明确指定 --generate。")
    p.add_argument("theme", nargs="?", help="主题或原文")
    p.add_argument("--board", metavar="文件.json", help="核对已有分镜，配合 --generate 按原稿生成，跳过编剧")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--character", help="角色仓库名称或文件夹")
    p.add_argument("--image", help="该角色已有的图片文件名")
    p.add_argument("--story", type=int, choices=range(2, 7), help="连续故事的段数")
    p.add_argument("--long-story", action="store_true",
                   help=f"仅本次允许总长超过 {story_timing.DEFAULT_LIMIT} 秒，最多 {story_timing.LONG_LIMIT} 秒")
    p.add_argument("--cue", nargs=2, action="append", metavar=("段号", "剧情"),
                   help="为某一段指定剧情，可重复使用，其他段落由编剧衔接")
    p.add_argument("--seconds", type=int, help="单片秒数或故事中每段统一的秒数")
    p.add_argument("--durations", metavar="秒,秒,…", help="逐段指定故事时长，如 --story 3 --durations 5,12,7")
    p.add_argument("--ratio", choices=["9:16", "16:9", "1:1"])
    p.add_argument("--quality", choices=["draft", "standard", "detail", "hd", "high"], default="standard",
                   help="托管多图可选 detail（1088p 增强）或 hd（1080p 极速）")
    p.add_argument("--video-backend", choices=["classic", "hosted", "hosted_direct", "hosted_s3"], default="classic",
                   help="生成服务。hosted 纯文字，hosted_direct 直传 AutoDL，hosted_s3 私有存储，均按秒收费")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--write-only", action="store_true", help="仅编剧，外部模型可能收费")
    mode.add_argument("--generate", action="store_true", help="提交视频，必要时启动收费资源")
    mode.add_argument("--job", help="仅查询已有视频任务编号")
    mode.add_argument("--draft", help="仅查询已有编剧编号")
    p.add_argument("--resume", action="store_true", help="继续已有任务，可能提交尚未执行的后续段落")
    p.add_argument("--raw", action="store_true", help="单片按原文生成，跳过编剧")
    p.add_argument("--request-id", help="指定本次请求编号，供幂等调用")
    a = p.parse_args(argv)
    if a.board is not None:
        if (not a.board.strip() or a.theme is not None or a.write_only or a.job or a.draft or a.raw or
                a.character is not None or a.image is not None or a.story or a.cue or
                a.seconds is not None or a.ratio is not None):
            p.error("--board 使用文件内的原分镜、角色和时长，请移除冲突参数")
    elif bool(a.job or a.draft) == bool(a.theme and a.theme.strip()):
        p.error("请输入主题，或单独指定 --job / --draft")
    a.ratio = a.ratio or "9:16"
    if a.resume and not a.job:
        p.error("--resume 需要 --job")
    if a.raw and (a.story or not a.generate):
        p.error("--raw 仅用于单片 --generate")
    if a.request_id and not (a.generate or a.write_only):
        p.error("--request-id 仅用于提交编剧或生成")
    if a.story and not (a.generate or a.write_only):
        p.error("--story 需要 --write-only 或 --generate")
    if a.long_story and not (a.story or (a.board and a.generate)):
        p.error("--long-story 仅用于 --story 或 --board 配合 --generate。仅预览分镜无需开启")
    if a.seconds is not None and a.seconds < (4 if a.story else 1):
        p.error("单片至少 1 秒，连续故事每段至少 4 秒")
    if a.durations is not None:
        if not a.story or a.seconds is not None or a.board:
            p.error("--durations 仅用于 --story，不能同时提供 --seconds 或 --board")
        values = [t.strip() for t in a.durations.split(",")]
        if len(values) != a.story or not all(re.fullmatch(r"[0-9]{1,2}", v) for v in values):
            p.error("请按段数填写逗号分隔的整秒时长")
        a.durations = list(map(int, values))
        if min(a.durations) < 4:
            p.error("连续故事每段至少 4 秒")
    if a.story:
        total = sum(a.durations) if a.durations else a.story * (a.seconds or 5)
        try:
            story_timing.check_total(total, long_story=a.long_story)
        except ValueError as exc:
            p.error(str(exc) + ("（--long-story）" if total <= story_timing.LONG_LIMIT else ""))
    positions = set()
    for position, text in a.cue or []:
        if not a.story or position not in {str(i) for i in range(1, a.story+1)}:
            p.error("--cue 需要 --story，且段号从 1 开始并且不能超过总段数")
        if position in positions or not 1 <= len(text.strip()) <= 160:
            p.error("每段只能指定一次剧情，请输入 1 到 160 个字")
        positions.add(position)
    if a.video_backend != "classic" and not a.generate:
        p.error("--video-backend 仅用于 --generate，续接使用原任务服务")
    if a.quality in ("detail","hd") and a.video_backend not in ("hosted_direct","hosted_s3"):
        p.error("增强和极速模式需要参考图，命令行请选择 hosted_direct 或 hosted_s3")
    return a


if __name__ == "__main__":
    try:
        with requests.Session() as http:
            http.trust_env = False
            data = execute(arguments(), http)
        print(json.dumps(data, ensure_ascii=False, indent=2))
        if data.get("status") in ("failed", "paused", "unknown"):
            sys.exit(2)
    except requests.RequestException:
        sys.exit("工作台连接中断。请先确认服务已启动，若有请求编号请用原编号核对，避免重复提交。")
    except (ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
