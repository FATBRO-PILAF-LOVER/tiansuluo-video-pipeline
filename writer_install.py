"""Optional, user-initiated local writer setup. No provider credentials or cloud calls."""
import os
import shutil
import threading
import zipfile

import config
import setup_writer as setup
import writer


def _target():
    """Do not silently replace a configured endpoint, custom runtime or pinned engine."""
    mode = os.getenv("TSSL_WRITER", "auto").lower()
    engine = os.getenv("TSSL_WRITER_ENGINE", "auto").lower()
    if not setup.supported():
        return None, "自动安装支持 Windows x64。其他系统可接独立接口，或自行指定本机引擎。"
    if mode not in ("local", "auto") or (mode == "auto" and config.LLM_BASE_URL):
        return None, "已有指定的编剧来源。要改用本机，请先在 .env 中设置 TSSL_WRITER=local 并重启。"
    if os.getenv("TSSL_WRITER_BIN") or os.getenv("TSSL_WRITER_GGUF"):
        return None, "已设置自定义模型或引擎路径，请按原配置管理。"
    if engine not in ("auto", "cpu", "vulkan"):
        return None, "请核对 TSSL_WRITER_ENGINE 配置。"
    return ("vulkan" if engine == "vulkan" else "cpu"), ""


def _remaining(name, size):
    path = setup.DEST / name
    part = path.with_suffix(path.suffix + ".part")
    if path.is_file():
        return 0
    return max(0, size - (part.stat().st_size if part.is_file() else 0))


def _sizes(engine):
    archive = setup.archive_name(engine)
    zip_size = setup.PACKAGES[engine][1]
    left = _remaining(archive, zip_size) + _remaining(setup.MODEL, setup.MODEL_SIZE)
    return left, zip_size + setup.MODEL_SIZE


class WriterInstaller:
    """One download per studio process. Refreshing the browser only reads state."""
    def __init__(self):
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.state = {"status": "idle"}

    def snapshot(self):
        with self.lock:
            engine, reason = _target()
            info = writer.status()
            installed = info["provider"] == "local" and info["configured"]
            result = dict(self.state, engine=engine, reason=reason, installed=installed)
            if engine:
                try:
                    left, total = _sizes(engine)
                    result.update(remaining=left, total=total)
                except OSError:
                    result["reason"] = "无法读取编剧目录，请检查 .local/writer 权限。"
            return result

    def busy(self):
        with self.lock:
            return self.state["status"] in ("running", "stopping")

    def stop(self):
        with self.lock:
            if self.busy():
                self.cancel.set()
                self.state.update(status="stopping", message="正在暂停，保留已下载的部分")
            return self.snapshot()

    def start(self, writer_lock):
        with self.lock:
            before = self.snapshot()
            if self.busy() or before["installed"]:
                return before
            if before["reason"]:
                raise ValueError(before["reason"])
            if not writer_lock.acquire(blocking=False):
                raise ValueError("编剧正在处理任务，请稍后再安装。")
            self.cancel.clear()
            self.state = dict(status="running", message="检查可用空间", received=0)
            try:
                threading.Thread(target=self._run, args=(before, writer_lock), daemon=True).start()
            except Exception:
                self.state = dict(status="failed", message="无法启动本机安装线程，请稍后再试。")
                writer_lock.release()
                raise
            return self.snapshot()

    def _run(self, before, writer_lock):
        engine = before["engine"]
        zip_size = setup.PACKAGES[engine][1]

        def progress(filename, phase, received, size):
            title = "模型" if filename == setup.MODEL else "引擎"
            detail = {"checking": "校验", "extracting": "解压", "downloading": "下载",
                      "retrying": "重新连接并下载", "verified": "已校验"}[phase]
            with self.lock:
                if self.cancel.is_set():
                    raise InterruptedError()
                first_size = setup.MODEL_SIZE if model_present else zip_size
                first = (filename == setup.MODEL) == model_present
                self.state.update(message=detail + title, phase=phase,
                                  received=received if first else first_size + received)

        try:
            model_present = (setup.DEST / setup.MODEL).is_file()
            base = setup.DEST
            while not base.exists():
                base = base.parent
            if shutil.disk_usage(base).free < before["remaining"] + 350 * 1024**2:
                raise ValueError("磁盘剩余空间不足，请为模型和解压文件预留约 3 GB。")
            # If only the model was copied, verify it before an engine can make
            # writer.provider() see an apparently usable pair of files.
            if model_present:
                setup.install_model(progress=progress)
            setup.install_binary(engine, progress=progress)
            if not model_present:
                setup.install_model(progress=progress)
            info = writer.status()
            if info["provider"] != "local" or not info["configured"]:
                raise ValueError("文件已下载，请检查编剧引擎设置。")
            final = dict(status="done", received=before["total"], message="本机编剧已安装，可直接预览分镜。")
        except InterruptedError:
            final = dict(status="paused", message="已暂停。继续时将从已下载的部分开始。")
        except (ValueError, RuntimeError) as exc:
            final = dict(status="failed", message=str(exc)[:210])
        except (OSError, zipfile.BadZipFile):
            final = dict(status="failed", message="无法安装文件，请检查可用空间和目录权限后重试。")
        except Exception:
            final = dict(status="failed", message="本机安装中断，请检查网络后重试。")
        finally:
            writer_lock.release()
        with self.lock:
            self.state = final
