"""가려진 창 캡처 테스트 (Windows 데스크톱 세션에서만 실행)."""
import ctypes
import os
import sys
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core


@unittest.skipUnless(sys.platform == "win32", "Windows 전용")
class CoveredWindow(unittest.TestCase):
    def window(self, x, w, colors):
        """작은 창을 띄우고 세로 띠로 색칠한다 (포커스는 뺏지 않는다)."""
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        user32.CreateWindowExW.restype = ctypes.c_void_p
        hwnd = ctypes.c_void_p(user32.CreateWindowExW(
            0x08000000 | 0x8 | 0x80, "STATIC", "", 0x80000000,
            x, 40, w, 120, None, None, None, None))
        self.addCleanup(user32.DestroyWindow, hwnd)
        user32.ShowWindow(hwnd, 4)
        dc = user32.GetDC(hwnd)
        for i, color in enumerate(colors):
            step = w // len(colors)
            rect = ctypes.wintypes.RECT(i * step, 0, (i + 1) * step, 120)
            brush = gdi32.CreateSolidBrush(color)
            user32.FillRect(dc, ctypes.byref(rect), brush)
            gdi32.DeleteObject(brush)
        user32.ReleaseDC(hwnd, dc)
        return hwnd.value

    def test_covered_window_is_captured(self):
        target = self.window(40, 200, [0x00FF00, 0xFF0000])  # BGR: 초록, 파랑
        self.window(30, 240, [0x0000FF])                     # 빨간 창으로 덮는다
        time.sleep(0.3)
        img = core.capture_dwm_thumbnail(target)
        if img is None:
            self.skipTest("DWM 합성을 쓸 수 없는 세션")
        px = np.asarray(img).astype(int)
        self.assertEqual(img.size, (200, 120))
        self.assertTrue(np.allclose(px[60, 50], (0, 255, 0), atol=12), px[60, 50])
        self.assertTrue(np.allclose(px[60, 150], (0, 0, 255), atol=12), px[60, 150])

    def test_invalid_window(self):
        self.assertIsNone(core.capture_window(0))
        self.assertIsNone(core.capture_dwm_thumbnail(0x7FFFFFF0))


if __name__ == "__main__":
    unittest.main()
