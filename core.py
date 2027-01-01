#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
페그오 인연 보너스 계산기 (MuMu 전용 프로토타입)

- MuMu 창을 캡처해 파티 확인 화면의 6개 칸을 잘라 보여준다.
- 서번트는 NarrowFigure 템플릿, 예장은 전체 일러스트와 비교해 자동 인식한다.
- 풀돌(반짝이 표시)과 프렌드(+SUPPORT 표시)를 자동 감지하되 직접 고칠 수 있다.
- '서번트 순위' 탭은 지금 파티 예장들로 전체 서번트가 받는 효과를
  많은 순으로 보여준다.
"""
import ctypes
import hashlib
import io
import json
import os
import sys
if sys.platform == "win32":
    import ctypes.wintypes  # RECT 등 윈도우 타입 (없으면 캡처가 죽는다)
import threading
import time

try:
    from PIL import Image
except ImportError:
    raise SystemExit("Pillow가 필요합니다. run.bat으로 실행하거나: pip install pillow mss")

if getattr(sys, "frozen", False):
    # exe로 묶인 경우: 데이터는 exe 안(_MEIPASS)에 있다
    BASE = os.path.dirname(os.path.abspath(sys.executable))
    DATA = os.path.join(getattr(sys, "_MEIPASS", BASE), "data")
    SAMPLE = os.path.join(getattr(sys, "_MEIPASS", BASE), "sample_party.png")
    # 받아둔 그림과 갱신 데이터는 exe 옆에 폴더를 만들지 않고 앱 데이터 폴더에 둔다
    TEMPLATES = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                             "FGO-Bond-Bonus")
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
    DATA = os.path.join(BASE, "data")
    SAMPLE = os.path.join(BASE, "sample_party.png")
    TEMPLATES = os.path.join(BASE, "templates")

CLASS_KO = {
    "saber": "세이버", "archer": "아처", "lancer": "랜서", "rider": "라이더",
    "caster": "캐스터", "assassin": "어새신", "berserker": "버서커",
    "ruler": "룰러", "avenger": "어벤저", "alterEgo": "얼터에고",
    "moonCancer": "문캔서", "foreigner": "포리너", "pretender": "프리텐더",
    "shielder": "실더",
}


def class_ko(class_name):
    """클래스 한글 이름. 비스트 계열(beastEresh 등)은 하나로 묶는다."""
    if class_name.startswith("beast"):
        return "비스트"
    return CLASS_KO.get(class_name, class_name)


# 도감 번호는 있지만 편성할 수 없는 적 전용 항목 (Atlas type: enemyCollectionDetail)
NON_PLAYABLE = {83, 149, 151, 152, 168, 240, 333, 411, 412, 436}

# 파티 확인 화면에서 각 칸의 위치 (게임 화면 비율 기준, 샘플 스크린샷으로 보정)
SLOT_X0 = 0.028
SLOT_STEP = 0.1561
SLOT_GAP = 0.0109            # 전열(1~3)과 후열(4~6) 사이는 간격이 더 넓다
SLOT_W = 0.148
PORTRAIT_Y = (0.13, 0.605)   # 서번트 카드
CE_Y = (0.605, 0.740)        # 예장 그림


def slot_x(i):
    """i번째(0~5) 칸의 왼쪽 위치 (화면 폭 비율)."""
    return SLOT_X0 + i * SLOT_STEP + (SLOT_GAP if i >= 3 else 0)


def load_json(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return json.load(f)


def atomic_write(path, data):
    """쓰다가 꺼져도 깨진 파일이 남지 않게 임시 파일에 쓴 뒤 바꿔치기한다."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


try:
    with open(os.path.join(TEMPLATES, "servants_updated.json"), encoding="utf-8") as f:
        SERVANTS = json.load(f)
except (OSError, ValueError):  # 아직 없거나 깨졌으면 내장 데이터를 쓴다
    SERVANTS = load_json("servants.json")
SERVANTS = [s for s in SERVANTS if s["collectionNo"] not in NON_PLAYABLE]
BOND_CES = load_json("bond_ces.json")
CE_BY_NAME = {c["name"]: c for c in BOND_CES}
try:
    _fixups = load_json("trait_fixups.json")
except Exception:
    _fixups = {}
# Atlas basic 데이터의 traits에는 traitAdd로 붙는 특성이 빠져 있다.
# 예: 짐승과(havingAnimalsCharacteristics)는 옛 서번트에게 traitAdd로만
# 붙어 있어서, basic만 보면 빛의 코얀스카야 등이 NFF 대상에서 빠진다.
# trait_fixups.json의 always를 로드 시점에 합쳐서, 매일 갱신으로 만든
# servants_updated.json이 옛 데이터여도 계산이 맞게 한다.
TRAIT_ALWAYS = _fixups.get("always", {})
for _sv in SERVANTS:
    for _t in TRAIT_ALWAYS.get(str(_sv.get("collectionNo")), []):
        if _t not in _sv["traits"]:
            _sv["traits"].append(_t)
SERVANT_BY_NAME = {s["name"]: s for s in SERVANTS}
# 재림/영의 단계에 따라 붙었다 떨어지는 특성 (일부 형태에서만 적용)
TRAIT_VARIANTS = _fixups.get("sometimes")
if TRAIT_VARIANTS is None:
    try:
        TRAIT_VARIANTS = load_json("trait_variants.json")
    except Exception:
        TRAIT_VARIANTS = {}


# ---------------------------------------------------------------- 계산 로직
def ce_applies(ce, servant, owner_is_self=False):
    """(적용 가능 여부, 재림/영의에 따라 갈리는지) 반환.

    적용 가능은 일부 형태에서라도 조건을 만족하면 True다. 그 경우
    uncertain이 True가 되어 노란색 OR 표시 대상이 된다. 기본 형태에는
    없지만 특정 재림/영의에서만 붙는 특성(예: 스카사하 버니 영의의
    짐승과)도 여기서 잡힌다.
    """
    cond = ce.get("condition", {"type": "all"})
    t = cond["type"]
    if t == "all":
        return True, False
    if t == "self":
        # 영령초상: 다리우스 3세처럼 장착한 본인에게만 적용되는 예장
        return bool(owner_is_self), False
    if t == "class":
        cond_traits = {"class" + cond["className"].capitalize()}
    elif t in ("traitsAll", "traitsAny"):
        cond_traits = set(cond["traits"])
    else:
        return False, False
    traits = set(servant["traits"])
    sometimes = set(TRAIT_VARIANTS.get(str(servant.get("collectionNo")), []))
    if t == "traitsAny":
        possible = bool(cond_traits & (traits | sometimes))
        certain = bool((cond_traits & traits) - sometimes)
    else:
        possible = cond_traits <= (traits | sometimes)
        certain = cond_traits <= traits and not (cond_traits & sometimes)
    return possible, bool(possible and not certain)


