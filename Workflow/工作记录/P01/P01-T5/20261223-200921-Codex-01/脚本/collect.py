"""G02 取证工具。默认仅取本机脚本摘要。余额子命令从标准输入接收已授权查询的原始输出。"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

NAMES = ("invoke-claude.ps1", "deepseek-gate.ps1", "deepseek-gate.mjs", "dsh-credit.mjs")


def scripts(folder):
    out = {}
    for name in NAMES:
        data = (folder / name).read_bytes()
        out[name] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    return out


def wallet(raw):
    if not 0 < len(raw) <= 65536:
        raise ValueError
    data = json.loads(raw.decode("utf-8-sig"), parse_float=Decimal)
    if data.get("ok") is not True:
        raise ValueError
    stamp = data["checkedAt"]
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", stamp):
        raise ValueError
    datetime.fromisoformat(stamp)
    selected = [w for w in data["wallets"] if w["currency"] == "CNY"]
    if len(selected) != 1:
        raise ValueError
    entry = selected[0]
    exact = entry["totalExact"]
    if not isinstance(exact, str) or not re.fullmatch(r"-?\d{1,20}(?:\.\d{1,100})?", exact):
        raise ValueError
    allowed = {"currency": "CNY", "totalExact": exact}
    for field in ("total", "recharge", "bonus"):
        value = entry[field]
        if type(value) not in (int, Decimal) or not Decimal(value).is_finite():
            raise ValueError
        allowed[field] = str(value)
    # 不记录用户标识、其他币种、未知字段、凭据、原始 stderr 或未脱敏 stdout。
    return {"ok": True, "checkedAt": stamp, "wallets": [allowed]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("snapshot", "before", "after"))
    parser.add_argument("--call", help="本次内部调用编号，不填账号或密钥")
    parser.add_argument("--run", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    run = args.run.resolve(strict=True)
    if not re.fullmatch(r"\d{8}-\d{6}-[A-Za-z0-9_]+-\d+", run.name) or run.parent.name != "P01-T5":
        parser.error("需要 P01-T5 下的运行目录")
    bundle = {"capturedAt": datetime.now(timezone.utc).isoformat(), "phase": args.kind,
              "scripts": scripts(Path.home()/".codex/skills/team/scripts")}
    if args.kind == "snapshot":
        target = run/"验收"/"外部脚本当前摘要.json"
    else:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", args.call or ""):
            parser.error("调用编号无效")
        raw = sys.stdin.buffer.read(65537)
        bundle.update(call=args.call, source="dsh-credit.mjs --json",
                      stdinSha256=hashlib.sha256(raw).hexdigest(), reading=wallet(raw))
        target = run/"日志"/"钱包"/f"{args.call}-{args.kind}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf8", newline="\n") as out:
        json.dump(bundle, out, indent=2, ensure_ascii=False)
        out.write("\n")
    print("已保存", target.name)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, AttributeError, OSError):
        sys.exit("未能采集。检查读数格式、脚本路径或已有记录，禁止根据失败输出推算金额。")
