#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
学习通（超星）课程自动刷视频/文档任务点脚本（macOS Safari + Orca）。
通过 orca computer use 驱动 Safari（已登录）。不处理“必交作业”。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

ORCA = os.environ.get("ORCA_CLI_COMMAND", "/Applications/Orca.app/Contents/Resources/bin/orca")
APP = "com.apple.Safari"
BASE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(BASE, "shuake.log")
STATE_PATH = os.path.join(BASE, "shuake_state.json")
STOP_PATH = os.path.join(BASE, "shuake.stop")

WINDOW_ID = None
MAX_VIDEO_WAIT = 45 * 60          # 单个视频最多等待 45 分钟
POLL_SECS = 5
MAX_TRIES = 3                     # 每个小节最多尝试次数（文档等待不足时重试）
VIDEO_STALL_LIMIT = 20            # 连续多少秒没有进度就认为卡住
DOC_WAITS = [8, 25, 50]           # 文档阅读等待时间（按尝试次数）


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def orca(*args, timeout=120):
    cmd = [ORCA, "computer"] + [str(a) for a in args] + ["--json"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": {"code": "timeout", "message": "cli timeout"}}
    out = (p.stdout or "").strip()
    try:
        d = json.loads(out)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {"ok": False, "error": {"code": "bad_output", "message": out[:500], "stderr": (p.stderr or "")[:500]}}


def find_window():
    global WINDOW_ID
    d = orca("list-windows", "--app", APP)
    if d.get("ok"):
        ws = d.get("result", {}).get("windows", [])
        if ws:
            WINDOW_ID = ws[0]["id"]
            return WINDOW_ID
    return WINDOW_ID


def get_tree(tries=6):
    global WINDOW_ID
    if WINDOW_ID is None:
        find_window()
    last = None
    for i in range(tries):
        d = orca("get-app-state", "--app", APP, "--window-id", WINDOW_ID, "--no-screenshot")
        last = d
        if d.get("ok"):
            t = d.get("result", {}).get("snapshot", {}).get("treeText", "")
            if t:
                return t
        time.sleep(1.5)
    raise RuntimeError("get-app-state failed: %s" % json.dumps(last, ensure_ascii=False)[:400])


def click_idx(idx, tries=3):
    for i in range(tries):
        d = orca("click", "--app", APP, "--window-id", WINDOW_ID, "--element-index", idx, "--no-screenshot")
        if d.get("ok"):
            return True
        log("click %s failed: %s" % (idx, json.dumps(d.get("error", {}), ensure_ascii=False)[:200]))
        time.sleep(2)
    return False


def scroll_idx(idx, direction, pages=2):
    d = orca("scroll", "--app", APP, "--window-id", WINDOW_ID,
             "--element-index", idx, "--direction", direction, "--pages", pages, "--no-screenshot")
    return d


def is_outline(t):
    return "heading Tasks Completed" in t and "frame_content-zj" in t


def is_study(t):
    return "heading Chapter" in t and "button Next" in t


def study_ready(t):
    return is_study(t) and ("text Content" in t or "视频播放器" in t or "进度小节" in t or "任务点" in t)


def content_markers(t):
    """判断章节内容（任务点）是否已经渲染出来"""
    for m in ("text 任务点未完成", "text 任务点已完成", "视频播放器", "进度小节",
              "text Ask", "text 100%", "container, Text: 1 2 3 4 5 6 7 8"):
        if m in t:
            return True
    return False


def has_document_markers(t):
    if "text Ask" in t or "text 100%" in t:
        return True
    if re.search(r"container, Text: 1(?: \d+){2,}", t):
        return True
    return False


def find_tabs(t):
    """有些小节顶部有 1/2/3 分页（tab），返回各 tab 的文本节点索引列表。"""
    lines = t.splitlines()
    for i, l in enumerate(lines):
        if "heading Chapter" in l:
            h_ind = leading_tabs(l)
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and re.match(r"^\s*\d+ text ", lines[j]):
                j += 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j >= len(lines):
                return []
            if not lines[j].strip().endswith("container") or leading_tabs(lines[j]) != h_ind:
                return []
            c_ind = leading_tabs(lines[j])
            kids = []
            k = j + 1
            while k < len(lines):
                l3 = lines[k]
                if not l3.strip():
                    k += 1
                    continue
                ind3 = leading_tabs(l3)
                if ind3 <= c_ind:
                    break
                if ind3 == c_ind + 1 and re.match(r"^\s*\d+ text\s*$", l3):
                    kids.append(int(re.match(r"^\s*(\d+)", l3).group(1)))
                k += 1
            if len(kids) >= 2:
                return kids
            return []
    return []


def top_scroll_index(t):
    m = re.search(r"^\t{3}(\d+) scroll area", t, re.M)
    if m:
        return int(m.group(1))
    m = re.search(r"^\s*(\d+) scroll area", t, re.M)
    return int(m.group(1)) if m else None


def parse_outline(t):
    """返回 items = [{idx, key, remaining}]"""
    start = t.find("HTML content frame_content-zj")
    sub = t[start:] if start >= 0 else t
    items = []
    for line in sub.splitlines():
        m = re.match(r"^\s*(\d+) container, Text: (.*)$", line)
        if not m:
            continue
        idx = int(m.group(1))
        x = m.group(2).strip()
        if not re.match(r"^\d+(\.\d+)+ ", x):
            continue
        mm = re.match(r"^(.*?) (\d+) \1 \2$", x)
        if mm:
            items.append({"idx": idx, "key": mm.group(1).strip(), "remaining": int(mm.group(2))})
            continue
        mm = re.match(r"^(.*?) Completed \1 Completed$", x)
        if mm:
            items.append({"idx": idx, "key": mm.group(1).strip(), "remaining": 0})
            continue
        mm = re.match(r"^(.+?) \1$", x)
        if mm:
            items.append({"idx": idx, "key": mm.group(1).strip(), "remaining": 0})
            continue
        items.append({"idx": idx, "key": x, "remaining": None})
    return items


def parse_completed(t):
    m = re.search(r"Tasks Completed: (\d+)/(\d+)", t)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None, None


def leading_tabs(line):
    return len(line) - len(line.lstrip("\t"))


def unfinished_count(t):
    return sum(1 for l in t.splitlines() if l.strip().endswith("text 任务点未完成"))


def first_unfinished_video_button(t):
    """找第一个未完成任务块里的 播放视频/继续播放 按钮索引"""
    lines = t.splitlines()
    n = len(lines)
    for i, l in enumerate(lines):
        if l.strip().endswith("text 任务点未完成"):
            ind = leading_tabs(l)
            for j in range(i + 1, min(n, i + 120)):
                l2 = lines[j]
                if not l2.strip():
                    continue
                ind2 = leading_tabs(l2)
                if ind2 < ind:
                    break
                m = re.match(r"^\s*(\d+) button (播放视频|继续播放|播放)$", l2)
                if m:
                    return int(m.group(1))
    return None


def find_back_index(t):
    m = re.search(r"^\s*(\d+) link .*Back\s*$", t, re.M)
    return int(m.group(1)) if m else None


def find_speed(t):
    lines = t.splitlines()
    for i, l in enumerate(lines):
        if "pop up button 播放速度" in l:
            for j in range(i + 1, min(len(lines), i + 4)):
                m = re.search(r"text (\d+(?:\.\d+)?x)", lines[j])
                if m:
                    return m.group(1)
    return None


def find_progress(t):
    m = re.search(r"进度小节, Value: ([\d.]+)", t)
    return float(m.group(1)) if m else None


def find_duration(t):
    m = re.search(r"Text: 时长 ([\d:]+)", t)
    return m.group(1) if m else None


def find_current(t):
    m = re.search(r"Text: 当前时间 ([\d:]+)", t)
    return m.group(1) if m else None


def wait_for_outline(timeout=40):
    end = time.time() + timeout
    while time.time() < end:
        t = get_tree()
        if is_outline(t) and "container, Text: 1.1" in t:
            return t
        time.sleep(1)
    raise RuntimeError("wait_for_outline timeout; state=%s" % (t[:400] if 't' in dir() else "?"))


def wait_for_study(timeout=50):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        t = get_tree()
        last = t
        if study_ready(t) and (content_markers(t) or find_tabs(t)):
            return t
        time.sleep(1)
    raise RuntimeError("wait_for_study timeout; state=%s" % (last[:400] if last else "?"))


def save_state(state):
    try:
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
    except Exception as e:
        log("save_state error: %s" % e)


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"attempts": {}, "unresolved": []}


