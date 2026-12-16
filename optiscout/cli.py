import argparse
import json
import sys

from .backends import Backend
from .common import config, validate_improve_roles
from .improve import improve
from .pipeline import Pipeline
from .plan import plan
from .privacy import redact


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("参数错误，请用 --help 查看命令和可选项。")

    def format_help(self):
        return super().format_help().replace("usage:", "用法").replace("options:", "选项").replace(
            "positional arguments:", "命令和参数").replace("show this help message and exit", "显示帮助并退出")


def parser():
    p = Parser(prog="optiscout", description="只读项目画像、优化建议与公开参考检索")
    def common(target, suppress=False):
        group = target.add_argument_group("通用选项", argument_default=argparse.SUPPRESS if suppress else None)
        for flag, help_text in [("config", "替代本机配置的 JSON 文件"), ("run-dir", "指定运行目录，用于续跑"),
                                ("only", "只处理指定候选编号")]:
            group.add_argument("--" + flag, help=help_text)
        group.add_argument("--max-candidates", type=int, help="最多处理多少条候选")
        group.add_argument("--json", dest="json_output", action="store_true", help="只输出一个 JSON 对象")
        group.add_argument("--verbose-md", action="store_true", help="额外生成中间阶段 Markdown")
        group.add_argument("--offline", action="store_true", help="只用假模型、假数据或本地缓存，不执行基线")
        group.add_argument("--dry-run", action="store_true", help="只预演，不调模型、不联网、不执行基线")
        group.add_argument("--baseline", action="store_true", help="执行明确配置的基线命令")
        group.add_argument("--test", help="测试基线命令")
        group.add_argument("--bench", help="性能基线命令")
        group.add_argument("--timeout", type=float, help="基线超时秒数")
    common(p)
    subs = p.add_subparsers(dest="command", required=True, parser_class=Parser)
    for cmd, desc in {"doctor": "本地检查，不请求模型", "scan": "生成画像和候选", "scout": "查找参考",
                      "report": "生成中文报告", "run": "顺序执行三阶段", "probe": "试查公开接口",
                      "plan": "定方案（第二批）", "improve": "改进（第三批）"}.items():
        sub = subs.add_parser(cmd, help=desc, description=desc)
        common(sub, True)
        if cmd in ("run", "scan", "scout", "report"):
            sub.add_argument("target", metavar="目标目录" if cmd in ("run", "scan") else "运行目录")
        elif cmd in ("plan", "improve"):
            sub.add_argument("target", nargs="?", metavar="运行目录")
        elif cmd == "probe":
            sub.add_argument("provider", choices=("github", "pypi", "npm", "web"))
            sub.add_argument("query", metavar="查询词")
    return p


def doctor(cfg):
    data = {}
    for name, options in cfg["backends"].items():
        ok, info = Backend(name, options).check()
        data[name] = dict(ok=ok, info=redact(info))
    return data


def error_info(exc):
    hint = "核对配置和目录，查看运行日志后重试。"
    if isinstance(exc, FileNotFoundError):
        message = f"找不到文件 {exc.filename or str(exc)}"
        hint = "检查路径和文件名，或移除 --config 使用默认配置。"
    elif isinstance(exc, json.JSONDecodeError):
        message = f"{getattr(exc, 'filename', 'JSON 文件')} 第 {exc.lineno} 行第 {exc.colno} 列格式错误"
        hint = "请检查双引号、括号和逗号。"
    elif isinstance(exc, KeyboardInterrupt):
        message, hint = "运行中断", "使用原运行目录续跑。"
    else:
        message = redact(exc) or "执行失败"
        if "已保留现场" in message:
            hint = "请先人工检查变动，确认后另建运行目录。"
    return dict(type=type(exc).__name__, message=redact(message), hint=hint)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    machine = "--json" in argv
    pipeline = None
    command = next((a for a in argv if a in ("run", "scan", "scout", "report", "probe", "doctor",
                                              "plan", "improve")), None)
    output = dict(ok=True, command=command, run_dir=None, status="done", data={}, error=None)
    preview = "preview/ 仅用于预演查询和提示词预览，如需生成报告请对原运行目录执行 report"
    try:
        args = parser().parse_args(argv)
        command = output["command"] = args.command
        cfg = config(args.config)
        if command == "doctor":
            output["data"] = doctor(cfg)
            if not machine:
                print("仅检查本机文件、签名、配置和本地端口表，未请求模型或验证登录。")
                for name, row in output["data"].items():
                    print(f"{name} [{'通过' if row['ok'] else '不可用'}] {row['info']}")
        elif command in ("plan", "improve"):
            if command == "improve":
                validate_improve_roles(cfg)
            try:
                plan(args.target) if command == "plan" else improve(args.target, None)
            except NotImplementedError as exc:
                output["data"] = dict(implemented=False, message=str(exc))
                if not machine:
                    print(exc)
        else:
            if command == "probe":
                args.target = "."
            pipeline = Pipeline(args, cfg)
            output["run_dir"] = str(pipeline.folder)
            if not machine:
                print("运行目录", redact(pipeline.folder), flush=True)
            pipeline.execute()
            output["data"] = pipeline.result()
            if command == "probe":
                if not machine:
                    hits = pipeline.probe_data["results"]
                    print(f"查询状态 {pipeline.probe_data['query_status']}，共 {len(hits)} 项。")
                    for hit in hits:
                        print(json.dumps(hit, ensure_ascii=False))
            else:
                if pipeline.state.get("preview_of") and command == "scout":
                    output["data"]["message"] = preview
                if not machine:
                    print("预演完成" if args.dry_run else "完成", output["data"]["report_path"] or "")
                    if "message" in output["data"]:
                        print(preview)
    except (Exception, KeyboardInterrupt) as exc:
        output.update(ok=False, status="failed", data=None, error=error_info(exc))
        if not machine:
            print("未完成，" + output["error"]["message"] + "。" + output["error"]["hint"], file=sys.stderr)
    if machine:
        print(json.dumps(output, ensure_ascii=False, allow_nan=False))
    return 0 if output["ok"] else 1
