#!/usr/bin/env python3
"""Read a local video and create an independent media report + PNG contact sheet."""

import argparse
import hashlib
import json
import os
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import re
import subprocess
import sys


FIELDS = {
    "width": "视频宽度（px）", "height": "视频高度（px）",
    "orientation": "显示方向", "video_codec": "视频编码", "pixel_format": "像素格式",
    "duration_s": "容器时长（秒）", "fps": "平均帧率（fps）",
    "audio_tracks": "音轨数", "audio_codec": "首轨编码",
    "sample_rate": "首轨采样率（Hz）", "channels": "首轨声道数",
}
TOLERANCE = {"duration_s": "duration_tolerance_s", "fps": "fps_tolerance"}
AUDIO = {"audio_codec", "sample_rate", "channels"}
ORIENTATIONS = {"portrait": "竖屏", "landscape": "横屏", "square": "方形"}


class CheckError(Exception):
    """A short diagnostic that does not echo local paths, tags or raw tool logs."""


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise CheckError("规格中有重名字段，请只保留一个值。")
    return fields


def read_spec(path):
    if path is None:
        return {}, ""
    if not path.is_file():
        raise CheckError("请提供存在的规格 JSON 文件。")
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_fields,
                          parse_float=Decimal)
    except (ValueError, UnicodeError):
        raise CheckError("规格必须是 UTF-8 JSON。")
    if not isinstance(data, dict) or data.keys() - FIELDS.keys() - set(TOLERANCE.values()):
        raise CheckError("规格需为单个对象，字段请对照 references/example.json。")
    for parent, tolerance in TOLERANCE.items():
        if tolerance in data and parent not in data:
            raise CheckError(f"{tolerance} 需与 {parent} 一起提供。")
    for key, value in data.items():
        if key in {"duration_s", "fps", *TOLERANCE.values()}:
            try:
                if type(value) not in (int, Decimal) and not (
                    key == "fps" and isinstance(value, str) and re.fullmatch(r"[0-9]+/[0-9]+", value)
                ):
                    raise ValueError
                data[key] = Fraction(value)
                valid = data[key] >= 0 if key in TOLERANCE.values() else data[key] > 0
            except (ValueError, ZeroDivisionError):
                valid = False
        elif key == "orientation":
            valid = isinstance(value, str) and value in ORIENTATIONS
        elif key in {"video_codec", "pixel_format", "audio_codec"}:
            valid = isinstance(value, str) and re.fullmatch(r"[a-z0-9_]{1,48}", value)
        else:
            valid = type(value) is int and value >= (0 if key == "audio_tracks" else 1)
        if not valid:
            raise CheckError(f"请检查规格字段 {key} 的类型与取值。")
    if data.get("audio_tracks") == 0 and AUDIO.intersection(data):
        raise CheckError("零音轨与首轨要求冲突。")
    return data, hashlib.sha256(raw).hexdigest()


def run(tool, args, stage):
    try:
        proc = subprocess.run([tool, *args], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={k: v for k, v in os.environ.items() if k != "FFREPORT"})
    except FileNotFoundError:
        raise CheckError(f"未找到 {tool}，请检查 PATH。")
    if proc.returncode or proc.stderr.strip():
        raise CheckError(f"{stage}时 {tool} 报错。请检查本地媒体、解码器与命令版本。")
    return proc.stdout