def ce_value(ce, mlb, owner_is_friend):
    """(퍼센트, 고정값) 반환. 프렌드 장착 시 값이 달라지는 예장(티타임) 처리."""
    if ce["kind"] == "none":
        return 0.0, 0
    if ce["kind"] == "flat":
        return 0.0, ce["flat"]
    if owner_is_friend and "friendMlb" in ce:
        return (ce["friendMlb"] if mlb else ce["friendNormal"]), 0
    return (ce["mlb"] if mlb else ce["normal"]), 0


def party_bonuses(party):
    """
    party: [{servant, ce, mlb, friend}, ...] 6칸
    반환: 칸별 dict 목록 {percent, flat, breakdown[(예장명, %, 적용여부)], position}
    percent는 예장 합계, position은 전열/프렌드 전열 보정(%)으로 곱연산 대상.
    """
    friend_in_front = any(p["friend"] for p in party[:3])
    # 인연 15 패시브 '몽화의 인도': 인연15 서번트 1기당 다른 아군 인연 +25%
    # (본인과 프렌드 서포트로는 효과 없음)
    bond15_count = sum(1 for p in party if p.get("bond15") and not p["friend"])
    # 관위 서번트는 보상 예장 슬롯에 인연 예장을 추가로 장착할 수 있다
    owners = []
    for idx, p in enumerate(party):
        owners.append(dict(p, owner_index=idx))
        grand_ce = p.get("grand_ce")
        if grand_ce and grand_ce["ce"]["kind"] != "none":
            owners.append({"ce": grand_ce["ce"], "mlb": grand_ce["mlb"],
                           "friend": p["friend"], "grand": True,
                           "owner_index": idx})
    results = []
    for i, slot in enumerate(party):
        percent, flat, breakdown = 0.0, 0, []
        percent_min, flat_min = 0.0, 0
        for owner in owners:
            ce = owner["ce"]
            if ce["kind"] == "none" or slot["servant"] is None:
                continue
            applies, uncertain = ce_applies(
                ce, slot["servant"],
                owner_is_self=(owner.get("owner_index") == i))
            pct, fl = ce_value(ce, owner["mlb"], owner["friend"])
            if applies:
                percent += pct
                flat += fl
                if not uncertain:
                    percent_min += pct
                    flat_min += fl
            label = ce["name"] + (" (관위 보상)" if owner.get("grand") else "")
            breakdown.append((label, pct, fl, applies, owner["friend"],
                              owner["mlb"], uncertain))
        if bond15_count and not slot.get("bond15") and not slot["friend"] \
                and slot["servant"] is not None:
            passive = 25.0 * bond15_count
            percent += passive
            percent_min += passive
            breakdown.append(("몽화의 인도 (인연15 패시브)", passive, 0,
                              True, False, False, False))
        position = 0
        if i < 3:
            position += 20
        if friend_in_front and not slot["friend"]:
            position += 4
        results.append({"percent": percent, "percent_min": percent_min,
                        "flat": flat, "flat_min": flat_min,
                        "breakdown": breakdown, "position": position})
    return results


def ranking(party_ces):
    """
    party_ces: [{ce, mlb, friend}, ...] 지금 파티에 장착된 예장들
    전체 서번트를 받는 효과 많은 순으로 정렬해 반환.
    """
    rows = []
    for servant in SERVANTS:
        percent, flat, hits = 0.0, 0, []
        for owner in party_ces:
            ce = owner["ce"]
            if ce["kind"] == "none":
                continue
            # 본인 전용 예장(다리우스 초상)은 장착한 칸에만 적용되므로
            # 전체 서번트 목록에서는 빼고, 파티 카드에서만 보여준다
            if ce.get("condition", {}).get("type") == "self":
                continue
            applies, uncertain = ce_applies(ce, servant)
            if applies:
                pct, fl = ce_value(ce, owner["mlb"], owner["friend"])
                percent += pct
                flat += fl
                hits.append(ce["name"] + ("⚠" if uncertain else ""))
        rows.append({"servant": servant, "percent": percent, "flat": flat, "hits": hits})
    rows.sort(key=lambda r: (-r["percent"], -r["flat"], r["servant"]["name"]))
    return rows


def fmt_pct(v):
    return f"+{v:g}%"


# ---------------------------------------------------------------- 화면 인식
def slot_boxes(w, h):
    boxes = []
    for i in range(6):
        x0 = int(w * slot_x(i))
        x1 = int(w * (slot_x(i) + SLOT_W))
        boxes.append((x0, x1))
    return boxes


def _frame_mask(img):
    """카드 테두리 색 마스크. 금색(일반)과 파란색(관위) 모두 포함."""
    a = np.asarray(img).astype(int)
    gold = (a[:, :, 0] > 170) & (a[:, :, 1] > 130) & (a[:, :, 2] < 120)
    blue = (a[:, :, 2] > 170) & (a[:, :, 1] > 110) & (a[:, :, 0] < 110)
    return gold | blue


def find_frame_rect(game_img):
    """카드 프레임의 첫/마지막 테두리 위치를 찾아 기준 사각형을 반환.

    툴바 높이 차이로 화면이 밀려도 프레임 기준으로 자르면 오차가 사라진다.
    찾지 못하면 None (기존 비율 좌표로 대체).
    """
    if np is None:
        return None
    w, h = game_img.size
    mask = _frame_mask(game_img)
    band = mask[int(h * 0.30):int(h * 0.85)]
    cols = band.mean(axis=0)
    xs = np.where(cols > 0.35)[0]
    if len(xs) < 6:
        return None
    x_first, x_last = int(xs.min()), int(xs.max())
    if x_last - x_first < w * 0.7:
        return None
    band_x = mask[:, x_first:x_last]
    rows = band_x.mean(axis=1)
    ys = np.where(rows > 0.20)[0]
    if len(ys) < 2:
        return x_first, x_last, None, None
    return x_first, x_last, int(ys.min()), int(ys.max())


def crop_slots(game_img):
    """게임 화면 이미지에서 칸별 (초상화, 예장) 이미지를 잘라낸다.

    카드 프레임을 찾으면 그 기준 사각형에 맞춰 좌표를 보정한다.
    """
    w, h = game_img.size
    # 프레임 기준 보정은 오히려 칸을 어긋나게 만들어서 쓰지 않는다.
    # 비율 좌표가 실제 캡처에서 더 정확했다.
    def map_x(frac):
        return int(w * frac)

    def map_y(frac):
        return int(h * frac)

    slots = []
    for i in range(6):
        x0 = map_x(slot_x(i))
        x1 = map_x(slot_x(i) + SLOT_W)
        portrait = game_img.crop((x0, map_y(PORTRAIT_Y[0]), x1, map_y(PORTRAIT_Y[1])))
        ce = game_img.crop((x0, map_y(CE_Y[0]), x1, map_y(CE_Y[1])))
        slots.append((portrait, ce))
    return slots


def slot_image(game_img, i):
    """칸 전체(초상화+예장+레벨 바) 이미지. 관위 감지용."""
    w, h = game_img.size
    x0 = int(w * slot_x(i))
    x1 = int(w * (slot_x(i) + SLOT_W))
    return game_img.crop((x0, int(h * PORTRAIT_Y[0]), x1, int(h * 0.93)))


