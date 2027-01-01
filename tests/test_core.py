"""계산/인식 코어 테스트. 실행: .venv\\Scripts\\python -m unittest discover tests"""
import importlib.util
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core


def slot(no=None, ce="없음", mlb=False, friend=False, **extra):
    servant = next((s for s in core.SERVANTS if s["collectionNo"] == no), None)
    return dict(servant=servant, ce=core.CE_BY_NAME[ce], mlb=mlb, friend=friend, **extra)


class Bonuses(unittest.TestCase):
    def test_sample_party(self):
        party = [slot(355, "명탐정 폼즈", True), slot(284, "칼데아 런치타임", True),
                 slot(441, "NFF에서 사랑을 담아", True),
                 slot(284, "칼데아 티타임", True, friend=True),
                 slot(440, "지성의 한 땀", True), slot(1)]
        res = core.party_bonuses(party)
        self.assertEqual([r["percent"] for i, r in enumerate(res) if i != 3],
                         [70, 30, 70, 50, 50])
        self.assertEqual([r["position"] for r in res], [20, 20, 20, 0, 0, 0])

    def test_front_friend_and_bond15(self):
        party = [slot(1, friend=True), slot(284, bond15=True)] + [slot(355)] * 4
        res = core.party_bonuses(party)
        self.assertEqual([r["position"] for r in res], [20, 24, 24, 4, 4, 4])
        self.assertEqual([r["percent"] for r in res], [0, 0, 25, 25, 25, 25])

    def test_enemy_only_entries_hidden(self):
        nos = {s["collectionNo"] for s in core.SERVANTS}
        self.assertFalse(nos & core.NON_PLAYABLE)


class SaveLocation(unittest.TestCase):
    def load_frozen(self, appdata):
        """exe로 실행된 것처럼 core를 따로 불러온다."""
        spec = importlib.util.spec_from_file_location("core_frozen", core.__file__)
        module = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "_MEIPASS", core.BASE, create=True), \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": appdata}):
            spec.loader.exec_module(module)
        return module

    def test_exe_saves_in_appdata_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            module = self.load_frozen(tmp)
            self.assertEqual(module.TEMPLATES, os.path.join(tmp, "FGO-Bond-Bonus"))
            self.assertTrue(module.NARROW_EXTRA.startswith(module.TEMPLATES))

    def test_unwritable_location_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = os.path.join(tmp, "file")
            open(blocker, "w").close()  # 폴더 자리에 파일이 있어 만들 수 없는 상황
            atlas = self.load_frozen(blocker).AtlasFaces()
            with self.assertRaises(OSError):
                atlas.add_narrow([np.ones(3072, np.float32)], [9001])
            self.assertIn(9001, atlas.narrow_nos())


class Recognition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.atlas = core.AtlasFaces()
        cls.sample = Image.open(core.SAMPLE).convert("RGB")

    def matches(self, img):
        return [self.atlas.match_servant(p) for p, _ in core.crop_slots(img)]

    def test_sample_at_several_sizes(self):
        for width in (640, 1280, self.sample.width):
            img = self.sample.resize((width, width * self.sample.height // self.sample.width))
            found = self.matches(img)
            self.assertEqual([m[0] for m in found], [355, 284, 441, 284, 440, 1], width)
            self.assertTrue(core.is_party_screen(img, found), width)

    def test_other_screens_rejected(self):
        shifted = Image.new("RGB", self.sample.size)
        shifted.paste(self.sample, (200, 0))
        rng = np.random.default_rng(1)
        blobs = Image.fromarray(rng.integers(0, 255, (8, 14, 3), dtype=np.uint8))
        sky = Image.new("RGB", self.sample.size, (60, 140, 250))  # 테두리와 같은 파란색
        sky.paste(self.sample.crop((0, 0, 400, 933)), (0, 0))
        for img in (shifted, sky, blobs.resize(self.sample.size),
                    Image.new("RGB", self.sample.size, (20, 20, 30))):
            self.assertFalse(core.is_party_screen(img, self.matches(img)))

    def test_every_slot_aligned(self):
        scores = [m[1] for m in self.matches(self.sample)]
        self.assertGreater(min(scores), 0.8, scores)
        self.assertEqual(core.count_card_edges(self.sample), 12)

    def test_game_area_crop(self):
        """실제 MuMu 창 배치(제목 40px, 왼쪽 테두리 1px)에서 게임만 정확히 잘린다."""
        game = self.sample.resize((1534, 863))
        window = Image.new("RGB", (1536, 904), (32, 32, 32))
        window.paste(game, (1, 40))
        cropped = core.crop_game(window, (1, 40, 1535, 903))
        self.assertEqual(cropped.tobytes(), game.tobytes())
        for bad in (None, (-5, 40, 1529, 903)):  # 좌표를 모르면 비율로 자른다
            self.assertEqual(core.crop_game(window, bad).size, (1536, 864))

    def test_same_picture(self):
        sigs = [core.region_sig(p, core.PORTRAIT_REGION)
                for p, _ in core.crop_slots(self.sample)]
        noisy = sigs[0] + np.random.default_rng(0).normal(0, 8, sigs[0].shape)
        self.assertTrue(core.same_picture(sigs[0], noisy))
        self.assertFalse(core.same_picture(sigs[0], sigs[1]))

    def test_no_data_returns_triple(self):
        atlas = core.AtlasFaces()
        atlas._narrow = None
        portrait = core.crop_slots(self.sample)[0][0]
        self.assertEqual(atlas.match_servant(portrait), (None, 0.0, False))

    def test_new_servant_template_used_and_persisted(self):
        portrait = core.crop_slots(self.sample)[0][0]
        w, h = portrait.size
        art = portrait.crop((int(w * .081), int(h * .368), int(w * 1.007), int(h * .821)))
        figure = Image.new("RGB", (148, 375))
        figure.paste(art.resize((148, 130)), (0, 56))
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(core, "NARROW_EXTRA", os.path.join(tmp, "x.npz")):
            atlas = core.AtlasFaces()
            self.assertNotIn(9001, atlas.narrow_nos())
            atlas.add_narrow([core.narrow_template(figure)], [9001])
            atlas.add_narrow([core.narrow_template(Image.new("RGB", (148, 375)))], [9002])
            for a in (atlas, core.AtlasFaces()):  # 바로 적용 + 재시작 후에도 유지
                self.assertEqual(a.match_servant(portrait)[0], 9001)
                self.assertIn(9002, a.narrow_nos())


if __name__ == "__main__":
    unittest.main()
