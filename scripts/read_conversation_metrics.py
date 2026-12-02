"""重算封存的运行指标，或从本地 Journal 的 Turn 及原件读取。"""

from argparse import ArgumentParser
from functools import partial
from pathlib import Path

from personal_agent.application.conversation.model_invocations import read_model_request, read_model_response
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.runtime_metrics import (
    TurnMetricsView, project_session_metrics, project_turn_metrics, read_turn_metrics,
)
from personal_agent.infra.storage.model_invocation_originals import FileModelInvocationOriginals


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot", type=Path, help="Web metrics 接口返回的完整 JSON")
    source.add_argument("--session", type=Path, nargs="+", metavar="SNAPSHOT", help="用同一会话各轮的完整快照复算合计")
    source.add_argument("--trace", type=Path, help="已授权的本地 Turn JSON")
    parser.add_argument("--originals", type=Path, help="该 Turn 的模型请求及响应原件所在根目录")
    parser.add_argument("--step", type=int, help="从 Turn 读取的主步骤序号")
    args = parser.parse_args()

    if args.snapshot or args.session:
        if args.originals or args.step is not None:
            parser.error("封存快照已固定步骤和证据范围")
        snapshots = tuple(TurnMetricsView.model_validate_json(path.read_bytes()).snapshot
                          for path in (args.session or [args.snapshot]))
        if args.session:
            try:
                view = project_session_metrics(snapshots)
            except ValueError as error:
                parser.error(str(error))
        else:
            view = project_turn_metrics(snapshots[0])
    else:
        if args.originals is None or (args.step is not None and args.step < 1):
            parser.error("--trace 需要 --originals，主步骤序号必须大于零")
        trace = InteractionTrace.model_validate_json(args.trace.read_bytes())
        originals = FileModelInvocationOriginals(args.originals)
        view = read_turn_metrics(trace, step_no=args.step, load_model_request=partial(read_model_request, originals),
                                 load_model_response=partial(read_model_response, originals))
    print(view.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
