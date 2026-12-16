"""一次调用前同时预留次数和字符数，断点命中不计费。"""
from .common import number


class BudgetExceeded(RuntimeError):
    """预算不足，流水线应保存断点。"""


class BudgetController:
    def __init__(self, max_calls=None, max_input_chars=None):
        for key, value in (("max_calls", max_calls), ("max_input_chars", max_input_chars)):
            if value is not None:
                number(value, key, integer=True, zero=True)
        self.max_calls = max_calls
        self.max_input_chars = max_input_chars
        self.calls_used = self.input_chars_used = 0

    def reserve(self, message):
        if ((self.max_calls is not None and self.calls_used >= self.max_calls)
                or (self.max_input_chars is not None and self.input_chars_used + len(message) > self.max_input_chars)):
            raise BudgetExceeded("已达到模型预算上限，未查完，已保留进度")
        self.calls_used += 1
        self.input_chars_used += len(message)

    def snapshot(self):
        return vars(self).copy()
