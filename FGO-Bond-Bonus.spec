# -*- mode: python ; coding: utf-8 -*-
# build_exe.bat과 GitHub Actions(release.yml)가 함께 쓰는 빌드 설정

a = Analysis(
    ['main.py'],
    datas=[('data', 'data'), ('sample_party.png', '.'), ('icon.png', '.')],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas,
    name='FGO-Bond-Bonus',
    icon='icon.ico',
    console=False,
    upx=False,
)
