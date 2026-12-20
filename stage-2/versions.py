"""Immutable ordering keys. The original spelling belongs to each wire record."""

from functools import lru_cache
import re


ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUMBER = r"(?:0|[1-9][0-9]{0,8})"
TRIPLE = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"
IDENTIFIERS = r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
PLAIN = re.compile(TRIPLE)
WREN = re.compile(rf"({TRIPLE})(?:-({IDENTIFIERS}))?(?:\+{IDENTIFIERS})?")
HERON = re.compile(rf"(?:({NUMBER})!)?({NUMBER}(?:\.{NUMBER}){{0,4}})"
                   rf"(?:(a|b|rc|\.post|\.dev)({NUMBER}))?")
SUFFIX = (".dev", "a", "b", "rc", None, ".post")
CRANE = re.compile(rf"(?:({NUMBER}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?")
RUNS = re.compile(r"([^0-9]*)([0-9]*)")
SYMBOLS = {"~": 0, ".": 123, "+": 124}

# Every key starts with a number in [0, 10**9). These two tuples bound
# all keys, even versions with pre-releases or a tilde before end of run.
LOW, HIGH = (), (10**9,)


def pieces(value):
    return tuple(map(int, value.split(".")))


def identifier(value):
    if value.isdigit():
        if not re.fullmatch(NUMBER, value):
            raise ValueError
        return 1, int(value)
    return 0, value


def crane_part(value):
    # End of a non-digit run sorts strictly above '~' and below 'A'.
    # findall includes a final empty pair, so e.g. '1~' sorts below '1'.
    pairs = []
    for letters, digits in RUNS.findall(value):
        if len(digits) > 9:
            raise ValueError
        order = tuple(SYMBOLS.get(c, ord(c)) for c in letters) + (1,)
        pairs.append((order, int(digits or "0")))
    return tuple(pairs)


@lru_cache(maxsize=32768)
def code(ecosystem, value):
    if not 1 <= len(value) <= 64:
        raise ValueError
    if ecosystem == "plain" and PLAIN.fullmatch(value):
        return pieces(value)
    if ecosystem == "wren" and (match := WREN.fullmatch(value)):
        pre = match[2]
        ids = () if pre is None else tuple(map(identifier, pre.split(".")))
        return (*pieces(match[1]), pre is None, ids)
    if ecosystem == "heron" and (match := HERON.fullmatch(value)):
        release = pieces(match[2])
        return (int(match[1] or 0), release + (0,) * (5 - len(release)),
                SUFFIX.index(match[3]), int(match[4] or 0))
    if ecosystem == "crane" and (match := CRANE.fullmatch(value)):
        return int(match[1] or 0), crane_part(match[2]), crane_part(match[3] or "0")
    raise ValueError


def package(item):
    return item["ecosystem"], item["package"]