def wait_video_completion(done_before, label):
    """点击播放后等待完成：未完成数量减少。"""
    start = time.time()
    last_prog = None
    last_change = time.time()
    retries = 0
    last_log = 0
    while time.time() - start < MAX_VIDEO_WAIT:
        time.sleep(POLL_SECS)
        if os.path.exists(STOP_PATH):
            raise RuntimeError("stop file present")
        t = get_tree()
        if not is_study(t):
            raise RuntimeError("not study page while waiting video: " + t[:300].replace("\n", " | "))
        unc = unfinished_count(t)
        if unc < done_before:
            log("  video done (unfinished %d -> %d)" % (done_before, unc))
            return t
        prog = find_progress(t)
        cur = find_current(t)
        dur = find_duration(t)
        playing = "button 暂停" in t
        now = time.time()
        if prog is not None and (last_prog is None or prog > last_prog + 0.005):
            last_prog = prog
            last_change = now
        if now - last_change > VIDEO_STALL_LIMIT:
            # 尝试重新点播放按钮
            btn = first_unfinished_video_button(t)
            if btn is not None and retries < 3:
                retries += 1
                log("  stalled %ss, retry click play %s (%d/3)" % (VIDEO_STALL_LIMIT, btn, retries))
                click_idx(btn)
                last_change = now
            else:
                raise RuntimeError("video stalled: prog=%s cur=%s dur=%s playing=%s" % (prog, cur, dur, playing))
        if now - last_log > 30:
            last_log = now
            log("  progress %s%% time %s/%s speed=%s playing=%s" % (
                prog, cur, dur, find_speed(t), playing))
    raise RuntimeError("video timeout after %ss" % MAX_VIDEO_WAIT)