def detect_grand(slot_img):
    """관위 서번트는 카드 프레임이 파랗다. 테두리 영역 파란 픽셀 비율로 감지."""
    if np is None:
        return False
    a = np.asarray(slot_img).astype(int)
    blue = (a[:, :, 2] > 150) & (a[:, :, 1] > 90) & (a[:, :, 0] < 130)
    edge = np.concatenate([blue[:, :5].ravel(), blue[:, -5:].ravel()])
    return bool(edge.mean() > 0.20)


def pixels(img):
    """[[r, g, b], ...] (Pillow 14에서 없어지는 getdata 대신 쓴다)."""
    return np.asarray(img).reshape(-1, 3).tolist()


def detect_friend(portrait):
    """+SUPPORT 빨간 글씨 영역의 빨간 픽셀 비율로 프렌드 여부 감지."""
    w, h = portrait.size
    # +SUPPORT 배지는 흰 바탕에 빨간 글씨라 둘 다 있어야 한다 (빨간 머리 오탐 방지)
    region = portrait.crop((int(w * 0.38), int(h * 0.20), w, int(h * 0.29))).resize((100, 20))
    px = pixels(region)
    white = sum(1 for r, g, b in px if r > 225 and g > 225 and b > 225) / len(px)
    red = sum(1 for r, g, b in px if r > 170 and g < 110 and b < 110) / len(px)
    return white > 0.10 and red > 0.005


def detect_mlb(ce_img):
    """예장 오른쪽 아래 풀돌 반짝이(밝은 노랑/흰색) 감지."""
    w, h = ce_img.size
    region = ce_img.crop((int(w * 0.70), int(h * 0.45), w, h)).resize((48, 36))
    px = pixels(region)
    bright = sum(1 for r, g, b in px if r > 215 and g > 180 and b > 80)
    gold = sum(1 for r, g, b in px if r > 200 and 150 < g < 225 and b < 130)
    return bright / max(len(px), 1) > 0.018 or gold / max(len(px), 1) > 0.012


def detect_empty_ce(ce_img):
    """예장이 비어 있으면 어둡고 채도가 낮다."""
    small = ce_img.resize((40, 24))
    px = pixels(small)
    avg = sum(sum(p) / 3 for p in px) / len(px)
    sat = sum(max(p) - min(p) for p in px) / len(px)
    return avg < 115 and sat < 35


def image_hash(img):
    return hashlib.md5(img.resize((32, 32)).tobytes()).hexdigest()


# 같은 그림인지 비교할 영역 (비율). 깜빡이는 배지/아이콘이 적은 가운데만 본다.
PORTRAIT_REGION = (0.081, 0.368, 1.0, 0.821)
CE_REGION = (0.12, 0.12, 0.88, 0.82)


def region_sig(img, region):
    w, h = img.size
    box = (int(w * region[0]), int(h * region[1]), int(w * region[2]), int(h * region[3]))
    return np.asarray(img.crop(box).resize((32, 32)), dtype=np.float32)


def same_picture(a, b):
    """캡처 노이즈나 작은 애니메이션은 무시하고 같은 그림인지 판단한다."""
    if np.abs(a - b).mean() < 6:
        return True
    a, b = (a - a.mean()).ravel(), (b - b.mean()).ravel()
    return float(a @ b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-6) >= 0.9


def count_card_edges(game_img):
    """카드 6장의 좌우 테두리(최대 12개) 중 제 위치에 보이는 개수."""
    w, h = 960, 540
    mask = _frame_mask(game_img.resize((w, h)))[int(h * 0.28):int(h * 0.58)]
    cols = mask.mean(axis=0)
    count = 0
    for i in range(6):
        left, right = slot_x(i) + 0.005, slot_x(i) + SLOT_W + 0.003
        # 파란 하늘처럼 화면 전체가 테두리 색인 경우를 빼려고 카드 안쪽과 비교한다
        inner = np.median(cols[int(w * (left + 0.02)):int(w * (right - 0.02))])
        for edge in (left, right):
            x = int(w * edge)
            count += bool(cols[max(0, x - 9):x + 10].max() - inner >= 0.3)
    return count


def is_party_screen(game_img, matches):
    """카드 테두리 위치와 서번트 인식 결과 [(번호, 점수, 확신)]로 파티 화면인지 본다."""
    return count_card_edges(game_img) >= 6 and any(
        confident and score >= 0.62 for _no, score, confident in matches)


# ------------------------------------------------- 미리 받아둔 얼굴 이미지 인식
# FGA(mod)가 Atlas Academy의 Faces/EquipFaces를 받아 템플릿으로 쓰는 방식을 참고했다.
# 파티 카드 상단 얼굴 영역은 Faces 아이콘과 같은 그림이라, 미리 받아둔 얼굴들과
# 비교하면 처음 보는 서번트도 후보를 맞힐 수 있다. 예장도 인연 예장 16종만 비교한다.
try:
    import numpy as np
except ImportError:
    np = None

FACE_DIR = os.path.join(TEMPLATES, "atlas_faces")
NARROW_EXTRA = os.path.join(TEMPLATES, "narrow_extra.npz")


def _party_face_sig(portrait, dx=0, dy=0, scale=1.0):
    """파티 카드에서 얼굴 영역만 잘라 32x32 서명으로 만든다 (배지/별 오버레이 회피)."""
    r = portrait.width / 245
    cx, cy, half = 125, 265, 80 * scale
    box = tuple(int(v * r) for v in (cx - half + dx, cy - half + dy,
                                     cx + half + dx, cy + half + dy))
    return np.asarray(portrait.crop(box).resize((32, 32)), dtype=np.float32)


def _party_face_sigs(portrait):
    """창 크기/캡처 오프셋 차이를 흡수하려고 위치·크기를 조금씩 바꿔 서명을 만든다."""
    return [_party_face_sig(portrait, dx, dy, scale)
            for scale in (0.9, 1.0, 1.1)
            for dx in (-12, 0, 12)
            for dy in (-16, 0, 16)]


def narrow_template(img):
    """NarrowFigure 그림을 narrow_tpl32.npz와 같은 규격의 템플릿으로 만든다."""
    img = img.convert("RGB")
    if img.size != (148, 375):
        img = img.resize((148, 375))
    arr = np.asarray(img.crop((0, 56, 148, 186)).resize((32, 32)),
                     dtype=np.float32).ravel()
    arr = arr - arr.mean()
    return arr / (np.linalg.norm(arr) + 1e-6)


def _face_sig(face):
    """128x128 얼굴 아이콘에서 파티 카드와 겹치는 영역의 서명."""
    return np.asarray(face.crop((20, 31, 109, 120)).resize((32, 32)), dtype=np.float32)


_FFT_CACHE = {}