def ratio(value):
    try:
        return Fraction(str(value).replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        return None


def probe(path):
    entries = (
        "format=format_name,start_time,duration:"
        "stream=index,codec_type,codec_name,width,height,sample_aspect_ratio,pix_fmt,"
        "avg_frame_rate,r_frame_rate,start_time,duration,sample_rate,channels:"
        "stream_disposition=attached_pic:stream_tags=rotate:stream_side_data=rotation"
    )
    raw = run("ffprobe", ["-v", "error", "-protocol_whitelist", "file", "-show_entries",
                          entries, "-of", "json", "-i", str(path)], "读取媒体属性")
    info = json.loads(raw)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video:
        raise CheckError("没有找到可验收的视频流。")
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    return info.get("format", {}), video, audio


def orientation(video):
    rotation = next((item["rotation"] for item in video.get("side_data_list", [])
                     if "rotation" in item), video.get("tags", {}).get("rotate", 0))
    angle = ratio(rotation)
    sar = ratio(video.get("sample_aspect_ratio"))
    width, height = video.get("width"), video.get("height")
    if angle is None or angle % 90 or not width or not height or not sar or sar < 0:
        return None
    aspect = sar * width / height
    if angle % 180:
        aspect = 1 / aspect
    return "portrait" if aspect < 1 else "landscape" if aspect > 1 else "square"


def measurements(fmt, video, audio):
    first = audio[0] if audio else {}
    rate = ratio(video.get("avg_frame_rate"))
    duration = ratio(fmt.get("duration"))
    return {
        "width": video.get("width") or None, "height": video.get("height") or None,
        "orientation": orientation(video), "video_codec": video.get("codec_name"),
        "pixel_format": video.get("pix_fmt"),
        "duration_s": duration if duration and duration > 0 else None,
        "fps": rate if rate and rate > 0 else None,
        "audio_tracks": len(audio), "audio_codec": first.get("codec_name"),
        "sample_rate": int(first.get("sample_rate") or 0) or None,
        "channels": first.get("channels") or None,
    }


def ffmpeg(path, index, args, stage):
    return run("ffmpeg", ["-nostdin", "-v", "error", "-xerror", "-protocol_whitelist",
                          "file", "-i", str(path), "-map", f"0:{index}", *args], stage)


def scan(path, index):
    # Use decoded frame numbers and presentation times, including on VFR input.
    filters = "setpts=PTS-STARTPTS,blackdetect=d=0:pic_th=0.98:pix_th=0.10"
    for event in ("start", "end"):
        filters += f",metadata=mode=print:key=lavfi.black_{event}:file=-:direct=1"
    log = ffmpeg(path, index, ["-map", "0:a?", "-vf", filters, "-fps_mode", "passthrough",
                               "-progress", "pipe:1", "-f", "null", "-"], "完整解码").decode()
    counts = re.findall(r"^frame=\s*(\d+)$", log, re.M)
    if not counts or "progress=end" not in log or int(counts[-1]) == 0:
        raise CheckError("没有取得完整的解码帧数。")
    count = int(counts[-1])
    spans = []
    start = None
    for line in log.splitlines():
        if line.startswith("frame:"):
            frame = int(line.split(":", 1)[1].split()[0])
        elif line.startswith("lavfi.black_start="):
            start = (frame, line.split("=", 1)[1])
        elif line.startswith("lavfi.black_end=") and start is not None:
            spans.append((*start, frame, line.split("=", 1)[1]))
            start = None
    if start is not None:
        spans.append((*start, count, None))
    return count, spans


def evidence(path, index, count, spans):
    if spans:
        first, _, stop, _ = spans[0]
        samples = [max(first - 1, 0), (first + stop - 1) // 2, min(stop, count - 1)]
    else:
        samples = [0, count // 2, count - 1]
    frames = sorted(set(samples))
    chosen = "+".join(f"eq(n,{n})" for n in frames)
    filters = (f"select='{chosen}',scale=w='max(2,min(480,round(480*dar)))':"
               "h='max(2,min(480,round(480/dar)))',setsar=1,format=rgb24,"
               f"tile={len(frames)}x1:margin=10:padding=10:color=0xDDE3E8")
    image = ffmpeg(path, index, ["-vf", filters, "-frames:v", "1", "-c:v", "png",
                                 "-f", "image2pipe", "pipe:1"], "提取静帧")
    if not image.startswith(b"\x89PNG\r\n\x1a\n"):
        raise CheckError("没有取得 PNG 证据。")
    return frames, image

def display(value, key=""):
    if value is None:
        return "未取得"
    if key == "orientation":
        return ORIENTATIONS[value]
    if isinstance(value, Fraction):
        if key == "fps":
            return f"{value.numerator}/{value.denominator}（{float(value):.6f}）"
        decimal = f"{float(value):.9f}".rstrip("0").rstrip(".")
        return decimal if ratio(decimal) == value else str(value)
    return str(value)


def compare(actual, spec):
    rows, failed, unknown = [], [], []
    for key, title in FIELDS.items():
        value = actual[key]
        shown, target, result = display(value, key), "—", "未约定"
        if key in AUDIO and not actual["audio_tracks"]:
            shown = "无音轨"
        if key in spec:
            target = display(spec[key], key)
            if key in TOLERANCE:
                tol = spec.get(TOLERANCE[key], Fraction(0))
                target += " ± " + display(tol)
            if value is None and not (key in AUDIO and not actual["audio_tracks"]):
                result = "待核实"
                unknown.append(title)
            else:
                ok = abs(value - spec[key]) <= tol if key in TOLERANCE else value == spec[key]
                result = "符合" if ok else "**不符**"
                if not ok:
                    failed.append(title)
        rows.append(f"| {title} | {shown} | {target} | {result} |")

    if failed:
        status, verdict = 1, "规格不符"
    elif not spec or unknown:
        status, verdict = 3, "待补要求或实测值"
    else:
        status, verdict = 0, "已约定的媒体规格符合"
    return status, verdict, rows, failed, unknown


def stream_time(stream):
    if not stream:
        return "无音轨"
    start, duration = (display(ratio(stream.get(k))) for k in ("start_time", "duration"))
    return f"起点 {start} 秒，时长 {duration} 秒"


def report(source_hash, spec_hash, spec, fmt, video, audio, count, spans, frames):
    actual = measurements(fmt, video, audio)
    status, verdict, rows, failed, unknown = compare(actual, spec)
    lines = [f"# 成片交付验收 · {verdict}", ""]
    if failed:
        lines += ["**需处理**　" + "、".join(failed) + "。", ""]
    if unknown:
        lines += ["**未能判定**　" + "、".join(unknown) + "。", ""]
    if not spec:
        notice = (
            "规格文件未约定任何检查项。请补充交付尺寸、方向、时长、帧率或音轨要求，当前仅记录实测。"
            if spec_hash
            else "未提供规格。请补充交付尺寸、方向、时长、帧率或音轨要求，当前仅记录实测。"
        )
        lines += [notice, ""]
    lines += [
        f"主视频完整解码 {count} 帧，音轨 {len(audio)} 条。检测到 {len(spans)} 段近黑候选。",
        "结论限于表内已约定的媒体属性。候选片段需看片判断，听感与平台表现待核。", "",
        "## 静帧定位", "",
    ]
    for start, begin, stop, end in spans[:20]:
        until = f"{end} 秒前" if end is not None else "片尾"
        span_label = f"F{start}" if stop - 1 == start else f"F{start}–F{stop-1}"
        lines.append(f"- **{span_label}**　{begin} 秒至{until}，请确认是否为预期黑场。")
    if len(spans) > 20:
        lines.append("- 仅列最早 20 段。")
    if spans:
        lines += ["", "图取首段候选的前一帧、段内中帧和后一帧。边界取片内最近帧并去重。"]
    else:
        lines += ["图取首帧、中帧和末帧，重复帧号仅取一次。"]
    labels = "　·　".join(f"F{n}" for n in frames)
    lines += [
        f"从左至右为 **{labels}**。帧号与时间从视频首帧的零点起算。", "",
        f"![帧定位图 {labels}](evidence.png)", "",
        "按 FFmpeg blackdetect 逐帧标记，亮度阈值为有效范围的 10%，近黑像素占比至少 98%。"
        "允许单帧触发。暗场、转场或片尾留黑可能触发提示。", "",
        "## 交付规格", "",
        "| 项目 | 实测 | 约定 | 判断 |", "|---|---|---|---|", *rows, "",
        f"- 解封装格式族为 `{fmt.get('format_name', '未知')}`，仅供参考。视频流索引 {video['index']}。"
        "宽高按旋转前像素矩阵，方向计入像素长宽比与正交旋转。",
        f"- 视频{stream_time(video)}。首条音轨{stream_time(audio[0])}。" if audio
        else f"- 视频{stream_time(video)}。未见音轨。",
        f"- ffprobe 的 r_frame_rate 为 `{video.get('r_frame_rate', '未知')}`。"
        "按 avg_frame_rate 的分数对照规格，容差含边界。仅凭平均值无法判定恒定帧率。", "",
        "## 交付前还要看什么", "",
        "- **画面与字幕**　按原尺寸复看标记帧、切点、字幕入场与退场，按实际平台遮挡区检查裁切。",
        "- **声音**　试听人声、尾音与突变。需要卡点时，核对连续画面中的接触区间和声音起音、主峰。"
        "音轨时长差与 AAC 补齐无法单独证明声画偏移。" if audio else
        "- **声音**　当前无音轨。如需有声版本，请核对导出设置并在补轨后试听。",
        "- **交付环境**　未测平台转码与真机播放，未自动比对前版或母带。", "",
        "## 复核记录", "",
        f"- 源视频 SHA-256 在检查前后一致，值为 `{source_hash}`。",
    ]
    if spec_hash:
        lines.append(f"- 规格文件 SHA-256 为 `{spec_hash}`。")
    args = ' --spec "spec.json"' if spec_hash else ""
    lines += [
        f"- 本次退出码为 `{status}`。用下方命令在 Skill 根目录复核，替换输入文件名与新输出目录。", "",
        "```sh", f'python3 scripts/check_video.py "input.mp4"{args} --out "review new"', "```", "",
    ]
    return status, verdict, "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path, help="本地成片")
    parser.add_argument("--spec", type=Path, help="可选的 JSON 规格文件")
    parser.add_argument("--out", type=Path, required=True, help="新建的报告目录")
    args = parser.parse_args()
    source = args.video.expanduser().resolve()
    out = args.out.expanduser()
    if not source.is_file():
        raise CheckError("请提供存在的本地视频文件。")
    if out.exists() or out.is_symlink():
        raise CheckError("输出目录已存在，请指定新目录以保留原件和旧报告。")
    spec, spec_hash = read_spec(args.spec.expanduser() if args.spec else None)
    before = digest(source)
    fmt, video, audio = probe(source)
    count, spans = scan(source, video["index"])
    frames, image = evidence(source, video["index"], count, spans)
    if digest(source) != before:
        raise CheckError("源视频在检查期间发生变化，请用稳定版本重跑。")
    status, verdict, markdown = report(before, spec_hash, spec, fmt, video, audio,
                                       count, spans, frames)
    out.mkdir(parents=True, exist_ok=False)
    with (out / "evidence.png").open("xb") as fp:
        fp.write(image)
    with (out / "report.md").open("x", encoding="utf-8") as fp:
        fp.write(markdown)
    print(f"{verdict}，近黑候选 {len(spans)} 段。详见 report.md 和 evidence.png。")
    return status


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CheckError as exc:
        print(f"检查未完成。{exc}", file=sys.stderr)
        sys.exit(2)
    except (OSError, ValueError, OverflowError, RuntimeError):
        print("检查未完成。请核对输入文件、工具输出、目录权限与可用空间。", file=sys.stderr)
        sys.exit(2)
