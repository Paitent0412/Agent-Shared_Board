"""接入契约。适配器只处理单笔 Work，不持有 Board 或项目凭据。"""
from dataclasses import dataclass
import re

from worker import Work, Answer


class Fault(Exception):
    """只携带固定提示，不保存供应商原始异常或输出。"""
    def __init__(self, code):
        self.code = code
        super().__init__({
            "credential":"凭据缺失或失效，请在宿主重新授权",
            "timeout":"等待超时，请核查原调用",
            "exit":"宿主已退出，请核查原调用",
            "silent":"模型无回应，请核查原调用",
            "unsupported":"当前接入不支持该操作",
            "cancelled":"本次进程已取消，请核查原调用",
            "interactive":"程序只支持交互，请更换非交互预设",
            "format":"回执格式异常或内容不完整，请核查原调用",
            "limited":"服务限流，请等待并核查原调用",
            "redirect":"拒绝转发至另一目的地，请核查原调用",
            "interrupted":"响应流中断，未采用片段，请核查原调用",
        }.get(code, "适配器异常，请核查原调用"))


@dataclass(frozen=True)
class Endpoint:
    kind: str
    version: str
    driver: str
    level: str
    simulated: bool
    provider: object = None
    wake_verified: bool = False

    def __post_init__(self):
        if (self.kind not in ("CLI","API","MCP","custom")
                or self.driver != ("pull" if self.kind=="MCP" else "push")
                or self.level not in ("L0","L1","L2")
                or type(self.simulated) is not bool
                or not re.fullmatch(r"[\w.-]{1,64}", self.version)
                or (self.level=="L2" and (self.simulated or self.wake_verified is not True))):
            raise ValueError("接入方向或能力证据无效")

    def describe(self):
        operations = ["probe"]
        if self.level != "L0":
            operations.extend(["start" if self.driver=="push" else "take","return","settle"])
            if callable(getattr(self.provider,"cancel",None)):
                operations.append("cancel")
        return dict(kind=self.kind,version=self.version,driver=self.driver,level=self.level,
                    simulated=self.simulated,operations=operations,
                    unsupported=[op for op in ("start","take","wait","cancel","query","return","settle")
                                 if op not in operations])

    def validate(self, answer):
        if answer is None or (isinstance(answer, Answer) and not answer.output):
            raise Fault("silent")
        if (not isinstance(answer,Answer) or not isinstance(answer.output,str)
                or not answer.output.strip() or len(answer.output)>4000
                or not isinstance(answer.usage,dict)
                or (answer.actual is not None and (type(answer.actual) is not int or answer.actual<0))):
            raise Fault("invalid")
        return answer

    def start(self, work):
        if self.driver!="push" or self.level=="L0" or not isinstance(work, Work):
            raise Fault("unsupported")
        if not callable(self.provider):
            raise Fault("exit")
        try:
            answer = self.provider(work)
        except Fault:
            raise
        except PermissionError:
            raise Fault("credential") from None
        except TimeoutError:
            raise Fault("timeout") from None
        except (BrokenPipeError, ChildProcessError, ProcessLookupError, SystemExit):
            raise Fault("exit") from None
        except Exception:
            raise Fault("unknown") from None
        return self.validate(answer)

    def take(self, work):
        if self.driver!="pull" or self.level=="L0" or not isinstance(work, Work):
            raise Fault("unsupported")
        return work
