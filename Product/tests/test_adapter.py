"""离线单测：接入契约 Endpoint/Fault 与 Work/Answer 定义。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from adapter import Endpoint, Fault
from worker import Answer, Work


def make_work():
    return Work("t1", "task", "c1", "actor", "model", "adapter", "s1", 1,
                (), None, None, 1, (), ())


class DirectionTests(unittest.TestCase):
    def ep(self, **kw):
        base = dict(kind="API", version="1.0", driver="push", level="L1", simulated=True)
        base.update(kw)
        return Endpoint(**base)

    def test_push_kinds_reject_pull(self):
        for kind in ("CLI", "API", "custom"):
            with self.subTest(kind=kind):
                self.assertEqual(self.ep(kind=kind, driver="push").driver, "push")
                with self.assertRaises(ValueError):
                    self.ep(kind=kind, driver="pull")

    def test_mcp_is_pull_only(self):
        self.assertEqual(self.ep(kind="MCP", driver="pull").driver, "pull")
        with self.assertRaises(ValueError):
            self.ep(kind="MCP", driver="push")

    def test_invalid_fields(self):
        for kw in (dict(kind="HTTP"), dict(level="L3"), dict(simulated=1),
                   dict(simulated="yes"), dict(version=""), dict(version="a" * 65),
                   dict(version="bad/ver"), dict(version="has space")):
            with self.subTest(**kw):
                with self.assertRaises(ValueError):
                    self.ep(**kw)


class LevelTests(unittest.TestCase):
    def test_l0_only_probe(self):
        for kind, driver in (("API", "push"), ("MCP", "pull")):
            with self.subTest(kind=kind):
                e = Endpoint(kind, "1.0", driver, "L0", False)
                d = e.describe()
                self.assertEqual(d["operations"], ["probe"])
                self.assertEqual(set(d["unsupported"]),
                                 {"start", "take", "wait", "cancel", "query", "return", "settle"})

    def test_l0_work_operations_refused(self):
        push = Endpoint("API", "1.0", "push", "L0", False)
        with self.assertRaises(Fault) as cm:
            push.start(make_work())
        self.assertEqual(str(cm.exception), "当前接入不支持该操作")
        pull = Endpoint("MCP", "1.0", "pull", "L0", False)
        with self.assertRaises(Fault) as cm:
            pull.take(make_work())
        self.assertEqual(str(cm.exception), "当前接入不支持该操作")

    def test_l1_operations_by_direction(self):
        push = Endpoint("API", "1.0", "push", "L1", False).describe()
        self.assertEqual(push["operations"], ["probe", "start", "return", "settle"])
        self.assertEqual(set(push["unsupported"]), {"take", "wait", "cancel", "query"})
        pull = Endpoint("MCP", "1.0", "pull", "L1", False).describe()
        self.assertEqual(pull["operations"], ["probe", "take", "return", "settle"])
        self.assertEqual(set(pull["unsupported"]), {"start", "wait", "cancel", "query"})
        self.assertTrue(Endpoint("API", "1.0", "push", "L1", True).simulated)

    def test_l2_requires_real_wake_evidence(self):
        e = Endpoint("API", "1.0", "push", "L2", False, wake_verified=True)
        self.assertEqual(e.level, "L2")
        self.assertTrue(e.wake_verified)
        for kw in (dict(), dict(wake_verified=False), dict(wake_verified=1),
                   dict(wake_verified="true")):
            with self.subTest(kw=kw):
                with self.assertRaises(ValueError):
                    Endpoint("API", "1.0", "push", "L2", False, **kw)
        with self.assertRaises(ValueError):
            Endpoint("API", "1.0", "push", "L2", True, wake_verified=True)


class FaultTests(unittest.TestCase):
    MESSAGES = {
        "credential": "凭据缺失或失效，请在宿主重新授权",
        "timeout": "等待超时，请核查原调用",
        "exit": "宿主已退出，请核查原调用",
        "silent": "模型无回应，请核查原调用",
        "unsupported": "当前接入不支持该操作",
    }

    def test_fixed_messages(self):
        for code, msg in self.MESSAGES.items():
            with self.subTest(code=code):
                self.assertEqual(str(Fault(code)), msg)
        for code in ("invalid", "unknown", "", None, "anything"):
            with self.subTest(code=code):
                self.assertEqual(str(Fault(code)), "适配器异常，请核查原调用")

    def test_start_maps_provider_errors_without_leaking(self):
        secret = "sk-secret-token-123"
        cases = [
            (PermissionError(secret), self.MESSAGES["credential"]),
            (TimeoutError(secret), self.MESSAGES["timeout"]),
            (BrokenPipeError(secret), self.MESSAGES["exit"]),
            (ChildProcessError(secret), self.MESSAGES["exit"]),
            (ProcessLookupError(secret), self.MESSAGES["exit"]),
            (RuntimeError(secret), "适配器异常，请核查原调用"),
            (ValueError(secret), "适配器异常，请核查原调用"),
        ]
        for original, expected in cases:
            def provider(work, original=original):
                raise original
            with self.subTest(exc=type(original).__name__):
                e = Endpoint("API", "1.0", "push", "L1", False, provider=provider)
                with self.assertRaises(Fault) as cm:
                    e.start(make_work())
                fault = cm.exception
                self.assertEqual(str(fault), expected)
                self.assertNotIn(secret, str(fault))
                self.assertNotIn(secret, repr(fault))
                self.assertIsNone(fault.__cause__)
                self.assertTrue(fault.__suppress_context__)

    def test_system_exit_mapped_to_exit(self):
        def provider(work):
            raise SystemExit("secret-42")
        e = Endpoint("API", "1.0", "push", "L1", False, provider=provider)
        with self.assertRaises(Fault) as cm:
            e.start(make_work())
        self.assertEqual(str(cm.exception), self.MESSAGES["exit"])
        self.assertNotIn("secret-42", str(cm.exception))
        self.assertIsNone(cm.exception.__cause__)

    def test_provider_not_retried(self):
        calls = []

        def failing(work):
            calls.append(work)
            raise TimeoutError("secret")
        e = Endpoint("API", "1.0", "push", "L2", False,
                     provider=failing, wake_verified=True)
        with self.assertRaises(Fault):
            e.start(make_work())
        self.assertEqual(len(calls), 1)

        ok_calls = []

        def ok(work):
            ok_calls.append(work)
            return Answer("done", 1, {"tokens": 2})
        ok_ep = Endpoint("API", "1.0", "push", "L1", False, provider=ok)
        ans = ok_ep.start(make_work())
        self.assertEqual(len(ok_calls), 1)
        self.assertEqual(ans.output, "done")


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.ep = Endpoint("API", "1.0", "push", "L1", False)

    def test_silent_answers(self):
        for answer in (None, Answer("", None, {})):
            with self.subTest(answer=answer):
                with self.assertRaises(Fault) as cm:
                    self.ep.validate(answer)
                self.assertEqual(str(cm.exception), FaultTests.MESSAGES["silent"])

    def test_invalid_answers(self):
        bad = [
            "text",
            {"output": "x"},
            Answer("   ", None, {}),
            Answer("a" * 4001, None, {}),
            Answer("ok", None, []),
            Answer("ok", None, None),
            Answer("ok", -1, {}),
            Answer("ok", True, {}),
            Answer("ok", 1.5, {}),
            Answer("ok", "3", {}),
        ]
        for answer in bad:
            with self.subTest(answer=answer):
                with self.assertRaises(Fault) as cm:
                    self.ep.validate(answer)
                self.assertEqual(str(cm.exception), "适配器异常，请核查原调用")

    def test_valid_answers_pass_through(self):
        for answer in (Answer("ok", None, {}), Answer("ok", 0, {"tokens": 1}),
                       Answer("a" * 4000, 7, {"tokens": 1})):
            with self.subTest(actual=answer.actual):
                self.assertIs(self.ep.validate(answer), answer)


class StartTakeTests(unittest.TestCase):
    def test_start_requires_push_callable_and_work(self):
        no_provider = Endpoint("API", "1.0", "push", "L1", False, provider="nope")
        with self.assertRaises(Fault) as cm:
            no_provider.start(make_work())
        self.assertEqual(str(cm.exception), FaultTests.MESSAGES["exit"])

        ok = Endpoint("API", "1.0", "push", "L1", False,
                      provider=lambda w: Answer("ok", 1, {}))
        with self.assertRaises(Fault) as cm:
            ok.start(object())
        self.assertEqual(str(cm.exception), FaultTests.MESSAGES["unsupported"])

        pull = Endpoint("MCP", "1.0", "pull", "L1", False)
        with self.assertRaises(Fault) as cm:
            pull.start(make_work())
        self.assertEqual(str(cm.exception), FaultTests.MESSAGES["unsupported"])
        with self.assertRaises(Fault) as cm:
            ok.take(make_work())
        self.assertEqual(str(cm.exception), FaultTests.MESSAGES["unsupported"])

    def test_take_returns_work_for_pull(self):
        work = make_work()
        pull = Endpoint("MCP", "1.0", "pull", "L1", False)
        self.assertIs(pull.take(work), work)
        with self.assertRaises(Fault) as cm:
            pull.take("not-work")
        self.assertEqual(str(cm.exception), FaultTests.MESSAGES["unsupported"])


if __name__ == "__main__":
    unittest.main()
