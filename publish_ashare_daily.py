r"""Developer CLI: build tiny daily A-share incremental patches (.qlpatch + latest.json).

Run daily after 16:30 CST (manually, via Windows Task Scheduler, or GitHub Actions):
    .\.venv\Scripts\python.exe -B publish_ashare_daily.py --out dist\feed

Uses your local Windows Credential Manager or HITHINK_FINANCE_API_KEY to fetch
HiThink's latest A-share daily dump, extracts only the newly added trading day(s),
and writes ~150 KB compressed patches + latest.json for zero-key beginner clients.
Never writes any API key or signed URL into the output folder.
"""
import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from replay import bulk, daily_patch, hithink
from replay.workspace import ROOT


def _print_progress(stage: str, done: int, total: int):
    if total:
        print(f"\r[{stage}] {done}/{total}", end="", flush=True)
        if done >= total:
            print()
    else:
        print(f"[{stage}]", flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Quant Lab 开发者 A 股每日增量发布工具")
    parser.add_argument("--out", default="dist/feed", help="静态分发目录输出路径（默认 dist/feed）")
    parser.add_argument("--workspace", default=str(ROOT), help="工作区目录（默认 workspace）")
    parser.add_argument("--baseline", default="", help="首次发布时指定的基线 .qlpack（默认使用当前本地包）")
    parser.add_argument("--baseline-date", default="", help="云端无基线包时指定起始日期（如 2026-12-15）")
    parser.add_argument("--flat", action="store_true", help="扁平输出到同一目录（适配 GitHub Releases 下载地址）")
    parser.add_argument("--from-pack", default="", help="直接从已有新 .qlpack 提取增量（不联网请求同花顺）")
    parser.add_argument("--sync-local", action="store_true", help="发布完成后顺便把本机工作区也增量更新到最新")
    args = parser.parse_args(argv)

    root = Path(args.workspace)
    out_dir = Path(args.out)
    baseline = Path(args.baseline) if args.baseline else (root / bulk.PACK)
    if not (out_dir / "latest.json").is_file() and not baseline.is_file() and not args.baseline_date:
        print("错误：首次发布需要本地已有基线包，或通过 --baseline / --baseline-date 指定起点。", file=sys.stderr)
        return 1

    with TemporaryDirectory(prefix="ql-publish-") as tmp:
        if args.from_pack:
            new_pack = Path(args.from_pack)
            if not new_pack.is_file():
                print(f"错误：找不到新日线包 {new_pack}", file=sys.stderr)
                return 1
            doc = daily_patch.publish_feed(
                out_dir,
                new_pack,
                baseline_pack=baseline if baseline.is_file() else None,
                baseline_date=args.baseline_date,
                flat=args.flat,
                progress=_print_progress,
            )
        else:
            key, source_label, _ = hithink.credentials()
            if not key:
                print("错误：未找到同花顺 API Key。请先在 Quant Lab 按 H 保存密钥，或设置 HITHINK_FINANCE_API_KEY。",
                      file=sys.stderr)
                return 1
            print(f"已读取同花顺凭据（来源：{source_label}）")
            parquet = Path(tmp) / "daily.parquet"
            hithink._download(parquet, key, _print_progress, None, retries=3, retry_network=True)
            _print_progress("核对巨潮 A 股名录", 0, 0)
            directory, dir_date = hithink._directory(root)
            doc = daily_patch.publish_from_parquet(
                out_dir,
                parquet,
                directory,
                dir_date,
                baseline_pack=baseline if baseline.is_file() else None,
                baseline_date=args.baseline_date,
                flat=args.flat,
                progress=_print_progress,
            )
        if doc.get("status") == "up_to_date":
            print(f"分发目录已是最新（截至 {doc['latest']}），无需生成新补丁。")
        else:
            last = doc["patches"][-1]
            print(f"发布成功！最新交易日：{doc['latest']}")
            print(f"  增量文件：{out_dir / last['file']}（{last['size'] / 1024:.1f} KB，{last['row_count']:,} 条日线）")
            print(f"  分发清单：{out_dir / 'latest.json'}")
            print("  提示：将整个分发目录上传到 OSS / COS / R2 / GitHub Releases 即可供初学者客户端自动更新。")

        if args.sync_local:
            changed, msg = daily_patch.sync_from_feed(root, str(out_dir), progress=_print_progress)
            print("本机同步：" + msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
