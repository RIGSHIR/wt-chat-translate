#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
战争雷霆聊天实时翻译 · 入口

用法：
    python main.py                 # 置顶窗口
    python main.py --console       # 只打终端，用来验证链路
    python main.py --once          # 抓一次当前聊天就退出（不翻译）
    python main.py --dry           # 全套流程但不联网（原文直显）

退出：Ctrl+C，或 Ctrl+F12
"""
from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import core  # noqa: E402

TAG_OF = {"All": "全", "Team": "队", "Squad": "小"}

_LOCK_SOCK = None


def acquire_single_instance(port: int = 47653):
    """绑定一个本地端口做单实例锁；进程退出时自动释放。"""
    global _LOCK_SOCK
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        s.listen(1)
        _LOCK_SOCK = s
        return True
    except OSError:
        return False


def fmt(rec: dict) -> str:
    head = f"[{TAG_OF.get(rec.get('mode'), '?')}] {rec['sender']}"
    t0 = rec.get("_t0")
    cost = f"  ({time.monotonic() - t0:.2f}s)" if t0 else ""
    if rec["dst"] == rec["src"]:
        return f"{head}: {rec['src']}{cost}"
    return f"{head}: {rec['src']}\n      → {rec['dst']}{cost}"


def run_once(cfg: dict) -> None:
    import requests
    s = requests.Session()
    s.trust_env = False
    r = s.get(core.WT_CHAT_URL, params={"lastId": 0}, timeout=3.0)
    data = json.loads(r.content.decode("utf-8"))
    print(f"共 {len(data)} 条")
    for m in data:
        raw = m.get("msg", "")
        norm = core.normalize(raw)
        skip = "跳过" if core.should_skip(norm) else "翻译"
        print(f"  id={m.get('id'):<5} mode={core.map_mode(m.get('mode')):<6} "
              f"enemy={str(m.get('enemy')):<5} [{skip}] {m.get('sender')}: {norm}")


def ensure_stdio() -> None:
    """pythonw 下 sys.stdout 是 None，print 会直接抛异常。改写日志文件。"""
    import os
    if sys.stdout is None or sys.stderr is None:
        log = Path(os.environ.get("TEMP", ".")) / "wt_service.log"
        try:
            f = open(log, "a", encoding="utf-8", errors="replace", buffering=1)
        except Exception:                # noqa: BLE001
            return
        if sys.stdout is None:
            sys.stdout = f
        if sys.stderr is None:
            sys.stderr = f


def ensure_api_key() -> None:
    """从注册表补读用户级环境变量。
    开机自启是由 Explorer 拉起的，它继承的环境块可能早于变量设置，
    直接读注册表最可靠。"""
    import os
    names = ("WT_LLM_KEY", "WT_ZH2EN_KEY")
    missing = [n for n in names if not os.environ.get(n)]
    if not missing:
        return
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            for name in missing:
                try:
                    os.environ[name] = winreg.QueryValueEx(k, name)[0]
                except OSError:
                    pass
    except OSError:
        pass


def main() -> int:
    ensure_stdio()
    ensure_api_key()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:                    # noqa: BLE001
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "config.yaml"))
    ap.add_argument("--console", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    cfg = core.load_config(Path(args.config))
    if args.dry:
        cfg.setdefault("privacy", {})["allow_cloud"] = False

    if args.once:
        run_once(cfg)
        return 0

    if not acquire_single_instance():
        print("[停] 已有一个实例在运行。"
              "要先结束它，在任务管理器里关掉 pythonw.exe，或按 Ctrl+F12。")
        return 2

    print(f"\n[启动] {time.strftime('%Y-%m-%d %H:%M:%S')}")

    translator = core.Translator(cfg)
    in_q: "queue.Queue[dict]" = queue.Queue(maxsize=int(cfg["queue"].get("capacity", 30)))

    if not translator._key_of(cfg["llm"]) and cfg["privacy"].get("allow_cloud", True):
        print("[警告] 未找到 API 密钥，将原文直显。"
              "设置环境变量 WT_LLM_KEY 或在 config.yaml 里填 api_key。")

    comp = None          # Ctrl+F9 输入框（可能未启用）

    poller = core.Poller(cfg, in_q, HERE / "state.json")

    # ── 输出端 ──
    if args.console or not cfg["ui"].get("enabled", True):
        def on_ready(recs: list[dict]) -> None:
            for r in recs:
                print(fmt(r), flush=True)
        overlay = None
    else:
        import overlay as ov
        holder: dict = {}
        app = ov.Overlay(cfg["ui"], on_quit=lambda: holder["app"]._shutdown())
        holder["app"] = app
        overlay = app

        if cfg.get("compose", {}).get("enabled", True):
            import composer as cp
            _ctx_max = int(cfg.get("context", {}).get("max_msgs", 0))
            comp = cp.Composer(app.fg, translator, cfg.get("compose", {}),
                               scale=app.scale,
                               context_provider=lambda: core.build_context(poller, _ctx_max))

            def _sent(zh: str, en: str) -> None:
                app.root.after(0, lambda: app.push([
                    {"sender": "我", "src": zh, "dst": en,
                     "enemy": False, "mode": "All"}]))

            comp.on_sent = _sent
            app.on_compose = comp.toggle

        def on_ready(recs: list[dict]) -> None:   # noqa: F811
            for r in recs:
                print(fmt(r), flush=True)        # 同时写日志，便于事后回查
            app.enqueue(recs)

    worker = core.TranslatorWorker(cfg, in_q, translator, on_ready)

    poller.start()
    worker.start()
    time.sleep(1.2)
    print(f"[就绪] 8111 {'已连接' if poller.ok else '未连接（进对局后自动恢复）'} | "
          f"模型 {cfg['llm'].get('model')} | "
          f"{'终端模式' if overlay is None else '窗口模式，F12 显隐，Ctrl+F12 退出'}")
    if cfg["privacy"].get("allow_cloud", True):
        print("[提示] 云端翻译已开启 — 聊天内容会发送到远端服务。")
    else:
        print("[提示] 云端翻译已关闭 — 原文直显。")
    print()

    if cfg["privacy"].get("allow_cloud", True) and translator._key_of(cfg["llm"]):
        threading.Thread(target=translator.warmup, daemon=True).start()

    bomb = None
    if cfg.get("bombsite", {}).get("enabled") and overlay is not None:
        try:
            import dropcalc
            dc = cfg.get("bombsite", {})
            bomb = dropcalc.BombsiteWindow(overlay.master, dc)
            line = dropcalc.CenterLine(overlay.master, dc, overlay._screen)
            def _on_sample(d) -> None:
                bomb.update(d)
                # 把倒计时同步给中心竖线的滚动横条
                t_ = None
                if d and d.get("release"):
                    t_ = d["release"].get("t")
                line.update_countdown(t_)

            dt = dropcalc.BombsiteTracker(dc, _on_sample)
            dt.start()

            def _next_target(delta: int = 1) -> str:
                if not dt.manual_on:
                    print("[轰炸] 切换目标：手动选择已关闭", flush=True)
                    return "手动选择目标已关闭（先打开开关）"
                i, n, typ = dt.step_target(delta)
                if n <= 0:
                    print("[轰炸] 切换目标：当前没有候选目标", flush=True)
                    return "当前没有候选目标"
                if i == 0:
                    print("[轰炸] 切换目标：自动", flush=True)
                    return f"轰炸目标：自动（共 {n} 个）"
                print(f"[轰炸] 切换目标 {i}/{n}（{typ}）", flush=True)
                return f"轰炸目标 {i}/{n}：{typ}"

            def _target_text() -> str:
                if not dt.manual_on:
                    return "关"
                if dt.count <= 0:
                    return "无目标"
                return f"{dt.manual}/{dt.count}" if dt.manual else "自动"

            overlay.on_cycle_target = _next_target
            _vis = bool(dc.get("visible", False))
            print(f"[轰炸] 已加载（{'显示' if _vis else '默认隐藏，可在手机页面开启'}，"
                  f"弹种 {dt.bomb_kind}，Ctrl+F10 切换目标）", flush=True)
        except Exception as e:             # noqa: BLE001
            print(f"[轰炸] 启动失败：{e}")
            bomb = None

    # 手机页面可控制的开关（需在 web 启动前注册）
    bomb_ctl = None
    if bomb is not None:
        def _bs_set(on: bool) -> None:
            bomb.set_visible(on)
            line.set_visible(on)          # 中心竖线与弹道条同开关
            if on:
                dt.enabled.set()
            else:
                dt.enabled.clear()
            print(f"[轰炸] {'显示' if on else '隐藏'}", flush=True)
        bomb_ctl = _bs_set

    # 最佳爬升速度
    climb_win = None
    climb_ctl = None
    if cfg.get("climb", {}).get("enabled") and overlay is not None:
        try:
            import climb as climbmod
            climb_win = climbmod.ClimbWindow(overlay.master, cfg.get("climb", {}))
            cad = climbmod.ClimbAdvisor(cfg.get("climb", {}), climb_win.update,
                                        on_log=lambda s: print(s, flush=True),
                                        data_path=HERE / "climb_data.json")
            cad.start()
            _cv = bool(cfg.get("climb", {}).get("visible", False))
            print(f"[爬升] 已加载（{'显示' if _cv else '默认隐藏'}，"
                  f"需用不同速度各爬一段才会给出最佳速度）", flush=True)

            def _cl_set(on: bool) -> None:
                climb_win.set_visible(on)
                if on:
                    cad.enabled.set()
                else:
                    cad.enabled.clear()
                print(f"[爬升] {'显示' if on else '隐藏'}", flush=True)
            climb_ctl = _cl_set
        except Exception as e:             # noqa: BLE001
            print(f"[爬升] 启动失败：{e}")
            climb_win = None

    def _on_battle_start() -> None:
        # 只显示当前对局：跳过旧对局积压 + 清空面板
        poller.align_evt.set()
        if overlay is not None:
            overlay.clear()
        print("[对局] 新对局开始，已清空旧消息", flush=True)

    ka = None
    kc = cfg.get("keepalive", {})
    if kc.get("enabled", True):
        ka = core.KeepAlive(translator, kc, on_log=lambda s: print(s, flush=True),
                            on_battle_start=_on_battle_start)
        ka.start()

    web = None
    if cfg.get("web", {}).get("enabled", False):
        try:
            import websend
            web = websend.WebSender(translator, cfg.get("web", {}),
                                    on_log=lambda s: print(s, flush=True),
                                    context_provider=lambda: core.build_context(
                                        poller, int(cfg.get("context", {}).get("max_msgs", 0))))
            url = web.start()
            if bomb is not None and bomb_ctl is not None:
                web.register("dropcalc", "轰炸辅助 + 中心线",
                             lambda: bomb.visible, bomb_ctl)
                try:
                    import ballistics as _bs
                    _kinds = list(_bs.PRESETS.keys())

                    def _set_kind(v: str) -> None:
                        dt.set_kind(v)
                        print(f"[轰炸] 弹种 → {v}", flush=True)

                    web.register_choice("bombkind", "投弹弹种", _kinds,
                                        lambda: dt.bomb_kind, _set_kind)
                except Exception as e:     # noqa: BLE001
                    print(f"[轰炸点] 弹种选择器注册失败：{e}")
                try:
                    def _set_manual(on: bool) -> None:
                        dt.set_manual_on(on)
                        print(f"[轰炸] 手动选择目标 {'开' if on else '关（自动）'}",
                              flush=True)

                    web.register("mtarget", "手动选择轰炸目标",
                                 lambda: dt.manual_on, _set_manual,
                                 group="bomb")
                    web.register_stepper("btarget", "轰炸目标",
                                         _target_text, _next_target,
                                         depends="mtarget")
                except Exception as e:     # noqa: BLE001
                    print(f"[轰炸点] 切换目标控件注册失败：{e}")
            if climb_win is not None and climb_ctl is not None:
                web.register("climb", "最佳爬升速度",
                             lambda: climb_win.visible, climb_ctl)

            # 中译外的目标语言
            try:
                from langs import LANGS
                _lang_names = [f"{k}:{v['name']}" for k, v in LANGS.items()]
                _cur_lang = str(cfg.get("llm", {}).get("zh2en", {}).get("lang") or "en")

                def _set_lang(v: str) -> None:
                    code = v.split(":", 1)[0]
                    translator.cfg.setdefault("zh2en", {})["lang"] = code
                    if web is not None:
                        web.lang = code
                    if comp is not None:
                        comp.lang = code
                    print(f"[语言] 中译外 → {LANGS[code]['name']}", flush=True)

                _label_of = lambda: next(
                    (x for x in _lang_names if x.startswith(_cur_lang + ":")),
                    _lang_names[0])
                web.register_choice("lang", "中译外目标语言", _lang_names,
                                    _label_of, _set_lang)
            except Exception as e:         # noqa: BLE001
                print(f"[语言] 选择器注册失败：{e}")
            print(f"[手机] 浏览器打开 {url}")
            if web.auth:
                print(f"[手机] PIN = {web.token}（首次访问需要填）")
            else:
                print("[手机] 已关闭 PIN 校验，同网段任何设备都能发")
            print()
        except Exception as e:            # noqa: BLE001
            print(f"[手机] 启动失败：{e}")
            web = None

    disp = None
    dc = cfg.get("dispatch", {})
    if dc.get("enabled") and web is not None:
        try:
            import dispatch
            disp = dispatch.Dispatcher(dc, lambda: web.current_urls(),
                                       on_log=lambda s: print(s, flush=True))
            disp.start()
            base = dc.get("public_base", "").rstrip("/")
            print(f"[分发] 手机入口（云端）: {base}/")
        except Exception as e:            # noqa: BLE001
            print(f"[分发] 启动失败：{e}")
            disp = None

    try:
        if overlay is None:
            while poller.is_alive() and worker.is_alive():
                time.sleep(0.5)
        else:
            app.run()
    except KeyboardInterrupt:
        pass
    finally:
        poller.stop()
        worker.stop()
        if ka is not None:
            ka.stop()
        if disp is not None:
            disp.stop()
        if web is not None:
            web.stop()
        if overlay is not None:
            overlay.destroy()
        print(f"\n[统计] {translator.stats} | 已跳过 {poller.skipped} 条 | 队列溢出丢弃 {poller.dropped} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())