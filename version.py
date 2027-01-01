"""앱 버전과 새 버전 확인. 릴리즈할 때 VERSION을 올리고 같은 번호의 태그를 만든다."""
import re

VERSION = "1.0.1"
REPO = "ssoslo/FGO-BondCE-calc"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"


def parse(tag):
    """'v1.2.3' -> (1, 2, 3). 버전 형식이 아니면 None."""
    match = re.fullmatch(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", str(tag))
    return tuple(int(n) for n in match.groups()) if match else None


def newer(tag, current=VERSION):
    """tag가 현재 버전보다 새것인지."""
    found = parse(tag)
    return found is not None and found > parse(current)


def release_url(tag):
    """응답에 담긴 주소를 믿지 않고, 검증된 버전 번호로 직접 만든다."""
    return f"https://github.com/{REPO}/releases/tag/v{'.'.join(map(str, parse(tag)))}"