def _ncc_best(big, tpl, cache_key=None):
    """큰 이미지 안에서 템플릿과 가장 닮은 위치의 정규화 상관계수 (numpy FFT)."""
    if big.shape[0] < tpl.shape[0] or big.shape[1] < tpl.shape[1]:
        return -1.0
    t = tpl - tpl.mean()
    tn = np.sqrt((t * t).sum())
    if tn == 0:
        return -1.0
    kernel = t[::-1, ::-1]
    shape = (big.shape[0] + kernel.shape[0] - 1, big.shape[1] + kernel.shape[1] - 1)
    if cache_key is not None and cache_key in _FFT_CACHE:
        big_fft = _FFT_CACHE[cache_key]
    else:
        big_fft = np.fft.rfft2(big, shape)
        if cache_key is not None:
            _FFT_CACHE[cache_key] = big_fft
    conv = np.fft.irfft2(big_fft * np.fft.rfft2(kernel, shape), shape)
    kh, kw = kernel.shape
    num = conv[kh - 1:big.shape[0], kw - 1:big.shape[1]]
    th, tw = tpl.shape
    ii = np.pad(big, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    s = ii[th:, tw:] - ii[:-th, tw:] - ii[th:, :-tw] + ii[:-th, :-tw]
    ii2 = np.pad(big * big, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    s2 = ii2[th:, tw:] - ii2[:-th, tw:] - ii2[th:, :-tw] + ii2[:-th, :-tw]
    var = np.maximum(s2 - s * s / (th * tw), 1e-6)
    return float((num / (np.sqrt(var) * tn)).max())


class AtlasFaces:
    def __init__(self):
        self.index = load_json("face_index.json")
        self.servant_nos = []      # 서명 행마다의 collectionNo
        self.signatures = None     # (N,32,32,3) float32
        self.ce_faces = {}         # 예장 이름 -> PIL 이미지
        self.ce_art_names = []
        self.ce_art_images = None  # 인연 예장 전체 일러스트 (흑백, 폭 128)

    def _all_urls(self):
        urls = []
        for group in self.index["servants"].values():
            urls += group
        urls += list(self.index["ces"].values())
        return sorted(set(urls))

    def downloaded_count(self):
        return sum(1 for u in self._all_urls()
                   if os.path.exists(os.path.join(FACE_DIR, u.rsplit("/", 1)[-1])))

    def total_count(self):
        return len(self._all_urls())

    def download_missing(self, progress=None):
        """없는 얼굴 이미지를 Atlas에서 받아온다. (받은 수, 실패 수) 반환."""
        import urllib.request
        from concurrent.futures import ThreadPoolExecutor
        missing = [u for u in self._all_urls()
                   if not os.path.exists(os.path.join(FACE_DIR, u.rsplit("/", 1)[-1]))]
        done = [0, 0]

        def fetch(url):
            dest = os.path.join(FACE_DIR, url.rsplit("/", 1)[-1])
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "fgo-bond-app"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = resp.read()
                Image.open(io.BytesIO(data)).verify()
                with open(dest, "wb") as f:
                    f.write(data)
                done[0] += 1
            except Exception:
                done[1] += 1
            if progress and (done[0] + done[1]) % 50 == 0:
                progress(done[0] + done[1], len(missing))

        if missing:
            os.makedirs(FACE_DIR, exist_ok=True)
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(fetch, missing))
        return done[0], done[1]

    def load_signatures(self):
        if np is None:
            return 0
        bundled = os.path.join(DATA, "face_signatures.npz")
        if os.path.exists(bundled) and self.downloaded_count() < self.total_count():
            try:
                data = np.load(bundled)
                self.signatures = data["signatures"].astype(np.float32)
                self.servant_nos = [int(n) for n in data["nos"]]
                self.ce_faces = {}
                for name, url in self.index["ces"].items():
                    for folder in (os.path.join(DATA, "ce_faces"), FACE_DIR):
                        path = os.path.join(folder, url.rsplit("/", 1)[-1])
                        if os.path.exists(path):
                            self.ce_faces[name] = Image.open(path).convert("RGB")
                            break
                extra = os.path.join(TEMPLATES, "face_signatures_extra.npz")
                if os.path.exists(extra):
                    try:
                        ed = np.load(extra)
                        self.signatures = np.concatenate(
                            [self.signatures, ed["signatures"].astype(np.float32)])
                        self.servant_nos += [int(n) for n in ed["nos"]]
                    except Exception:
                        pass
                return len(self.servant_nos)
            except Exception:
                pass
        sigs, nos = [], []
        for no, urls in self.index["servants"].items():
            for url in urls:
                path = os.path.join(FACE_DIR, url.rsplit("/", 1)[-1])
                if not os.path.exists(path):
                    continue
                try:
                    face = Image.open(path).convert("RGB")
                    if face.size != (128, 128):
                        face = face.resize((128, 128))
                    sigs.append(_face_sig(face))
                    nos.append(int(no))
                except Exception:
                    continue
        self.ce_faces = {}
        for name, url in self.index["ces"].items():
            path = os.path.join(FACE_DIR, url.rsplit("/", 1)[-1])
            if os.path.exists(path):
                try:
                    self.ce_faces[name] = Image.open(path).convert("RGB")
                except Exception:
                    pass
        self.servant_nos = nos
        self.signatures = np.stack(sigs) if sigs else None
        return len(nos)

    def detect_class(self, portrait):
        """클래스 아이콘(금색 문양)으로 클래스를 추정한다.

        확신할 때만 (클래스명, 점수)를, 아니면 (None, 점수)를 반환한다.
        """
        if np is None:
            return None, 0.0
        if not hasattr(self, "_class_icons"):
            self._class_icons = {}
            folder = os.path.join(DATA, "class_icons")
            if os.path.isdir(folder):
                for fname in os.listdir(folder):
                    if not fname.endswith(".png"):
                        continue
                    try:
                        im = Image.open(os.path.join(folder, fname)).convert("RGBA")
                        w, h = im.size
                        im = im.crop((int(w * .225), int(h * .225),
                                      int(w * .775), int(h * .775)))
                        self._class_icons[fname[:-4].lower()] = im
                    except Exception:
                        continue
        if not self._class_icons:
            return None, 0.0
        from numpy.lib.stride_tricks import sliding_window_view

        def gold(arr):
            a = arr.astype(int)
            return ((a[:, :, 0] > 150) & (a[:, :, 1] > 110)
                    & (a[:, :, 2] < 140)).astype(np.float32)

        w, h = portrait.size
        region = portrait.crop((0, int(h * 0.10), int(w * 0.45), int(h * 0.40)))
        arr = gold(np.asarray(region))
        scores = {}
        for cls, icon in self._class_icons.items():
            best = -1.0
            for scale in (0.16, 0.20, 0.24, 0.28):
                tw = int(w * scale)
                if tw < 8 or tw > arr.shape[0] or tw > arr.shape[1]:
                    continue
                t = gold(np.asarray(icon.resize((tw, tw)).convert("RGB")))
                tn = (t - t.mean()).ravel()
                tn = tn / (np.linalg.norm(tn) + 1e-6)
                win = sliding_window_view(arr, (tw, tw))[::3, ::3]
                flat = win.reshape(-1, tw * tw)
                flat = flat - flat.mean(axis=1, keepdims=True)
                flat = flat / (np.linalg.norm(flat, axis=1, keepdims=True) + 1e-6)
                best = max(best, float((flat @ tn).max()))
            scores[cls] = best
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        if ranked and ranked[0][1] >= 0.40 and \
                (len(ranked) < 2 or ranked[0][1] - ranked[1][1] >= 0.05):
            return ranked[0][0], ranked[0][1]
        return None, ranked[0][1] if ranked else 0.0

    def _load_embedder(self):
        if hasattr(self, "_embed_session"):
            return self._embed_session
        self._embed_session = None
        try:
            import onnxruntime as ort
            model_path = os.path.join(DATA, "face_embed.onnx")
            tpl_path = os.path.join(DATA, "face_embeddings.npz")
            if os.path.exists(model_path) and os.path.exists(tpl_path):
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 4
                self._embed_session = ort.InferenceSession(
                    model_path, sess_options=opts,
                    providers=["CPUExecutionProvider"])
                data = np.load(tpl_path)
                self._embed_tpl = data["embeddings"].astype(np.float32)
                self._embed_nos = [int(n) for n in data["nos"]]
        except Exception:
            self._embed_session = None
        return self._embed_session

    def _load_narrow(self):
        """(템플릿, 번호) 쌍. 내장 템플릿에 자동 갱신으로 받은 새 서번트를 더한다."""
        if not hasattr(self, "_narrow"):
            parts = []
            for path in (os.path.join(DATA, "narrow_tpl32.npz"), NARROW_EXTRA):
                try:
                    with np.load(path) as data:
                        parts.append((data["tpl"].astype(np.float32),
                                      [int(n) for n in data["nos"]]))
                except Exception:
                    continue
            self._narrow = (np.concatenate([t for t, _ in parts]),
                            sum((n for _, n in parts), [])) if parts else None
        return self._narrow

    def narrow_nos(self):
        narrow = self._load_narrow() if np is not None else None
        return set(narrow[1]) if narrow else set()

    def add_narrow(self, tpls, nos):
        """새 서번트 템플릿을 저장하고, 재시작 없이 바로 인식에 쓴다."""
        tpls = np.stack(tpls).astype(np.float32)
        old_tpl, old_nos = np.empty((0, tpls.shape[1]), np.float32), []
        try:
            with np.load(NARROW_EXTRA) as data:
                old_tpl, old_nos = data["tpl"], [int(n) for n in data["nos"]]
        except Exception:
            pass
        buf = io.BytesIO()
        np.savez_compressed(buf, tpl=np.concatenate([old_tpl, tpls]),
                            nos=np.array(old_nos + list(nos)))
        current = self._load_narrow()
        self._narrow = (np.concatenate([current[0], tpls]), current[1] + list(nos)) \
            if current else (tpls, list(nos))
        atomic_write(NARROW_EXTRA, buf.getvalue())

    def _narrow_scores(self, portrait):
        """일러스트 영역을 일본 서버 NarrowFigure 템플릿과 NCC 비교."""
        narrow = self._load_narrow() if np is not None else None
        if narrow is None:
            return None
        tpl, nos = narrow
        w, h = portrait.size
        # 캡처 방식에 따라 몇 픽셀 어긋날 수 있어 위치를 조금씩 옮겨 비교한다
        scores = None
        for dx in (-0.02, 0.0, 0.02):
            for dy in (-0.015, 0.0, 0.015):
                illust = portrait.crop((int(w * (0.081 + dx)),
                                        int(h * (0.368 + dy)),
                                        int(w * (1.007 + dx)),
                                        int(h * (0.821 + dy))))
                arr = np.asarray(illust.resize((32, 32)),
                                 dtype=np.float32)
                if arr.std(axis=(0, 1)).max() < 4:
                    # 단색에 가까우면 반올림 오차끼리 비교돼 엉뚱한 점수가 나온다
                    cur = np.zeros(len(nos), np.float32)
                    scores = cur if scores is None else np.maximum(scores, cur)
                    continue
                arr = arr.ravel()
                arr = arr - arr.mean()
                arr = arr / (np.linalg.norm(arr) + 1e-6)
                cur = tpl @ arr
                scores = cur if scores is None else np.maximum(scores, cur)
        best = {}
        for no, sc in zip(nos, scores):
            if sc > best.get(no, -1):
                best[no] = float(sc)
        return best

    def match_servant_embed(self, portrait, class_hint=None):
        """학습된 임베딩 모델로 서번트 인식. 실패하면 None."""
        if np is None or self._load_embedder() is None:
            return None
        r = portrait.width / 245
        # 이벤트 아이콘 등 오버레이에 가려져도 안정되도록
        # 여러 위치/크기로 잘라 임베딩을 평균낸다 (TTA)
        crops = []
        for cx, cy, half in ((125, 265, 80), (125, 245, 80), (125, 285, 80),
                             (105, 265, 80), (145, 265, 80), (125, 265, 64)):
            crop = portrait.crop(tuple(int(v * r) for v in
                                       (cx - half, cy - half, cx + half, cy + half)))
            arr = np.asarray(crop.resize((128, 128)), dtype=np.float32) / 255.0
            arr = (arr - np.array([0.485, 0.456, 0.406], dtype=np.float32)) / \
                np.array([0.229, 0.224, 0.225], dtype=np.float32)
            crops.append(arr.transpose(2, 0, 1))
        x = np.stack(crops).astype(np.float32)
        embs = self._embed_session.run(None, {"pixel_values": x})[0]
        emb = embs.mean(axis=0)
        emb = emb / (np.linalg.norm(emb) + 1e-6)
        scores = self._embed_tpl @ emb
        best = {}
        for no, sc in zip(self._embed_nos, scores):
            if sc > best.get(no, -1):
                best[no] = float(sc)
        # NarrowFigure 일러스트 영역 NCC 점수와 합친다.
        # 둘은 틀리는 칸이 달라서 합치면 정확도가 올라간다.
        narrow = self._narrow_scores(portrait)
        if narrow:
            for no, sc in narrow.items():
                best[no] = best.get(no, 0) + sc
            # 합산 점수 기준 확신 판정으로 바꾼다
            ranked = sorted(best.items(), key=lambda kv: -kv[1])
            best_no, best_sc = ranked[0]
            margin = best_sc - ranked[1][1] if len(ranked) > 1 else 1.0
            confident = best_sc >= 1.0 and margin >= 0.05
            return best_no, best_sc, confident
        ranked = sorted(best.items(), key=lambda kv: -kv[1])
        best_no, best_sc = ranked[0]
        margin = best_sc - ranked[1][1] if len(ranked) > 1 else 1.0
        confident = best_sc >= 0.50 and margin >= 0.03
        if class_hint:
            # 클래스 아이콘 판정과 어긋나면 이중 확인한다
            class_of = {s["collectionNo"]: s["className"].lower()
                        for s in SERVANTS}
            def matches_hint(no):
                cls = class_of.get(no, "")
                return cls == class_hint or \
                    (class_hint == "beast" and cls.startswith("beast"))
            if not matches_hint(best_no):
                in_class = [(no, sc) for no, sc in ranked if matches_hint(no)]
                if in_class and in_class[0][1] >= best_sc - 0.15:
                    # 클래스 안 후보가 근접하면 그쪽을 택한다
                    best_no, best_sc = in_class[0]
                    confident = best_sc >= 0.55
                else:
                    # 크게 어긋나면 추정 표시로 낮춘다
                    confident = False
        return best_no, best_sc, confident

    def match_servant(self, portrait, class_hint=None):
        # NarrowFigure 일러스트 NCC만으로 인식한다.
        # 얼굴 임베딩 모델은 backup-face-model에 백업해두고 뺐다.
        narrow = self._narrow_scores(portrait)
        if narrow:
            ranked = sorted(narrow.items(), key=lambda kv: -kv[1])
            best_no, best_sc = ranked[0]
            margin = best_sc - ranked[1][1] if len(ranked) > 1 else 1.0
            confident = best_sc >= 0.50 and margin >= 0.05
            # 클래스 힌트는 판정이 틀릴 수 있어서 후보를 바꾸지 않는다.
            # NarrowFigure 점수만으로 결정한다.
            return best_no, best_sc, confident
        return self._match_servant_ncc(portrait, class_hint=class_hint)

    def _match_servant_ncc(self, portrait, class_hint=None):
        """(가장 닮은 서번트 collectionNo 또는 None, 점수, 확신 여부)."""
        if self.signatures is None:
            return None, 0.0, False
        # 픽셀 차이와 정규화 상관계수(NCC)를 같이 본다.
        # NCC는 밝기/대비 차이에 강해서 캡처 환경이 달라도 안정적이다.
        if not hasattr(self, "_sig_norm"):
            flat = self.signatures.reshape(len(self.signatures), -1)
            flat = flat - flat.mean(axis=1, keepdims=True)
            self._sig_norm = flat / (np.linalg.norm(flat, axis=1, keepdims=True) + 1e-6)
        def score_with(sigs, norm):
            mat = np.stack([sig.reshape(-1) for sig in sigs])
            mat = mat - mat.mean(axis=1, keepdims=True)
            mat = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-6)
            return (norm @ mat.T).max(axis=1)

        # 1단계: 16x16 축소 서명으로 전 서번트를 넓은 오프셋에서 탐색
        if not hasattr(self, "_sig_norm16"):
            small = self.signatures.reshape(len(self.signatures), 16, 2, 16, 2, 3)
            small = small.mean(axis=(2, 4)).reshape(len(self.signatures), -1)
            small = small - small.mean(axis=1, keepdims=True)
            self._sig_norm16 = small / (np.linalg.norm(small, axis=1, keepdims=True) + 1e-6)
        coarse_sigs = []
        for scale in (0.75, 0.9, 1.05, 1.2, 1.3):
            for dx in range(-48, 49, 12):
                for dy in range(-48, 49, 12):
                    sig = _party_face_sig(portrait, dx, dy, scale)
                    coarse_sigs.append(sig.reshape(16, 2, 16, 2, 3).mean(axis=(1, 3)))
        scores = score_with(coarse_sigs, self._sig_norm16)
        best_by_no = {}
        for no, sc in zip(self.servant_nos, scores):
            if no not in best_by_no or sc > best_by_no[no]:
                best_by_no[no] = float(sc)
        coarse_ranked = sorted(best_by_no.items(), key=lambda kv: -kv[1])
        if class_hint:
            # 클래스 힌트가 있으면 그 클래스 서번트만 후보로 남긴다
            class_nos = {s["collectionNo"] for s in SERVANTS
                         if s["className"].lower() == class_hint
                         or (class_hint == "beast"
                             and s["className"].lower().startswith("beast"))}
            filtered = [(no, sc) for no, sc in coarse_ranked if no in class_nos]
            if filtered:
                coarse_ranked = filtered
        # 이미 확실하면 정밀 탐색을 건너뛴다
        if coarse_ranked[0][1] >= 0.68 and \
                coarse_ranked[0][1] - coarse_ranked[1][1] >= 0.10:
            return coarse_ranked[0][0], coarse_ranked[0][1], True
        top_nos = [no for no, _ in coarse_ranked[:30]]
        # 2단계: 상위 후보만 촘촘한 오프셋으로 다시 비교한다
        mask = np.array([no in top_nos for no in self.servant_nos])
        fine_sigs = [_party_face_sig(portrait, dx, dy, scale)
                     for scale in (0.75, 0.85, 0.95, 1.05, 1.15, 1.25)
                     for dx in range(-36, 37, 6)
                     for dy in range(-48, 49, 8)]
        fine_scores = score_with(fine_sigs, self._sig_norm[mask])
        fine_by_no = {}
        for no, sc in zip([n for n, m in zip(self.servant_nos, mask) if m],
                          fine_scores):
            if no not in fine_by_no or sc > fine_by_no[no]:
                fine_by_no[no] = float(sc)
        ranked = sorted(fine_by_no.items(), key=lambda kv: -kv[1])
        if not ranked:
            return None, 0.0, False
        best_no, best_sc = ranked[0]
        margin = best_sc - ranked[1][1] if len(ranked) > 1 else 1.0
        confident = best_sc >= 0.60 and margin >= 0.02
        return (best_no, best_sc, confident)

    def match_ce(self, ce_img):
        """인연 예장 전체 일러스트 안에서 파티 칸 그림이 어디에 있는지 찾아 비교한다.

        얼굴 아이콘만으로는 위치가 예장마다 달라 오인식이 있었는데 (NFF 등),
        전체 일러스트와 대조하면 훨씬 정확하다. 확신이 없으면 None.
        """
        if np is None:
            return None
        if self.ce_art_images is None:
            path = os.path.join(DATA, "ce_art.npz")
            if os.path.exists(path):
                try:
                    data = np.load(path)
                    self.ce_art_names = [str(n) for n in data["names"]]
                    self.ce_art_images = data["images"].astype(np.float32)
                except Exception:
                    self.ce_art_images = []
            else:
                self.ce_art_images = []
        if len(self.ce_art_images):
            tpl_img = ce_img.crop((int(ce_img.width * .12), int(ce_img.height * .12),
                                   int(ce_img.width * .88), int(ce_img.height * .82)))
            ranked = []
            for name, big in zip(self.ce_art_names, self.ce_art_images):
                best = -1.0
                for tw in (40, 52, 64, 76, 88, 100, 112):
                    th = int(tw * tpl_img.height / tpl_img.width)
                    tpl = np.asarray(tpl_img.resize((tw, th)).convert("L"), dtype=np.float32)
                    best = max(best, _ncc_best(big, tpl, cache_key=(name, tw, th)))
                ranked.append((best, name))
            ranked.sort(reverse=True)
            if ranked[0][0] >= 0.70 and ranked[0][0] - ranked[1][0] >= 0.08:
                return ranked[0][1]
            return None
        if not self.ce_faces:
            return None
        r = ce_img.width / 245
        scores = {}
        for name, face in self.ce_faces.items():
            best = 999.0
            for scale in (1.6, 1.8, 2.0, 2.2):
                fw = int(128 * scale * r)
                resized = face.resize((fw, fw))
                for ox in (0, 15, 30, 45):
                    for oy in (-70, -55, -40, -25):
                        oxr, oyr = int(ox * r), int(oy * r)
                        x0, x1 = max(0, oxr), min(ce_img.width, oxr + fw)
                        y0, y1 = max(0, oyr), min(ce_img.height, oyr + fw)
                        if x1 - x0 < 80 * r or y1 - y0 < 50 * r:
                            continue
                        a = ce_img.crop((x0, y0, x1, y1))
                        b = resized.crop((x0 - oxr, y0 - oyr, x1 - oxr, y1 - oyr))
                        hh, ww = a.height, a.width
                        box = (int(ww * .2), int(hh * .2), int(ww * .8), int(hh * .8))
                        a = np.asarray(a.crop(box).resize((40, 40)), dtype=np.float32)
                        b = np.asarray(b.crop(box).resize((40, 40)), dtype=np.float32)
                        best = min(best, float(np.abs(a - b).mean()))
            scores[name] = best
        ranked = sorted(scores.items(), key=lambda kv: kv[1])
        if ranked and ranked[0][1] <= 28 and (len(ranked) == 1 or ranked[1][1] - ranked[0][1] >= 6):
            return ranked[0][0]
        return None


