#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
学习通（超星）课程 后台刷课脚本（不抢前台 / 可在 Safari 处于其它 Stage Manager 舞台时运行）。
- 通过无障碍点击 (AXPress) 操作：播放视频、点 Next、切 tab、返回
- 文档用键盘滚动 (Home / PageDown / End)
- 网址导航用 Cmd+L + 粘贴 + 回车
- 主线：从起始小节开始沿 Next 顺序遍历；结束时回目录核对；遗留项用记录的 URL 重试
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import threading

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import shuake as m  # noqa: E402

ORCA = m.ORCA
APP = m.APP
WID = m.WINDOW_ID
BG_LOG = os.path.join(BASE, "shuake_bg.log")
BG_STATE = os.path.join(BASE, "shuake_bg_state.json")
STOP_PATH = os.path.join(BASE, "shuake_bg.stop")

DOC_WAITS = [75, 120, 180]      # 文档任务：滚动后等待阅读判定的秒数（按尝试次数）
MAX_TRIES = 3
MAX_SECTION_TRIES = 5           # 遍历中 Next 失败的最大重试


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(BG_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def run(*args, timeout=60):
    cmd = [ORCA, "computer"] + [str(a) for a in args] + ["--json"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": {"code": "timeout"}}
    out = (p.stdout or "").strip()
    try:
        d = json.loads(out)
        iff = isinstance(d, dict)
        return d if iff else {"ok": False, "error": {"code": "bad_output", "message": out[:200]}}
    except Exception:
        return {"ok": False, "error": {"code": "bad_output", "message": out[:200]}}


def press(key):
    return run("press-key", "--app", APP, "--window-id", WID, "--key", key, "--no-screenshot")


def load_bg_state():
    if os.path.exists(BG_STATE):
        try:
            with open(BG_STATE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"attempts": {}, "unresolved": [], "urls": {}}


def save_bg_state(st):
    try:
        with open(BG_STATE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
    except Exception as e:
        log("save state error: %s" % e)


def get_tree():
    return m.get_tree()


def page_blank(t):
    """Safari 内容进程卡死时，无障碍树里只剩工具栏，没有 HTML content。"""
    return "HTML content" not in t


def recover_blank(timeout=30):
    """内容区空白/卡死时点击工具栏 Reload 恢复页面；恢复失败返回 None。"""
    t = get_tree()
    mm = re.search(r"^\s*(\d+) button Reload this page\s*$", t, re.M)
    if not mm:
        return None
    log("页面内容为空，尝试重新加载")
    run("click", "--app", APP, "--window-id", WID, "--element-index", int(mm.group(1)), "--no-screenshot")
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(1.5)
        tt = get_tree()
        if not page_blank(tt):
            log("重新加载后页面已恢复")
            return tt
    return None


def get_url(t):
    mm = re.search(r"smart search field, Value: (\S+)", t)
    return mm.group(1) if mm else None


def leave_notice_next(t):
    """作业页/有未完成任务的章节，点 Next 会弹出“还有未完成任务点”提示；返回提示里 link Next 的元素编号。"""
    if "unfinished tasks" in t or "未完成的任务" in t or "还有未完成" in t:
        mm = re.search(r"^\s*(\d+) link Next\s*$", t, re.M)
        if mm:
            return int(mm.group(1))
    return None


def study_title(t):
    mm = re.search(r"heading Chapter\s*\n\s*\d+ text (.+)", t)
    return mm.group(1).strip() if mm else None


def nav_url(url, want="study", timeout=45):
    run("hotkey", "--app", APP, "--window-id", WID, "--key", "CmdOrCtrl+L", "--no-screenshot")
    run("paste-text", "--app", APP, "--window-id", WID, "--text", url, "--no-screenshot")
    run("press-key", "--app", APP, "--window-id", WID, "--key", "Return", "--no-screenshot")
    end = time.time() + timeout
    last = ""
    while time.time() < end:
        time.sleep(1)
        t = get_tree()
        last = t
        if want == "study":
            if m.is_study(t) and (m.content_markers(t) or m.find_tabs(t)):
                return t
        else:
            if m.is_outline(t) and "container, Text: 1.1" in t:
                return t
    raise RuntimeError("course navigation timed out")


def wait_outline_from(t, timeout=40):
    # 如果当前不在目录，点 Back 链接
    if not m.is_outline(t):
        bi = m.find_back_index(t)
        if bi is None:
            raise RuntimeError("no Back link")
        if not m.click_idx(bi):
            raise RuntimeError("click Back failed")
    end = time.time() + timeout
    last = ""
    while time.time() < end:
        time.sleep(1)
        tt = get_tree()
        last = tt
        if m.is_outline(tt) and "container, Text: 1.1" in tt:
            return tt
    raise RuntimeError("wait_outline timeout: " + last[:300].replace("\n", " | "))


def wait_study_after_next(previous_url, timeout=50):
    end = time.time() + timeout
    last = ""
    while time.time() < end:
        time.sleep(1)
        t = get_tree()
        last = t
        if get_url(t) and get_url(t) != previous_url and m.is_study(t) and (m.content_markers(t) or m.find_tabs(t)):
            return t
    raise RuntimeError("wait_study_after_next timeout: " + last[:300].replace("\n", " | "))


def scroll_doc_keys():
    """后台键盘滚动：逐页往下翻，保证文档各页都被显示。"""
    press("Home")
    n = 30
    for _ in range(n):
        press("PageDown")
        time.sleep(0.05)
    press("End")
    time.sleep(0.2)


def click_next(t):
    mm = re.search(r"^\s*(\d+) button Next\s*$", t, re.M)
    if not mm:
        return False
    idx = int(mm.group(1))
    r = run("click", "--app", APP, "--window-id", WID, "--element-index", idx, "--no-screenshot")
    if r.get("ok"):
        return True
    log("Next click failed: %s" % json.dumps(r.get("error", {}), ensure_ascii=False)[:200])
    return False


def handle_bg(t, key, attempt, remaining, label=""):
    """处理当前页面的任务点：视频/文档（可带 tab）。返回一些统计。"""
    tabs = m.find_tabs(t)
    wait_s = DOC_WAITS[min(attempt, len(DOC_WAITS) - 1)]
    stats = {"videos": 0, "docs": 0, "tabs": len(tabs)}
    if tabs:
        for ti, tabidx in enumerate(tabs):
            if ti > 0:
                r = run("click", "--app", APP, "--window-id", WID, "--element-index", tabidx, "--no-screenshot")
                time.sleep(1.2)
                t = get_tree()
                end = time.time() + 10
                while time.time() < end and not (m.content_markers(t) or m.has_document_markers(t)):
                    time.sleep(1)
                    t = get_tree()
            vstart = m.unfinished_count(t)
            t = m.complete_videos(t)
            vplayed = vstart - m.unfinished_count(t)
            stats["videos"] += vplayed
            if m.has_document_markers(t):
                scroll_doc_keys()
                stats["docs"] += 1
                log("  tab %d: doc scroll, wait %ss" % (ti + 1, wait_s))
                time.sleep(wait_s)
        log("  %s tabs=%d videos=%d docs=%d" % (label, len(tabs), stats["videos"], stats["docs"]))
    else:
        vstart = m.unfinished_count(t)
        t = m.complete_videos(t)
        vplayed = vstart - m.unfinished_count(t)
        stats["videos"] = vplayed
        non_video = remaining - vplayed
        if non_video > 0 or m.has_document_markers(t):
            scroll_doc_keys()
            stats["docs"] = 1
            log("  %s non_video=%d: doc scroll, wait %ss" % (label, non_video, wait_s))
            time.sleep(wait_s)
        log("  %s videos=%d docs=%d" % (label, stats["videos"], stats["docs"]))
    return stats


def find_remaining_nonhw(t):
    items = m.parse_outline(t)
    rem = []
    for i, it in enumerate(items):
        if it["remaining"] is not None and it["remaining"] > 0 and "必交作业" not in it["key"]:
            rem.append((i, it))
    return items, rem


def notify_progress(message):
    script = ('on run argv\n'
              'display notification (item 1 of argv) with title "学习通 · 自动学习"\n'
              'end run')
    subprocess.run(["/usr/bin/osascript", "-e", script, message],
                   capture_output=True, timeout=15, check=True)


def record_total(status, tree):
    done, total = m.parse_completed(tree)
    if done is None or total is None:
        raise RuntimeError("课程目录缺少已完成任务点总数")
    status["total"] = f"{done}/{total}"
    status["summary"] = f"截至 {time.strftime('%H:%M')}，课程任务点已完成 {done}/{total}，剩余 {total - done} 项。"
    log(status["summary"])


def report_periodically(status, finished, first_report):
    deadline = first_report or time.time() + 600
    while not finished.wait(max(0, deadline - time.time())):
        try:
            notify_progress(status["summary"])
            log("已请求发送通知：" + status["summary"])
        except Exception as exc:
            log("进度通知发送失败 %s" % type(exc).__name__)
        deadline = max(deadline + 600, time.time() + 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start-key", default="6.3.2.1 糖酵解途径")
    ap.add_argument("--start-url", default="")
    ap.add_argument("--window-id", type=int, default=0)
    ap.add_argument("--no-transit", action="store_true", help="跳过 Next 遍历，直接做遗留项重试")
    ap.add_argument("--first-report", type=float, default=0)
    args = ap.parse_args()

    global WID
    if args.window_id:
        WID = args.window_id
        m.WINDOW_ID = WID
    else:
        if not m.find_window():
            log("ERROR: Safari window not found")
            return 1
        WID = m.WINDOW_ID
    log("=== bg start window=%s start=%r ===" % (WID, args.start_key))
    try:
        _caff = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log("caffeinate started pid=%s" % _caff.pid)
    except Exception as e:
        log("caffeinate failed: %s" % e)

    status = {"total": "待核实", "summary": "正在核对课程目录。"}
    finished = threading.Event()
    threading.Thread(target=report_periodically, args=(status, finished, args.first_report), daemon=True).start()
    st = load_bg_state()
    attempts = st.setdefault("attempts", {})
    urls = st.setdefault("urls", {})
    start_url = args.start_url or urls.get(args.start_key) or ""

    try:
        # 1) 确保在起始 study 页
        t = get_tree()
        if page_blank(t):
            t = recover_blank() or get_tree()
        if "toggle button Close" in t and "detect.chaoxing.com" in t:
            mm = re.search(r"^\s*(\d+) toggle button Close", t, re.M)
            if mm:
                log("关闭学习通账号提示弹窗")
                m.click_idx(int(mm.group(1)))
                time.sleep(3)
                t = get_tree()
                if page_blank(t):
                    t = recover_blank() or get_tree()
        if m.is_outline(t):
            if not start_url:
                raise RuntimeError("on outline and no start-url known")
            t = nav_url(start_url, "study")
        elif m.is_study(t):
            cur = study_title(t)
            if not cur or (not args.start_key.endswith(cur)):
                if not start_url:
                    raise RuntimeError("on unexpected page %r and no start-url" % cur)
                t = nav_url(start_url, "study")
        else:
            if start_url:
                log("当前不在课程页，按起始链接返回")
                t = nav_url(start_url, "study")
            else:
                raise RuntimeError("unexpected page: " + t[:200].replace("\n", " | "))

        # 2) 去目录拿全量顺序 & 剩余数；记录主链起点之前已完成情况
        t_out = wait_outline_from(t)
        record_total(status, t_out)
        items0, _ = find_remaining_nonhw(t_out)
        log("outline snapshot: completed=%s items=%d remaining_nonhw_items=%d" % (
            m.parse_completed(t_out)[0], len(items0), len(find_remaining_nonhw(t_out)[1])))
        st["unresolved"] = [it["key"] for _, it in find_remaining_nonhw(t_out)[1]]
        save_bg_state(st)
        cur_url = get_url(t) or start_url
        t = nav_url(cur_url, "study")

        if not args.no_transit:
            # 3) 主链：从 start_key 起顺序 Next 遍历
            start_url = get_url(t) or start_url
            urls[args.start_key] = start_url
            keys = [it["key"] for it in items0]
            if args.start_key not in keys:
                raise RuntimeError("start-key not found in outline: %s" % args.start_key)
            si = keys.index(args.start_key)
            # 起点已完成时，从最近一个已记录 URL 的小节恢复，避免每次重启把已完成的小节全部重走一遍
            first_rem = None
            for idx in range(si, len(items0)):
                it0 = items0[idx]
                if (it0["remaining"] or 0) > 0 and "必交作业" not in it0["key"]:
                    first_rem = idx
                    break
            if first_rem is not None and first_rem > si:
                r = si
                for idx in range(first_rem, si - 1, -1):
                    if keys[idx] in urls:
                        r = idx
                        break
                if r > si:
                    si = r
                    t = nav_url(urls[keys[si]], "study")
            seq = items0[si:]
            log("TRANSIT start index=%d, total=%d, first=%s, last=%s" % (
                si, len(seq), seq[0]["key"], seq[-1]["key"]))
            for j, it in enumerate(seq):
                key = it["key"]
                rem = it["remaining"] if it["remaining"] is not None else 0
                if os.path.exists(STOP_PATH):
                    raise RuntimeError("stop file present")
                if j > 0:
                    # 上一节处理完，已在上一页；点 Next。
                    # 页面刚加载完时点击可能被丢弃，所以每次点击后短等，没跳转就重新取树再点。
                    prev_url = get_url(t)
                    t = None
                    last_err = ""
                    for kk in range(5):
                        tt = get_tree()
                        if page_blank(tt):
                            tt = recover_blank() or get_tree()
                        ni = leave_notice_next(tt)
                        if ni is not None:
                            log("检测到未完成任务提示，点击提示里的 Next 继续")
                            m.click_idx(ni)
                        else:
                            if not click_next(tt):
                                last_err = "Next click failed"
                                time.sleep(3)
                                continue
                            time.sleep(2.5)
                            ntt = get_tree()
                            ni2 = leave_notice_next(ntt)
                            if ni2 is not None:
                                log("检测到未完成任务提示，点击提示里的 Next 继续")
                                m.click_idx(ni2)
                        end = time.time() + 15
                        got = None
                        while time.time() < end:
                            time.sleep(1)
                            nt = get_tree()
                            if page_blank(nt):
                                continue
                            nu = get_url(nt)
                            if nu and nu != prev_url and m.is_study(nt) and (m.content_markers(nt) or m.find_tabs(nt)):
                                got = nt
                                break
                        if got is not None:
                            t = got
                            break
                        last_err = "页面未跳转"
                        log("Next 未生效（第 %d 次），重试" % (kk + 1))
                        time.sleep(2)
                    if t is None:
                        raise RuntimeError("Next failed at seq j=%d key=%s (%s)" % (j, key, last_err))
                url = get_url(t)
                if url:
                    urls[key] = url
                    save_bg_state(st)
                title = study_title(t)
                expected = key.split(" ", 1)[1] if " " in key else key
                if title and expected and title != expected and title not in expected and expected not in title:
                    log("WARN title mismatch: page=%r expected=%r key=%s" % (title, expected, key))
                if "必交作业" in key:
                    log("SKIP hw %s" % key)
                    continue
                if rem > 0:
                    if "Chapter Quiz" in t and "视频播放器" not in t and not m.has_document_markers(t):
                        attempts[key] = MAX_TRIES
                        save_bg_state(st)
                        log("SKIP quiz/思考题（无法自动完成）: %s" % key)
                        continue
                    attempts[key] = attempts.get(key, 0) + 1
                    save_bg_state(st)
                    log("DO  [%d/%d] %s remaining=%d attempt=%d" % (j + 1, len(seq), key, rem, attempts[key]))
                    handle_bg(t, key, 0, rem, label=key)
                    if url:
                        record_total(status, wait_outline_from(get_tree()))
                        t = nav_url(url, "study")
                else:
                    log("--  [%d/%d] %s (already done)" % (j + 1, len(seq), key))

        # 4) 回目录核对，重试遗留项
        while True:
            t = get_tree()
            if not m.is_outline(t):
                t = wait_outline_from(t)
            record_total(status, t)
            items, rem = find_remaining_nonhw(t)
            log("VERIFY completed=%s/%s remaining_nonhw_items=%d (tasks=%d)" % (
                m.parse_completed(t)[0], m.parse_completed(t)[1], len(rem), sum(it["remaining"] for _, it in rem)))
            if not rem:
                log("ALL DONE (non-homework)")
                st["unresolved"] = []
                save_bg_state(st)
                break
            cand = None
            for _, it in rem:
                if attempts.get(it["key"], 0) < MAX_TRIES and urls.get(it["key"]):
                    cand = it
                    break
            if cand is None:
                log("NO MORE CANDIDATES; unresolved=%s" % json.dumps([it["key"] for _, it in rem], ensure_ascii=False))
                st["unresolved"] = [it["key"] for _, it in rem]
                save_bg_state(st)
                break
            key = cand["key"]
            attempts[key] = attempts.get(key, 0) + 1
            save_bg_state(st)
            log("RETRY %s remaining=%d attempt=%d" % (key, cand["remaining"], attempts[key]))
            tt = nav_url(urls[key], "study")
            handle_bg(tt, key, attempts[key] - 1, cand["remaining"], label="retry:" + key)
            # 回目录，下一轮核对
            t = get_tree()
            wait_outline_from(t)
        notify_progress("本次运行结束。目录进度 %s。" % status["total"])
        log("=== bg done ===")
        return 0
    except Exception as e:
        log("FATAL: %s" % e)
        save_bg_state(st)
        notify_progress("自动推进已停止，请查看运行日志。")
        return 1
    finally:
        finished.set()


if __name__ == "__main__":
    sys.exit(main())
