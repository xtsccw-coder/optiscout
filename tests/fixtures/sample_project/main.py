"""用于离线测试，故意保留低效实现。"""
import sys
import time

_cache = {}


def cached_square(n):
    if n in _cache:
        _cache[n] = _cache.pop(n)
    elif len(_cache) >= 32:
        _cache.pop(next(iter(_cache)))
    _cache[n] = n * n
    return _cache[n]


def unique(values):
    result = []
    for value in values:
        if value not in result:
            result.append(value)
    return result


def retry(fn):
    for attempt in range(3):
        try:
            return fn()
        except TimeoutError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


if __name__ == "__main__":
    nums = [int(s) for s in sys.argv[1:] if s.isdecimal()]
    print([cached_square(n) for n in unique(nums)])
