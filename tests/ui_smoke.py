"""Optional browser check. No real model, credentials, profile, power or video submissions.

Run from the repository root with python -m tests.ui_smoke. Windows Edge by default.
Use --browser /path/to/chromium for other installations.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from tests.support import Isolated, character_lib, config, media, s, sample
import writer
import setup_writer


# An iframe makes the CSS viewport independent of a desktop browser's minimum window size.
PAGE = """<!doctype html><meta charset=utf-8>
<body style="margin:0"><iframe title="Studio test" width="WIDTH" height="840" style="border:0" src="/"></iframe>
<script>
const frame=document.querySelector('iframe');
let step=0;
const tick=setInterval(()=>{
 const doc=frame.contentDocument;
 const get=id=>doc.getElementById(id);
 const btn=text=>Array.from(doc.querySelectorAll('button')).find(b=>b.textContent.trim()===text&&!b.disabled);
 const report=msg=>{clearInterval(tick);fetch('/test-result',{method:'POST',body:msg});};
 if(!get('writerSettings')?.onclick)return;
 if(step===0){
   if(doc.documentElement.scrollWidth>doc.documentElement.clientWidth+1)return report('page overflow');
   step++;get('writerSettings').click();
 }else if(step===1&&get('writerCard')?.querySelector('h3')){
   const m=get('modal'),w=doc.documentElement.clientWidth;
   if(m.scrollWidth>m.clientWidth+1||m.getBoundingClientRect().right>w+1)return report('dialog overflow');
   if(DISPLAY)return report('ok');
   get('close').click();step++;
 }else if(step===2&&btn('连续故事')){
   btn('连续故事').click();
   const input=get('idea');input.value='一只小船过桥';
   input.dispatchEvent(new Event('input',{bubbles:true}));
   step++;btn('选择角色').click();
 }else if(step===3&&btn('使用')){step++;btn('使用').click();}
 else if(step===4&&btn('查看实际描述')){step++;btn('查看实际描述').click();}
 else if(step===5&&get('toast').textContent.includes('HTTP 502')){
   if(get('idea').value!=='一只小船过桥')return report('lost input');
   step++;btn('查看实际描述').click();
 }else if(step===6&&get('modal').open&&doc.querySelector('dialog pre')){
   const text=doc.querySelector('dialog pre').textContent;
   if(!['阿圆','白色围巾','小船过桥'].every(s=>text.includes(s)))return report('lost prompt');
   if(get('modal').scrollWidth>get('modal').clientWidth+1)return report('preview overflow');
   report('ok');
 }
},100);
</script>"""


PLAYER = """<!doctype html><meta charset=utf-8>
<body style="margin:0"><iframe title="Playback" width="WIDTH" height="900" style="border:0" src="/"></iframe>
<script>
const frame=document.querySelector('iframe');
let step=0;
const tick=setInterval(()=>{
 const doc=frame.contentDocument;
 const get=id=>doc.getElementById(id);
 const btn=text=>Array.from(doc.querySelectorAll('button')).find(b=>b.textContent.trim()===text&&!b.disabled);
 const report=msg=>{clearInterval(tick);fetch('/test-result',{method:'POST',body:msg});};
 const v=doc.querySelector('video'),last=doc.querySelector('.chapter-link:last-child');
 // Virtual time otherwise outruns the browser's asynchronous media decoder.
 fetch('/test-wait?step='+step+'&state='+v?.readyState+'&time='+v?.currentTime+
       '&seeking='+v?.seeking+'&current='+last?.getAttribute('aria-current'));
 if(step===0&&get('history')?.onclick){step++;get('history').click();}
 else if(step===1&&btn('打开')){step++;btn('打开').click();}
 else if(step===2&&last&&!last.disabled){step++;last.click();}
 else if(step===3&&v&&!v.seeking&&last?.getAttribute('aria-current')==='true'){
   if(Math.abs(v.currentTime-OFFSET)>.02)return report('wrong chapter');
   if(!doc.querySelector('.chapter-caption').textContent.startsWith('第 COUNT 段'))return report('wrong caption');
   if(doc.documentElement.scrollWidth>doc.documentElement.clientWidth+1)return report('playback overflow');
   step++;btn('原片 1').click();
 }else if(step===4&&v?.readyState&&v.src.includes('?index=0')&&!last){
   step++;btn('成片').click();
 }else if(step===5&&v?.readyState&&last&&!v.src.includes('?index=')){
   step++;last.click();
 }else if(step===6&&v&&!v.seeking&&Math.abs(v.currentTime-OFFSET)<.02){
   const swap=btn('同稿换服务');
   if(!swap)return report('missing service comparison');
   swap.click();btn('创建对比草稿').click();
   if(!btn('导出分镜'))return report('comparison lost storyboard');
   if(!doc.body.textContent.includes('10 秒预估'))return report('comparison lost timing');
   if(doc.querySelector('[data-route="hosted"]')?.ariaPressed!=='true')return report('comparison lost backend');
   if(get('idea').value!=='演示')return report('comparison lost outline');
   step++;get('history').click();
 }else if(step===7&&btn('打开')){
   const search=doc.querySelector('input[aria-label="搜索作品"]');
   if(!search||!doc.querySelector('.historyRow a[download]'))return report('missing quick download');
   search.value='xxx-missing-title';search.dispatchEvent(new Event('input'));
   if(doc.querySelector('.historyRow:not([hidden])'))return report('title filter ignored');
   search.value='小船';search.dispatchEvent(new Event('input'));
   if(!doc.querySelector('.historyRow:not([hidden])'))return report('cannot restore history');
   step++;btn('打开').click();
 }
 else if(step===8&&btn('清空并返回')){
   if(!btn('修改创意'))return report('missing original revise');
   btn('清空并返回').click();
   if(!get('modal').textContent.includes('作品记录'))return report('preservation notice missing');
   btn('取消').click();
   if(!btn('清空并返回')||!doc.querySelector('video'))return report('cancel changed job');
   btn('清空并返回').click();btn('确认清空并返回').click();
   if(get('idea')?.value!==''||get('singleSeconds')?.value!=='6'||doc.querySelector('video'))return report('draft not reset');
   if(frame.contentWindow.localStorage.getItem('tssl.job.0'))return report('old job binding persisted');
   btn('草稿 2').click();
   if(get('idea')?.value!=='演示')return report('other draft changed');
   btn('草稿 1').click();
   step++;get('history').click();
 }else if(step===9&&btn('打开')){step++;btn('打开').click();}
 else if(step===10&&btn('修改创意')&&v){
   btn('修改创意').click();
   if(get('idea')?.value!=='演示'||!btn('导出分镜'))return report('revise lost storyboard');
   report('ok');
 }else if(v?.error)report('playback error '+v.error.code);
},100);
</script>"""


def run(case, browser, width, snapshot=None, playback=None, board=None, hosted=False, prompt=False):
    calls, results, unexpected, visits = [], [], [], []
    intercepted = []
    temp_calls = []
    canvas_calls = []
    receipt = hosted == "receipt"
    if receipt:
        unknown = dict(job_id="f"*32, mode="single", status="unknown", total=1, started_at=1797816727,
                       video_backend="hosted_temp", aspect_ratio="9:16", duration_sec=15, quality="standard",
                       hosted_quote=dict(resolution="768p竖",seconds=15,low_fen=60,high_fen=75),
                       theme="散步", title="散步", message="托管提交回执不明", submitting=True,
                       ref_images=[dict(folder="阿圆",kind="char",image="portrait.png")],
                       plans=[dict(script="保持原稿，走过雨后的桥",duration_sec=15)],
                       segment_paths=[], clips=[], prompt_ids=[], prompt_id=None)
    finished = threading.Event()
    if playback:
        job = s._jobs[playback]
        last = (media.chapter_starts(job["clips"], job["media"]) or [0])[-1]
        html = (PLAYER.replace("WIDTH", str(width)).replace("COUNT", str(job["total"]))
                .replace("OFFSET", str(last)))
    elif board or hosted or prompt:
        file = "ui_prompt.js" if prompt else "ui_hosted.js" if hosted else "ui_storyboard.js"
        if receipt:
            file = "ui_receipt.js"
        script = Path(__file__).with_name(file).read_text(encoding="utf-8")
        html = PAGE.split("<script>")[0].replace("WIDTH", str(width)) + "<script>" + script + "</script>"
    else:
        html = PAGE.replace("WIDTH", str(width)).replace("DISPLAY", "true" if snapshot else "false")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, payload, kind="text/plain", code=200):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            path = urlsplit(self.path).path
            if playback and path == "/test-wait":
                visits.append(self.path)
                time.sleep(.075)
                return self.reply(b"ok")
            visits.append(path)
            if path == "/test":
                return self.reply(html.encode(), "text/html;charset=utf-8")
            if receipt and path in ("/api/jobs", "/api/generate/"+unknown["job_id"]):
                response = {"jobs":[unknown]} if path == "/api/jobs" else unknown
                return self.reply(json.dumps(response).encode(),"application/json")
            if board and path == "/board-fixture":
                return self.reply(json.dumps(board).encode(), "application/json")
            if prompt and path == "/api/updates":
                cursor="render" if intercepted else "writing"
                return self.reply(json.dumps({"cursor":[cursor]}).encode(), "application/json")
            if prompt and path.startswith("/api/drafts/"):
                reply = {"status":"done","result":{"script":"OPTIMIZED: green ball on blue water"}}
                return self.reply(json.dumps(reply).encode(), "application/json")
            if prompt and intercepted and path == "/api/generate/"+intercepted[0]["request_id"]:
                job = dict(intercepted[0], mode="single", total=1, segment_paths=[], clips=[], message="等待实例",
                           status="booting", plans=[], cast=[])
                return self.reply(json.dumps(job).encode(), "application/json")
            if hosted and len(intercepted) >= 2 and path == "/api/generate/"+intercepted[1]["request_id"]:
                job = dict(intercepted[1], mode="story", total=6, segment_paths=[], clips=[],
                           plans=[dict(duration_sec=10, script="演示")]*6, message="模拟断线",
                           status="paused", prompt_id="remote-01")
                return self.reply(json.dumps(job).encode(), "application/json")
            if playback and path in ("/api/jobs", "/api/generate/"+playback, "/api/video/"+playback):
                headers = {"Range": self.headers["Range"]} if self.headers.get("Range") else {}
                r = case.api.get(self.path, headers=headers)
                self.send_response(r.status_code)
                for key in ("content-type", "content-length", "accept-ranges", "content-range"):
                    if key in r.headers:
                        self.send_header(key, r.headers[key])
                self.end_headers()
                try:
                    self.wfile.write(r.content)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass  # Switching clips cancels the old video request.
                return
            if path in ("/", "/api/capabilities", "/api/characters", "/api/writer/setup",
                        "/api/instance/status") or path.startswith("/static/") or ((hosted or prompt or playback) and path.startswith("/api/characters/")):
                r = case.api.get(path)
                if (hosted or prompt) and path == "/api/capabilities":
                    caps = r.json()
                    caps["live_updates"] = bool(prompt)
                    caps.update(video="unconfigured",writer={"configured":True,"provider":"local","label":"本机编剧"})
                    caps["hosted"].update(configured=receipt,storage=False)
                    caps["libtv"]=dict(installed=True,signed_in=True,model=s.libtv.MODEL_NAME,models=s.libtv.MODELS)
                    if prompt:
                        caps.update(video="autodl",max_hourly=3)
                    return self.reply(json.dumps(caps).encode(),"application/json")
                if board and path == "/api/capabilities":
                    # Expose the confirmation dialog. The handler below never forwards a render.
                    return self.reply(json.dumps(dict(r.json(), video="direct")).encode(), "application/json")
                return self.reply(r.content, r.headers["content-type"], r.status_code)
            self.send_error(404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            if length > (1024*1024 if board else 16384):
                return self.send_error(413)
            data = self.rfile.read(length)
            if self.path == "/test-result":
                results.append(data.decode())
                finished.set()
                return self.reply(b"ok")
            if self.path == "/api/heartbeat":
                return self.reply(b'{}', 'application/json')
            if board and self.path == "/api/story/review":
                calls.append(json.loads(data))
                r = case.api.post(self.path, json=calls[-1])
                return self.reply(r.content, "application/json", r.status_code)
            if playback and self.path == "/api/prompt/strengthen":
                r = case.api.post(self.path, json=json.loads(data))
                return self.reply(r.content, "application/json", r.status_code)
            if prompt and self.path.startswith("/api/drafts/"):
                calls.append(json.loads(data))
                reply = {"status":"writing","started_at":time.time()}
                return self.reply(json.dumps(reply).encode(), "application/json")
            if prompt and self.path == "/api/generate":
                intercepted.append(json.loads(data))
                return self.reply(b'{}', "application/json")
            if (hosted or prompt) and self.path == "/api/hosted/reload":
                cfg = dict(s.hosted.capabilities(), configured=True, storage=True)
                return self.reply(json.dumps(cfg).encode(), "application/json")
            if receipt and self.path == "/api/hosted/check-images":
                response = case.api.post(self.path,json=json.loads(data))
                return self.reply(response.content,"application/json",response.status_code)
            if hosted and self.path == "/api/hosted/generate" and json.loads(data)["video_backend"]=="libtv":
                canvas_calls.append(json.loads(data))
                return self.reply(b'{"detail":"canvas offline"}', "application/json", 400)
            if hosted and self.path == "/api/hosted/generate" and json.loads(data)["video_backend"]=="hosted_temp":
                temp_calls.append(json.loads(data))
                return self.reply(b'{"detail":"temporary blocked"}', "application/json", 400)
            if hosted and self.path == "/api/hosted/story/generate":
                intercepted.append(json.loads(data))
                return self.reply(b'{}', "application/json")
            if hosted and len(intercepted) == 2 and self.path == "/api/generate/"+intercepted[1]["request_id"]+"/resume":
                intercepted.append(json.loads(data))
                return self.reply(b'{}', "application/json")
            if ((board and self.path == "/api/story/generate") or
                    (hosted and self.path == "/api/hosted/generate")):
                intercepted.append(json.loads(data))
                return self.reply(b'{"detail":"offline test"}', "application/json", 400)
            if self.path != "/api/prompt/preview":
                unexpected.append(self.path)
                return self.send_error(403)
            calls.append(json.loads(data))
            if len(calls) == 1:
                return self.send_error(502, "Simulated outage")
            r = case.api.post(self.path, json=calls[-1])
            self.reply(r.content, "application/json", r.status_code)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile, \
            ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        try:
            # Some Edge launchers detach immediately. A new profile is safe to try
            # only if the application never got a request. Never retry UI failures.
            for attempt in range(2):
                png = Path(profile)/f"page-{attempt}.png"
                cmd = [str(browser), "--headless", "--disable-features=msEdgeFirstRunExperience,msEdgeStartupBoost",
                       "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
                       "--disable-extensions", "--disable-sync", "--disable-component-update", "--disable-gpu",
                       "--no-proxy-server", "--user-data-dir="+str(Path(profile)/f"profile-{attempt}"),
                       f"--window-size={max(width+20,590)},940",
                       # Allow enough virtual time for iframe reloads and local FFmpeg preflight.
                       "--virtual-time-budget=18000" if board or hosted or playback else "--virtual-time-budget=9000",
                       "--screenshot="+str(png), f"http://127.0.0.1:{http.server_port}/test"]
                p = subprocess.run(cmd, capture_output=True, check=True, timeout=40,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                # The launcher can exit before Edge finishes the iframe reload. Keep
                # serving the original run while it is active, without resubmitting.
                if not finished.wait(8) and visits and not png.exists():
                    finished.wait(32)
                if finished.is_set() or visits or calls or unexpected or png.exists():
                    break
                if not attempt:
                    print("Browser exited before navigation, retrying once with an empty profile")
            if not results:
                print("Browser:", p.returncode, p.stderr.decode(errors="replace")[:500])
            if results or png.is_file():
                # Wait for a new complete screenshot before recycling the profile.
                for _ in range(60):
                    try:
                        data = png.read_bytes()
                        if data.endswith(b"IEND\xaeB`\x82"):
                            if snapshot:
                                snapshot.write_bytes(data)
                            break
                    except (FileNotFoundError, PermissionError):
                        pass
                    time.sleep(.1)
                else:
                    case.fail("Browser did not produce a complete PNG")
        finally:
            http.shutdown()
    if not results:
        print("Requests:", visits[-8:])
    case.assertEqual(results, ["ok"], f"viewport {width}px, {len(calls)} preview(s), {unexpected}")
    case.assertFalse(unexpected)
    case.assertEqual(list(s._jobs), [playback] if playback else [])
    if prompt:
        case.assertIn("/api/updates", visits)
        case.assertEqual(len(calls), 1)
        case.assertEqual(len(intercepted), 1)
        case.assertEqual(intercepted[0]["theme"], calls[0]["theme"])
        case.assertEqual(intercepted[0]["script"], "OPTIMIZED: green ball on blue water")
        case.assertNotIn("video_backend", intercepted[0])
        print("PASS", width, "px optimized prompt retained across service changes and displayed during boot")
        return
    if receipt:
        case.assertFalse(temp_calls or calls)
        case.assertEqual(len(intercepted),1)
        sent=intercepted[0]
        case.assertNotEqual(sent["request_id"],unknown["job_id"])
        case.assertEqual(sent["video_backend"],"hosted_direct")
        case.assertEqual(sent["script"],unknown["plans"][0]["script"])
        for field in ("ref_images","aspect_ratio","duration_sec","quality","theme"):
            case.assertEqual(sent[field],unknown[field])
        case.assertNotIn("hosted_urls",sent)
        case.assertNotIn("allow_public_upload",sent)
        case.assertFalse(sent["shutdown_after"])
        print("PASS",width,"px unknown receipt, original preserved, copy without sending, explicit direct confirmation (blocked)")
        return
    if hosted:
        case.assertEqual(len(canvas_calls),1)
        case.assertEqual(canvas_calls[0]["libtv_project"],"demo-project")
        case.assertEqual(canvas_calls[0]["libtv_model"],s.libtv.MINI_KEY)
        case.assertIs(canvas_calls[0]["confirm_libtv"],True)
        case.assertFalse(canvas_calls[0]["shutdown_after"])
        case.assertNotIn("hosted_urls",canvas_calls[0])
        case.assertEqual(len(temp_calls),1)
        case.assertTrue(temp_calls[0]["allow_public_upload"])
        case.assertEqual(temp_calls[0]["quality"],"detail")
        case.assertNotIn("hosted_urls",temp_calls[0])
        case.assertEqual(len(intercepted),3)
        first,second,recovery=intercepted
        case.assertEqual(recovery, dict(retrieve_only=True, hosted_urls=[], task_id=""))
        case.assertEqual(first["hosted_urls"],["https://img.invalid/a.png?test=canary"])
        case.assertEqual(first["video_backend"],"hosted")
        case.assertFalse(first["shutdown_after"] or second["shutdown_after"])
        case.assertEqual(second["video_backend"],"hosted_s3")
        case.assertNotIn("hosted_urls",second)
        case.assertEqual((second["count"],second["seconds"],second["long_story"]),(6,10,True))
        case.assertEqual(second["transition"],"auto")
        print("PASS",width,"px direct default, public consent, 1088p/1080p, link privacy, 2K guard, S3 continuity, retrieve only (blocked)")
        return
    if board:
        case.assertEqual(len(calls), 5)
        case.assertEqual(calls[0]["ref_images"], [])
        case.assertEqual(calls[2], calls[3])
        case.assertEqual(len(intercepted), 1)
        req = intercepted[0]
        case.assertTrue(req["long_story"])
        case.assertFalse(req["auto_plan"])
        case.assertEqual(req["segments"], calls[4]["segments"])
        case.assertEqual([seg["duration_sec"] for seg in req["segments"]], [10]*6)
        print("PASS", width, "px", "story import, editing, export and explicit one-minute submission (blocked)")
        return
    if not snapshot and not playback:
        case.assertEqual(len(calls), 2)
        case.assertEqual(calls[0], calls[1])
    else:
        case.assertFalse(calls)
    print("PASS", width, "px", "playback" if playback else "setup" if snapshot else "setup, cast and 502 recovery")


def playback_fixture():
    """Two tiny local clips. Never submit work to the server."""
    from tests.support import film, planner
    jid = "a"*32
    paths = [str(Path(config.OUTPUTS_DIR)/(name+".mp4")) for name in ("blue", "red")]
    for path, color in zip(paths, ("blue", "red")):
        sample(Path(path), color)
    clips = [media.inspect_clip(path) for path in paths]
    merged = str(Path(config.FINAL_DIR)/"story.mp4")
    media.concat_shots(paths, merged, clips=clips)
    plan = planner._render(film(2), [], 5, "9:16")
    s._jobs[jid] = dict(mode="story", status="done", total=2, started_at=1, story=plan, request={"outline":"演示"},
                        clips=clips, themes=["蓝色", "红色"], segment_paths=paths,
                        subs=[{"output_path":p} for p in paths], output_path=merged,
                        media=media.inspect_clip(merged), message="成片已保存")
    return jid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, default=Path(os.getenv("ProgramFiles(x86)", "")) /
                        "Microsoft/Edge/Application/msedge.exe")
    parser.add_argument("--preview-dir", type=Path, help="Save additional writer setup screenshots")
    parser.add_argument("--playback", action="store_true", help="Also exercise H.264 chapter seeking and raw clip switching")
    parser.add_argument("--hosted", action="store_true", help="Check hosted forms without any external service")
    parser.add_argument("--storyboard", action="store_true", help="Also check JSON import, editing, preview and export")
    args = parser.parse_args()
    if not args.browser.is_file():
        parser.error("Specify an installed Chromium browser with --browser.")
    case = Isolated()
    try:
        case.setUp()
        case.swap(config, "COMFYUI_BASE_URL", "")
        case.swap(config, "LLM_BASE_URL", "")
        case.swap(writer, "DEST", case.root / "writer")
        case.swap(setup_writer, "DEST", case.root / "writer")
        os.environ["TSSL_WRITER"] = "auto"
        character_lib.create_character("阿圆", "绿色纸球，白色围巾")
        for width in (390, 1280):
            if args.preview_dir:
                args.preview_dir.mkdir(exist_ok=True, parents=True)
                run(case, args.browser, width, args.preview_dir.resolve()/f"setup-{width}.png")
            run(case, args.browser, width)
        if args.storyboard:
            from tests.test_storyboard import example
            board = example([{"folder":"阿圆", "kind":"char"}])
            for width in (390, 1280):
                dest = args.preview_dir.resolve()/f"edit-{width}.png" if args.preview_dir else None
                run(case, args.browser, width, snapshot=dest, board=board)
        if args.playback:
            jid = playback_fixture()
            for width in (390, 1280):
                run(case, args.browser, width, playback=jid)
            s._jobs.pop(jid)
        if args.hosted:
            shot=case.root/"actor.mp4"
            sample(shot,"blue")
            (Path(config.CHARACTER_LIB_DIR)/"阿圆"/"portrait.png").write_bytes(Path(media.end_frame(str(shot))).read_bytes())
            for width in (390,1280):
                dest=args.preview_dir.resolve()/f"hosted-{width}.png" if args.preview_dir else None
                run(case,args.browser,width,snapshot=dest,hosted=True)
                run(case,args.browser,width,hosted="receipt")
                run(case,args.browser,width,prompt=True)
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
