# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['decal_manager.py'],
    pathex=[],
    binaries=[],
    datas=[(name, '.') for name in ('streamables.xlist', 'vinyl_shapes.list',
                                   'vinyl_aspect_ratios.list', 'vinyls.sc.xml')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='DecalManager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