def complete_videos(t):
    outer = top_scroll_index(t)
    for k in range(15):
        btn = first_unfinished_video_button(t)
        if btn is None:
            if unfinished_count(t) == 0:
                return t
            # 视频任务点可能还在加载，稍等再检查
            for _ in range(3):
                time.sleep(2)
                t = get_tree()
                btn = first_unfinished_video_button(t)
                if btn is not None:
                    break
            if btn is None:
                return t
        done_before = unfinished_count(t)
        log("  play video button %s (unfinished=%d, speed=%s, dur=%s, outer=%s)" % (
            btn, done_before, find_speed(t), find_duration(t), outer))
        if not click_idx(btn):
            raise RuntimeError("could not click play button")
        t = wait_video_completion(done_before, "video")
        outer = top_scroll_index(t) or outer
    raise RuntimeError("too many videos in one section")


def scroll_document(t):
    outer = top_scroll_index(t)
    if outer is None:
        return
    # 分小步往下滚，保证文档各页都被加载/记录
    for i in range(15):
        scroll_idx(outer, "down", 2)
        time.sleep(0.25)
    scroll_idx(outer, "down", 60)
    time.sleep(0.5)


def handle_study(t, key, attempt, remaining):
    log("STUDY %s (attempt %d, remaining=%d)" % (key, attempt + 1, remaining))
    tabs = find_tabs(t)
    wait_s = DOC_WAITS[min(attempt, len(DOC_WAITS) - 1)]
    if tabs:
        log("  tabs=%d" % len(tabs))
        total_videos = 0
        for ti, tabidx in enumerate(tabs):
            if ti > 0:
                log("  switch to tab %d (idx=%d)" % (ti + 1, tabidx))
                if not click_idx(tabidx):
                    raise RuntimeError("click tab failed")
                time.sleep(1.5)
                t = get_tree()
                end = time.time() + 10
                while time.time() < end and not (content_markers(t) or has_document_markers(t)):
                    time.sleep(1)
                    t = get_tree()
            vstart = unfinished_count(t)
            t = complete_videos(t)
            vplayed = vstart - unfinished_count(t)
            total_videos += vplayed
            log("  tab %d: videos played=%d" % (ti + 1, vplayed))
            if has_document_markers(t):
                scroll_document(t)
                log("  tab %d: document scroll done; waiting %ss" % (ti + 1, wait_s))
                time.sleep(wait_s)
        log("  tabs done, total videos played=%d" % total_videos)
    else:
        vstart = unfinished_count(t)
        t = complete_videos(t)
        vplayed = vstart - unfinished_count(t)
        non_video = remaining - vplayed
        log("  videos played=%d, non-video tasks left=%d" % (vplayed, non_video))
        if non_video <= 0 and not has_document_markers(t):
            return
        scroll_document(t)
        log("  document scroll done; waiting %ss" % wait_s)
        time.sleep(wait_s)
    if os.path.exists(STOP_PATH):
        raise RuntimeError("stop file present")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="最多处理多少个小节，0=不限")
    ap.add_argument("--only", default="", help="只处理 key 包含该字符串的小节")
    args = ap.parse_args()

    global WINDOW_ID
    find_window()
    if not WINDOW_ID:
        log("ERROR: Safari window not found")
        return 1
    log("=== start: window=%s limit=%s only=%r ===" % (WINDOW_ID, args.limit, args.only))
    try:
        _caff = subprocess.Popen(["caffeinate", "-dims"])
        log("caffeinate started pid=%s" % _caff.pid)
    except Exception as e:
        log("caffeinate start failed: %s" % e)
    state = load_state()
    attempts = state.get("attempts", {})
    processed = 0

    try:
        t = get_tree()
        if not is_outline(t):
            # 如果不是章节页，尝试从当前学习页返回
            if is_study(t):
                bi = find_back_index(t)
                if bi:
                    click_idx(bi)
                    t = wait_for_outline()
            else:
                log("ERROR: not on outline page. tree head: " + t[:500].replace("\n", " | "))
                return 1

        while True:
            if os.path.exists(STOP_PATH):
                log("stop file present -> stop")
                break
            if args.limit and processed >= args.limit:
                log("limit reached (%d)" % args.limit)
                break
            items = parse_outline(t)
            done, total = parse_completed(t)
            unknown = [i for i in items if i["remaining"] is None]
            remaining_items = [i for i in items if i["remaining"] is not None and i["remaining"] > 0]
            hw_only = [i for i in remaining_items if "必交作业" in i["key"]]
            cands = [i for i in remaining_items if "必交作业" not in i["key"]
                     and attempts.get(i["key"], 0) < MAX_TRIES
                     and (not args.only or args.only in i["key"])]
            log("OUTLINE completed=%s/%s items=%d remaining_items=%d (hw=%d, 未完成非作业=%d, 可处理=%d, unknown=%d)" % (
                done, total, len(items), len(remaining_items), len(hw_only),
                len(remaining_items) - len(hw_only), len(cands), len(unknown)))
            if not cands:
                unresolved = [i["key"] for i in remaining_items if "必交作业" not in i["key"]]
                log("NO CANDIDATES. unresolved non-hw sections: %s" % json.dumps(unresolved, ensure_ascii=False))
                state["unresolved"] = unresolved
                save_state({"attempts": attempts, "unresolved": unresolved})
                break

            it = cands[0]
            key = it["key"]
            attempts[key] = attempts.get(key, 0) + 1
            save_state({"attempts": attempts, "unresolved": state.get("unresolved", [])})
            log("OPEN %s (remaining=%d, attempt=%d, idx=%d)" % (key, it["remaining"], attempts[key], it["idx"]))
            if not click_idx(it["idx"]):
                raise RuntimeError("click outline item failed")
            t = wait_for_study()
            handle_study(t, key, attempts[key] - 1, it["remaining"])
            # 返回目录
            t = get_tree()
            bi = find_back_index(t)
            if bi is None:
                raise RuntimeError("no Back link on study page")
            if not click_idx(bi):
                raise RuntimeError("click Back failed")
            t = wait_for_outline()
            items2 = parse_outline(t)
            rem2 = next((i["remaining"] for i in items2 if i["key"] == key), None)
            log("RESULT %s: remaining %s -> %s" % (key, it["remaining"], rem2))
            processed += 1
            save_state({"attempts": attempts, "unresolved": state.get("unresolved", [])})
            if rem2 is None:
                log("WARN: key not found in outline after back: %s" % key)
            elif rem2 > 0 and attempts.get(key, 0) >= MAX_TRIES:
                log("WARN: %s still remaining %s after %d attempts" % (key, rem2, attempts[key]))
        log("=== done ===")
        return 0
    except Exception as e:
        log("FATAL: %s" % e)
        save_state({"attempts": attempts, "unresolved": state.get("unresolved", [])})
        return 1


if __name__ == "__main__":
    sys.exit(main())
