"""실시간 인식이 화면(카드)에 반영되는 방식 테스트."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core
import main
import version

FETCH = main.MainWindow._fetch  # 테스트 중에는 네트워크를 막으므로 원본을 잡아 둔다
APP = QApplication.instance() or QApplication([])


class LiveUpdates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for target, name, value in (
                (main, "TEMPLATES", tmp.name),
                (core, "NARROW_EXTRA", os.path.join(tmp.name, "x.npz")),
                (main.MainWindow, "daily_update", lambda self: None),
                (main.MainWindow, "_fetch", staticmethod(mock.Mock(side_effect=OSError)))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.win = main.MainWindow()
        self.addCleanup(self.win.close)
        self.sample = Image.open(core.SAMPLE).convert("RGB")

    def noisy(self, seed=0):
        a = np.asarray(self.sample).astype(int)
        noise = np.random.default_rng(seed).integers(-3, 4, a.shape)
        return Image.fromarray(np.clip(a + noise, 0, 255).astype(np.uint8))

    def swapped(self):
        """1번과 5번 카드가 서로 바뀐 화면."""
        img, boxes = self.sample.copy(), []
        for i in (0, 4):
            x = int(img.width * core.slot_x(i))
            boxes.append((x, 0, x + int(img.width * core.SLOT_W), int(img.height * .93)))
        a, b = (self.sample.crop(box) for box in boxes)
        img.paste(b, boxes[0][:2])
        img.paste(a, boxes[1][:2])
        return img

    def state(self):
        return [(c.servant_box.currentText(), c.ce_box.currentText(), c.mlb.isChecked(),
                 c.friend.isChecked(), c.grand.isChecked(), c.total.text())
                for c in self.win.cards]

    def pick(self, box, text):
        box.setCurrentText(text)
        box.activated.emit(box.currentIndex())

    def test_sample(self):
        self.assertEqual([s[5] for s in self.state()],
                         ["+70%", "+30%", "+70%", "프렌드 제외", "+50%", "+50%"])

    def test_manual_fix_survives_noise_until_card_changes(self):
        card = self.win.cards[0]
        self.pick(card.servant_box, "이아손")
        self.pick(card.ce_box, "칼데아 모닝")
        card.mlb.click()
        card.friend.click()
        fixed = self.state()[0]
        for seed in range(2):
            self.win.apply_game_image(self.noisy(seed), "")
            self.assertEqual(self.state()[0], fixed)
        self.win.apply_game_image(self.swapped(), "")
        self.assertEqual(self.state()[0][:4], ("릴리스", "지성의 한 땀", True, False))

    def test_unchanged_cards_skip_ce_matching(self):
        with mock.patch.object(self.win.atlas, "match_ce") as match_ce:
            self.win.apply_game_image(self.noisy(), "")
        match_ce.assert_not_called()

    def test_other_screen_keeps_last_result(self):
        before = self.state()
        blobs = np.random.default_rng(1).integers(0, 255, (8, 14, 3), dtype=np.uint8)
        self.win.apply_game_image(Image.fromarray(blobs).resize(self.sample.size), "")
        self.assertEqual(self.state(), before)
        self.assertIn("기다리는 중", self.win.status_lbl.text())
        self.win.apply_game_image(self.sample, "다시 연결")
        self.assertIn("다시 연결", self.win.status_lbl.text())

    def test_bond15_follows_servant(self):
        def checked():
            return [i for i, c in enumerate(self.win.cards) if c.bond15.isChecked()]
        self.win.cards[0].bond15.click()
        self.win.apply_game_image(self.swapped(), "")
        self.assertEqual(checked(), [4])
        self.win.apply_game_image(self.sample, "")
        self.assertEqual(checked(), [0])

    def test_search_and_enter_counts_as_manual(self):
        card = self.win.cards[0]
        self.win.show()
        edit = card.servant_box.lineEdit()
        edit.selectAll()
        QTest.keyClicks(edit, "BB (")  # keyClicks는 한글을 지원하지 않는다
        popup = card.servant_box.completer().popup()
        popup.setCurrentIndex(popup.model().index(0, 0))
        QTest.keyClick(popup, Qt.Key.Key_Return)
        self.assertEqual(card.servant()["name"], "BB")
        self.assertIn("servant", card.manual)

    def test_every_servant_selectable(self):
        self.assertEqual(len(main.SERVANT_LABELS), len(core.SERVANTS))
        for no in (166, 220, 424, 425):
            self.assertEqual(main.SERVANT_LABELS[main.label_for_no(no)]["collectionNo"], no)

    def test_data_update_keeps_selection(self):
        before = self.state()
        self.win.on_data_updated("갱신")
        self.assertEqual(self.state(), before)

    def test_only_atlas_urls_allowed(self):
        for url in ("http://api.atlasacademy.io/x", "file:///C:/x",
                    "https://example.com/x", "https://api.github.com/user", "https://evilatlasacademy.io/x"):
            with mock.patch("urllib.request.urlopen") as urlopen:
                with self.assertRaises(ValueError):
                    FETCH(url)
                urlopen.assert_not_called()

    def check_update(self, response):
        """GitHub 응답을 흉내 내고, 받기 버튼이 보이는지 반환."""
        with mock.patch.object(main.MainWindow, "_fetch",
                               staticmethod(lambda url: json.dumps(response).encode())):
            self.win.check_update()
        return not self.win.update_btn.isHidden()

    def test_update_button(self):
        self.assertFalse(self.check_update({"message": "Not Found"}))
        self.assertFalse(self.check_update({"tag_name": "v" + version.VERSION}))
        self.assertFalse(self.check_update({"tag_name": "v9.9.9/../../evil"}))
        self.assertTrue(self.check_update({"tag_name": "v99.0.0",
                                           "html_url": "https://example.com/evil"}))
        self.assertIn("v99.0.0", self.win.update_btn.text())
        with mock.patch.object(main.QDesktopServices, "openUrl") as open_url:
            self.win.update_btn.click()
        self.assertEqual(open_url.call_args[0][0].toString(),
                         "https://github.com/ssoslo/FGO-BondCE-calc/releases/tag/v99.0.0")

    def test_version_order(self):
        self.assertTrue(version.newer("v1.10.0", "1.9.9"))
        self.assertFalse(version.newer("v1.9.9", "1.10.0"))
        self.assertFalse(version.newer("1.0.0", "1.0.0"))
        self.assertFalse(version.newer("beta", "1.0.0"))

    def test_late_face_ignored(self):
        with mock.patch.object(self.win, "show_servant_face") as show:
            self.win.on_face_ready(self.win.cards[0], 1)
            show.assert_not_called()


if __name__ == "__main__":
    unittest.main()