# ---------------------------------------------------------------- MuMu 캡처
def find_mumu_window():
    """제목에 페이트/그랜드오더 또는 Android Device가 든 창을 찾는다 (Windows 전용).

    반환: (창 정보 또는 None, 진단 메시지)
    """
    if sys.platform != "win32":
        return None, "Windows에서만 MuMu 창을 캡처할 수 있어요."
    user32 = ctypes.windll.user32
    found = []
    minimized = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if "페이트/그랜드오더" in title or "Android Device" in title or "MuMu" in title:
            rect = ctypes.wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            entry = (title, rect.left, rect.top, rect.right, rect.bottom, hwnd)
            if user32.IsIconic(hwnd):
                minimized.append(entry)
            else:
                found.append(entry)
        return True

    user32.EnumWindows(callback, None)
    if not found:
        if minimized:
            return None, ("MuMu 창이 최소화된 상태예요. 작업 표시줄에서 MuMu 창을 "
                          "다시 띄워주세요.")
        return None, ("MuMu 창을 찾지 못했어요. MuMu에서 페그오를 켰는지, "
                      "창 제목에 '페이트/그랜드오더'가 보이는지 확인해주세요.")
    # 가장 큰 창을 고른다 (탭/미리보기 창 제외)
    found.sort(key=lambda x: (x[3] - x[1]) * (x[4] - x[2]), reverse=True)
    return found[0], ""


