#!/usr/bin/env python3
"""在全新输出目录生成两段原创测试片，并从仓库根目录走实际命令行入口完成验收与断言检查。"""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


REPO_ROOT = Path(__file__).resolve().parent.parent
CHECK = Path("scripts/check_video.py")
SKILL_SPEC = Path("references/example.json")
LOCAL_SPEC = Path("examples/example-spec.json")
DEFAULT_OUT = "examples/_reproduce-out"


def make_clip(path, portrait):
    width, height, rate, seconds, frames = (
        (360, 640, "30000/1001", "2.002", 60) if portrait else (640, 360, "24", "2", 48)
    )
    # 原创测试图由刻度、中心标记和横移的橙色方块组成。
    bar = height // 2
    mid = width // 2
    base = f"color=c=0x102638:s={width}x{height}:r={rate}:d={seconds}"
    shapes = [
        (32, 32, 52, 8, "0x54DACB"),
        (92, 32, 8, 8, "0xF7A65B"),
        (width - 60, 32, 28, 8, "0xE5F1F0"),
        (32, bar - 2, width - 64, 4, "0x517684"),
        (mid - 34, bar - 34, 68, 68, "0x54DACB"),
        (mid - 30, bar - 30, 60, 60, "0x102638"),
        (32, height - 44, width - 64, 12, "0x224457"),
    ]
    for i in range(-4, 5):
        length = 14 if i % 2 == 0 else 8
        shapes.append((mid - 2 + i * ((width - 80) // 8), bar + 54, 4, length, "0x8FAEBD"))
    for x, y, w, h, color in shapes:
        base += f",drawbox=x={x}:y={y}:w={w}:h={h}:color={color}:t=fill"
    for i in range(12):
        size = (width - 64) // 12
        base += (
            f",drawbox=x={32 + i * size}:y={height - 44}:w={size - 2}:h=12:"
            f"color=0x54DACB:t=fill:enable='gte(n,{i * frames // 12})'"
        )
    graph = (
        f"{base}[background];color=c=0xFF803E:s=40x40:r={rate}:d={seconds}[mark];"
        f"[background][mark]overlay=x='12+(W-64)*(n-1)/{frames}':y={bar - 20}:shortest=1"
    )
    if not portrait:
        graph += ",drawbox=w=iw:h=ih:color=black:t=fill:enable='between(n,18,29)'"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-n", "-f", "lavfi", "-i", graph]
    if portrait:
        # 18 ms 非音乐性低电平噪声脉冲，起点位于 1.001 秒，其余静默，总计 96 096 采样/声道。
        pulse = (
            "anoisesrc=r=48000:a=0.16:d=0.018:seed=17,"
            "afade=t=out:st=0.002:d=0.016,adelay=1001:all=1,"
            "apad=whole_len=96096,atrim=end_sample=96096,pan=stereo|c0=c0|c1=c0"
        )
        cmd += ["-f", "lavfi", "-i", pulse, "-c:a", "aac", "-b:a", "128k"]
    cmd += [
        "-map_metadata", "-1", "-map_chapters", "-1", "-c:v", "libx264",
        "-threads:v", "1", "-crf", "16", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(path),
    ]
    subprocess.run(cmd, cwd=REPO_ROOT, check=True)


def snapshot(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def check(source, out, code, spec=SKILL_SPEC):
    before = snapshot(REPO_ROOT / source)
    args = [sys.executable, "-B", str(CHECK), str(source), "--out", str(out)]
    if spec:
        args += ["--spec", str(spec)]
    proc = subprocess.run(args, cwd=REPO_ROOT, capture_output=True, text=True)
    assert proc.returncode == code, (proc.returncode, proc.stdout, proc.stderr)
    assert snapshot(REPO_ROOT / source) == before, "输入视频发生变更"
    assert str(REPO_ROOT) not in proc.stdout and str(REPO_ROOT) not in proc.stderr, "控制台泄露本机绝对路径"
    if code == 2:
        return
    report = (REPO_ROOT / out / "report.md").read_text(encoding="utf-8")
    assert before[0] in report and str(REPO_ROOT) not in report
    assert (REPO_ROOT / out / "evidence.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert "(evidence.png)" in report and f"退出码为 `{code}`" in report
    assert "python3 scripts/check_video.py" in report and "blackdetect" in report
    if spec:
        assert snapshot(REPO_ROOT / spec)[0] in report
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder",
        nargs="?",
        default=DEFAULT_OUT,
        help=f"仓库内尚未存在的相对输出目录（默认：{DEFAULT_OUT}）",
    )
    opts = parser.parse_args()
    root = Path(opts.folder)
    if root.is_absolute() or ".." in root.parts or root in (Path(""), Path(".")):
        parser.error("请填写仓库内的相对输出目录路径（不可包含 .. 或绝对路径）。")

    assert (REPO_ROOT / CHECK).is_file(), "缺少 scripts/check_video.py"
    assert (REPO_ROOT / LOCAL_SPEC).is_file(), "缺少 examples/example-spec.json"
    assert json.loads((REPO_ROOT / LOCAL_SPEC).read_text(encoding="utf-8")) == json.loads(
        (REPO_ROOT / SKILL_SPEC).read_text(encoding="utf-8")
    ), "examples/example-spec.json 与 references/example.json 不一致"

    target = REPO_ROOT / root
    if target.exists() or target.is_symlink():
        parser.error(f"输出目录已存在：{root}。请清理后重试或传入新的相对目录名。")
    target.mkdir(parents=True, exist_ok=False)

    good, bad = root / "vertical sample.mp4", root / "horizontal gap.mp4"
    make_clip(good, True)
    make_clip(bad, False)

    positive = check(good, root / "符合规格", 0, LOCAL_SPEC)
    negative = check(bad, root / "规格不符", 1, LOCAL_SPEC)
    assert "30000/1001" in positive and "解码 60 帧" in positive
    assert "0 段近黑" in positive and "不符" not in positive
    assert "解码 48 帧" in negative and "F18–F29" in negative
    assert "0.75 秒至1.25 秒" in negative
    assert "F17　·　F23　·　F30" in negative
    assert "24/1" in negative and "无音轨" in negative and "横屏" in negative
    print("通过。竖屏样例退出 0，横屏样例退出 1，命中 F18–F29。源片摘要与修改时间不变。")

    with tempfile.TemporaryDirectory(dir=target) as folder:
        tmp = Path(folder).relative_to(REPO_ROOT)

        # 1. 无规格与空规格均必须退出 3，绝不判为通过
        unknown = check(good, tmp / "无规格", 3, None)
        assert "未提供规格" in unknown and "规格符合" not in unknown
        empty_spec = tmp / "empty spec.json"
        (REPO_ROOT / empty_spec).write_text("{}", encoding="utf-8")
        empty_report = check(good, tmp / "空规格 输出", 3, empty_spec)
        assert "未约定任何检查项" in empty_report and "规格符合" not in empty_report

        # 2. 带空格相对路径（视频、规格文件、输出目录全部含空格）
        spaced_dir = tmp / "spec with space"
        (REPO_ROOT / spaced_dir).mkdir()
        spaced_spec = spaced_dir / "delivery spec.json"
        shutil.copyfile(REPO_ROOT / LOCAL_SPEC, REPO_ROOT / spaced_spec)
        spaced_report = check(good, tmp / "out with space/review pass", 0, spaced_spec)
        assert "已约定的媒体规格符合" in spaced_report

        # 3. 有理数帧率容差分界：30 与 30000/1001 相差约 0.02997 fps
        rate = tmp / "fps.json"
        for tolerance, expected in [(0.029, 1), (0.030, 0)]:
            (REPO_ROOT / rate).write_text(
                json.dumps({"fps": 30, "fps_tolerance": tolerance}), encoding="utf-8"
            )
            check(good, tmp / str(expected), expected, rate)

        # 4. 非法规格、不存在规格、已有输出目录均退出 2 且不覆盖旧报告
        (REPO_ROOT / rate).write_text('{"fps":"0/0"}', encoding="utf-8")
        check(good, tmp / "无效", 2, rate)
        check(good, tmp / "缺失规格", 2, tmp / "not exists.json")
        check(good, root / "符合规格", 2, LOCAL_SPEC)
        assert (REPO_ROOT / root / "符合规格/report.md").read_text(encoding="utf-8") == positive
    print("通过。无规格/空规格退出 3、含空格相对路径、容差分界、错误规格与拒绝覆盖旧报告均符合预期。")


if __name__ == "__main__":
    main()
