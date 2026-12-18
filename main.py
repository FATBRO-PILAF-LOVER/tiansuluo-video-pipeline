"""Command-line client of the local workbench. Preview by default. Never resubmit after a timeout."""
import argparse
import json
import re
import sys
import time
import uuid

import requests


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
    refs = selected(request(client, base+"characters")["characters"], args.character, args.image)
    fields = dict(ref_images=refs, aspect_ratio=args.ratio)
    if not (args.write_only or args.generate):
        return request(client, base+"prompt/preview", dict(fields, theme=args.theme, script=args.theme))
    if args.story:
        fields.update(outline=args.theme, count=args.story, seconds=args.seconds or 5)
    else:
        fields.update(theme=args.theme, duration_sec=args.seconds or 6)
    key = args.request_id or uuid.uuid4().hex
    if not re.fullmatch(r"[0-9a-f]{32}", key):
        raise ValueError("--request-id 应为 32 位小写十六进制")
    print(f"请保留编号。断线后用 python main.py --{'job' if args.generate else 'draft'} {key} --port {args.port} 查询",
          file=sys.stderr, flush=True)
    if args.generate:
        fields.update(request_id=key, shutdown_after=True, quality=args.quality)
        if args.story:
            fields.update(auto_plan=True, transition="auto")
        elif args.raw:
            fields.update(script=args.theme)
        return request(client, base + ("story/generate" if args.story else "generate"), fields)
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
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--character", help="角色仓库名称或文件夹")
    p.add_argument("--image", help="该角色已有的图片文件名")
    p.add_argument("--story", type=int, choices=range(2, 7), help="连续故事的段数")
    p.add_argument("--seconds", type=int, help="单段秒数")
    p.add_argument("--ratio", choices=["9:16", "16:9", "1:1"], default="9:16")
    p.add_argument("--quality", choices=["draft", "standard", "high"], default="standard")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--write-only", action="store_true", help="仅编剧，外部模型可能收费")
    mode.add_argument("--generate", action="store_true", help="提交视频，必要时启动收费资源")
    mode.add_argument("--job", help="仅查询已有视频任务编号")
    mode.add_argument("--draft", help="仅查询已有编剧编号")
    p.add_argument("--resume", action="store_true", help="继续已有任务，可能提交尚未执行的后续段落")
    p.add_argument("--raw", action="store_true", help="单片按原文生成，跳过编剧")
    p.add_argument("--request-id", help="指定本次请求编号，供幂等调用")
    a = p.parse_args(argv)
    if bool(a.job or a.draft) == bool(a.theme and a.theme.strip()):
        p.error("请输入主题，或单独指定 --job / --draft")
    if a.resume and not a.job:
        p.error("--resume 需要 --job")
    if a.raw and (a.story or not a.generate):
        p.error("--raw 仅用于单片 --generate")
    if a.request_id and not (a.generate or a.write_only):
        p.error("--request-id 仅用于提交编剧或生成")
    if a.story and not (a.generate or a.write_only):
        p.error("--story 需要 --write-only 或 --generate")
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