def list_visible_windows():
    """선택 가능한 보이는 창 목록 [(hwnd, 제목, 너비, 높이)] (Windows 전용)."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    windows = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        rect = ctypes.wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w >= 400 and h >= 300:
            windows.append((hwnd, buf.value, w, h, rect.left, rect.top))
        return True

    user32.EnumWindows(callback, None)
    windows.sort(key=lambda x: x[2] * x[3], reverse=True)
    return windows


class _ThumbnailProperties(ctypes.Structure):
    _fields_ = [("dwFlags", ctypes.c_uint32),
                ("rcDestination", ctypes.c_long * 4),
                ("rcSource", ctypes.c_long * 4),
                ("opacity", ctypes.c_ubyte),
                ("fVisible", ctypes.c_int),
                ("fSourceClientAreaOnly", ctypes.c_int)]


def capture_dwm_thumbnail(hwnd):
    """DWM 썸네일(작업표시줄 미리보기와 같은 방식)로 창 내용을 캡처한다.

    화면 밖의 창에 대상 창의 썸네일을 띄우고 그 창을 PrintWindow로 읽는다.
    DWM이 합성한 표면이라 다른 창에 가려져 있어도 현재 화면이 나온다.
    (MuMu는 PrintWindow가 항상 실패해서 이 방식이 필요하다)

    크기는 DWM 원본 그대로다. 보이지 않는 창 테두리가 빠져 GetWindowRect보다
    몇 픽셀 작은데, 늘려서 맞추면 그만큼 그림이 어긋난다.
    """
    if sys.platform != "win32" or not hwnd:
        return None
    user32 = ctypes.windll.user32
    dwm = ctypes.windll.dwmapi
    user32.CreateWindowExW.restype = ctypes.c_void_p
    if user32.IsIconic(ctypes.c_void_p(hwnd)):
        return None
    # TOOLWINDOW|NOACTIVATE 팝업: 작업표시줄에 안 나오고 포커스도 뺏지 않는다
    host = user32.CreateWindowExW(
        0x00000080 | 0x08000000, "STATIC", "", 0x80000000,
        -32000, -32000, 1, 1, None, None, None, None)
    if not host:
        return None
    host = ctypes.c_void_p(host)
    thumb = ctypes.c_void_p()
    try:
        if dwm.DwmRegisterThumbnail(host, ctypes.c_void_p(hwnd),
                                    ctypes.byref(thumb)) != 0:
            return None
        size = (ctypes.c_long * 2)()
        if dwm.DwmQueryThumbnailSourceSize(thumb, size) != 0 or min(size) <= 0:
            return None
        width, height = size
        # SWP_NOMOVE|NOZORDER|NOACTIVATE
        user32.SetWindowPos(host, None, 0, 0, width, height, 0x2 | 0x4 | 0x10)
        props = _ThumbnailProperties()
        props.dwFlags = 0x1 | 0x4 | 0x8  # RECTDESTINATION|OPACITY|VISIBLE
        props.rcDestination = (ctypes.c_long * 4)(0, 0, width, height)
        props.opacity = 255
        props.fVisible = 1
        if dwm.DwmUpdateThumbnailProperties(thumb, ctypes.byref(props)) != 0:
            return None
        user32.ShowWindow(host, 8)  # SW_SHOWNA
        # 첫 합성이 끝나기 전에는 빈 창이 찍히므로 그림이 나올 때까지 잠깐 기다린다
        for _ in range(10):
            time.sleep(0.03)
            img = _capture_hwnd(host)
            if img is not None and any(lo != hi for lo, hi in
                                       img.resize((32, 32)).getextrema()):
                return img
        return None
    except Exception:
        return None
    finally:
        if thumb:
            dwm.DwmUnregisterThumbnail(thumb)
        user32.DestroyWindow(host)


def _visible_origin(hwnd):
    """보이지 않는 테두리를 뺀 창의 왼쪽 위 화면 좌표 (DWM 썸네일의 원점)."""
    rect = ctypes.wintypes.RECT()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(  # DWMWA_EXTENDED_FRAME_BOUNDS
        ctypes.c_void_p(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect))
    return rect.left, rect.top


def find_game_rect(hwnd):
    """게임이 그려지는 16:9 자식 창의 화면 좌표. 없으면 None."""
    user32 = ctypes.windll.user32
    rects = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def callback(child, _lparam):
        r = ctypes.wintypes.RECT()
        user32.GetWindowRect(ctypes.c_void_p(child), ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        if w >= 480 and h > 0 and abs(w / h - 16 / 9) < 0.03 and \
                user32.IsWindowVisible(ctypes.c_void_p(child)):
            rects.append((r.left, r.top, r.right, r.bottom))
        return True

    user32.EnumChildWindows(ctypes.c_void_p(hwnd), callback, None)
    return max(rects, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]), default=None)


def crop_game(img, game=None):
    """창 캡처에서 16:9 게임 화면만 자른다. game은 이미지 안 좌표로 된 게임 영역."""
    w, h = img.size
    if game and game[0] >= 0 and game[1] >= 0 and game[2] <= w and game[3] <= h:
        return img.crop(game)
    game_h = int(w * 9 / 16)
    if game_h > h:
        game_w = int(h * 16 / 9)
        x0 = (w - game_w) // 2
        return img.crop((x0, 0, x0 + game_w, h))
    return img.crop((0, h - game_h, w, h))  # 제목 표시줄을 제외하고 아래쪽 16:9


def capture_window(hwnd):
    """창 자체를 캡처한다. 다른 창에 가려져 있어도 찍힌다 (최소화 제외).

    DWM 썸네일이 안 되면 PrintWindow로, 그것도 안 되면 None을 반환한다
    (호출 쪽에서 화면 캡처로 대체).
    """
    if sys.platform != "win32" or not hwnd:
        return None
    img = capture_dwm_thumbnail(hwnd)
    if img is not None:
        return img
    # 에뮬레이터는 렌더링이 자식 창에서 일어나는 경우가 많아 자식도 시도한다
    img = _capture_hwnd(hwnd)
    if img is not None:
        return img
    user32 = ctypes.windll.user32
    children = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _enum(child, _lparam):
        children.append(child)
        return True

    user32.EnumChildWindows(hwnd, _enum, 0)
    best = None
    for child in children:
        cimg = _capture_hwnd(child)
        if cimg is not None and (best is None or
                                 cimg.width * cimg.height > best.width * best.height):
            best = cimg
    return best


def _capture_hwnd(hwnd):
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    if user32.IsIconic(hwnd):
        return None
    rect = ctypes.wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return None
    hwnd_dc = user32.GetWindowDC(hwnd)
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old = gdi32.SelectObject(mem_dc, bitmap)
    try:
        # PW_RENDERFULLCONTENT(2): DWM 합성 내용까지 렌더링 (가려져도 OK)
        ok = user32.PrintWindow(hwnd, mem_dc, 2)
        if not ok:
            ok = user32.PrintWindow(hwnd, mem_dc, 0)
        if not ok:
            return None

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
                        ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                        ("biBitCount", ctypes.c_uint16),
                        ("biCompression", ctypes.c_uint32),
                        ("biSizeImage", ctypes.c_uint32),
                        ("biXPelsPerMeter", ctypes.c_int32),
                        ("biYPelsPerMeter", ctypes.c_int32),
                        ("biClrUsed", ctypes.c_uint32),
                        ("biClrImportant", ctypes.c_uint32)]

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        buf = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(mem_dc, bitmap, 0, height, buf,
                                ctypes.byref(bmi), 0)
        if not lines:
            return None
        img = Image.frombytes("RGB", (width, height), buf.raw, "raw", "BGRX")
        # 검게만 나오면 실패로 본다
        small = img.resize((16, 16))
        if sum(sum(px) for px in pixels(small)) < 16 * 16 * 3 * 4:
            return None
        return img
    except Exception:
        return None
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


def capture_rect(left, top, width, height):
    """화면의 특정 영역을 캡처해 PIL 이미지로 반환 (창 미리보기용)."""
    try:
        import mss
        with mss.mss() as sct:
            shot = sct.grab({"left": int(left), "top": int(top),
                             "width": int(width), "height": int(height)})
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    except Exception:
        return None


def window_rect(hwnd):
    """선택한 창의 현재 위치/제목. 닫혔으면 None."""
    if sys.platform != "win32" or not hwnd:
        return None
    user32 = ctypes.windll.user32
    if not user32.IsWindow(hwnd):
        return None
    if user32.IsIconic(hwnd):
        return "minimized"
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    rect = ctypes.wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return (buf.value, rect.left, rect.top, rect.right, rect.bottom, hwnd)


def capture_game_area(selected_hwnd=None):
    """선택한 창(없으면 MuMu 창) 영역을 캡처해 16:9 게임 화면 부분만 잘라 반환."""
    if selected_hwnd:
        win = window_rect(selected_hwnd)
        if win is None:
            return None, "선택한 창이 닫혔어요. [창 선택]으로 다시 골라주세요."
        if win == "minimized":
            return None, "선택한 창이 최소화된 상태예요. 창을 다시 띄워주세요."
        diag = ""
    else:
        win, diag = find_mumu_window()
    if not win:
        return None, diag
    title, left, top, right, bottom, hwnd = win
    if right - left < 640 or bottom - top < 360:
        return None, (f"MuMu 창이 너무 작아요 ({right - left}x{bottom - top}). "
                      "창을 키우면 인식이 정확해져요.")
    origin = None  # 이미지 왼쪽 위의 화면 좌표 (모르면 None)
    img = capture_dwm_thumbnail(hwnd)
    if img is not None:
        origin = _visible_origin(hwnd)
    else:
        img = capture_window(hwnd)
    if img is None:
        origin = (left, top)
        try:
            import mss
        except ImportError:
            return None, "mss가 필요합니다. run.bat으로 실행해주세요."
        try:
            with mss.mss() as sct:
                shot = sct.grab({"left": left, "top": top,
                                 "width": right - left, "height": bottom - top})
                img = Image.frombytes("RGB", shot.size, shot.rgb)
        except Exception as e:
            return None, f"캡처에 실패했어요 ({e}). MuMu 창이 다른 모니터로 옮겨졌는지 확인해주세요."
    w, h = img.size
    # 화면이 거의 단색이면 다른 창에 가려졌거나 게임이 로딩 중일 가능성이 크다
    small = img.resize((32, 32))
    colors = pixels(small)
    avg = [sum(c[i] for c in colors) / len(colors) for i in range(3)]
    spread = sum(abs(c[i] - avg[i]) for c in colors for i in range(3)) / (len(colors) * 3)
    if spread < 4:
        return None, ("MuMu 화면이 거의 단색으로 보여요. 게임이 로딩 중이거나 "
                      "최소화 상태면 캡처가 안 돼요.")
    game = find_game_rect(hwnd) if origin else None
    if game:
        game = tuple(v - origin[i % 2] for i, v in enumerate(game))
    game = crop_game(img, game)
    return game, f"연결됨: {title} ({w}x{h})"


# ---------------------------------------------------------------- UI
